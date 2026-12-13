"""Plan 228: primary-source resolution rules and the resolver edge."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from news_collector.editorial.primary_sources import (
    assign_source_roles,
    doi_of,
    extract_primary_links,
    is_institutional_host,
    link_kind,
)
from news_collector.enrichment import primary_source_resolver as resolver

DECODER = "https://the-decoder.com/mit-team-discovers-unrealistic-training-data/"

# Shape of the real 2026-11-25 The Decoder page behind PR #464.
PAGE = """
<html><body>
<nav><a href="https://www.nature.com/">Nature</a></nav>
<article>
  <p>The method was described by
    <a href="https://news.mit.edu/2026/new-research-climate-prediction-1112">MIT News</a>
    and published in
    <a href="https://doi.org/10.1073/pnas.2620731123">PNAS</a>.</p>
  <p>See also <a href="https://the-decoder.com/other-story/">our earlier story</a>,
     <a href="https://twitter.com/share?u=x">share</a> and
     <a href="https://www.cam.ac.uk/">Cambridge</a>.</p>
  <p>Background: <a href="https://www.esa.int/Science_Exploration/gaia">ESA</a>.
     Earlier work: doi:10.1038/s41586-026-11143-w.</p>
</article>
<footer><a href="https://www.nasa.gov/about">NASA</a></footer>
</body></html>
"""


def test_link_kinds():
    assert link_kind("https://doi.org/10.1073/pnas.2620731123") == "doi"
    assert link_kind("https://arxiv.org/abs/2511.00001") == "research"
    assert link_kind("https://www.nature.com/articles/abc") == "research"
    assert link_kind("https://news.mit.edu/2026/x") == "institutional"
    assert link_kind("https://www.esa.int/x") == "institutional"
    assert link_kind("https://www.eurekalert.org/news-releases/1") == "institutional"
    assert link_kind("https://the-decoder.com/x") is None
    assert link_kind("https://www.sciencenews.org/x") is None  # not science.org


@pytest.mark.parametrize(
    "host,expected",
    [
        ("ox.ac.uk", True),
        ("unam.edu.mx", True),
        ("conicet.gov.ar", True),
        ("www.gob.mx", True),
        ("space.com", False),
        ("ac.example.com", False),
    ],
)
def test_institutional_hosts_cover_latam_and_spain(host, expected):
    assert is_institutional_host(host) is expected


def test_extract_ranks_doi_first_and_ignores_nav_self_social_homepages():
    links = extract_primary_links(PAGE, DECODER, limit=5)
    urls = [link.url for link in links]
    assert urls[0] == "https://doi.org/10.1073/pnas.2620731123"
    assert "https://doi.org/10.1038/s41586-026-11143-w" in urls  # DOI in text
    assert "https://news.mit.edu/2026/new-research-climate-prediction-1112" in urls
    assert not any("nature.com" in u or "nasa.gov" in u for u in urls)  # nav/footer
    assert not any("the-decoder.com" in u or "twitter" in u for u in urls)
    assert "https://www.cam.ac.uk/" not in urls  # bare homepage
    assert links[0].doi == "10.1073/pnas.2620731123"


def test_extract_respects_limit():
    assert len(extract_primary_links(PAGE, DECODER, limit=2)) == 2


def test_doi_of_strips_trailing_punctuation():
    assert doi_of("see 10.1073/pnas.2620731123).") == "10.1073/pnas.2620731123"
    assert doi_of("no doi here") is None


# Plan 244: the real bioRxiv RSS link behind draft PR #477 (doi.org 404'd on it).
BIORXIV_RSS = "https://biorxiv.org/content/10.64898/2026.11.18.767653v1?rss=1"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (BIORXIV_RSS, "10.64898/2026.11.18.767653"),
        (
            "https://www.medrxiv.org/content/10.1101/2024.01.02.123456v3",
            "10.1101/2024.01.02.123456",
        ),
        (
            "https://doi.org/10.1038/s41586-026-11143-w#refs",
            "10.1038/s41586-026-11143-w",
        ),
        (
            "https://example.org/10.1234/abc.v2",
            "10.1234/abc.v2",
        ),  # not a preprint prefix
    ],
)
def test_doi_of_returns_the_registered_identifier(text, expected):
    assert doi_of(text) == expected


def test_self_primary_preprint_gets_a_resolvable_doi():
    sources, _ = assign_source_roles(
        [
            {
                "title": "bioRxiv",
                "url": BIORXIV_RSS,
                "doi": "10.64898/2026.11.18.767653v1?rss=1",
            }
        ],
        source_url=BIORXIV_RSS,
    )
    assert sources[0]["role"] == "primary"
    assert sources[0]["doi"] == "10.64898/2026.11.18.767653"


def test_a_given_doi_that_is_not_a_doi_is_dropped():
    sources, _ = assign_source_roles(
        [{"title": "Paper", "url": "https://arxiv.org/abs/1", "doi": "n/a"}]
    )
    assert sources[0]["role"] == "primary" and "doi" not in sources[0]


def test_roles_assigned_and_primary_appended_when_missing():
    sources, notes = assign_source_roles(
        [{"title": "The Decoder", "url": DECODER}],
        primary_links=[
            {
                "url": "https://doi.org/10.1073/pnas.2620731123",
                "title": "Optimal scenario design for climate emulation",
                "publisher": "PNAS",
                "doi": "10.1073/pnas.2620731123",
            },
            {"url": "https://news.mit.edu/2026/x", "title": "MIT release"},
            {"url": "https://www.esa.int/x", "title": "third"},
        ],
        source_url=DECODER,
    )
    assert sources[0]["role"] == "secondary"
    assert sources[1] == {
        "title": "Optimal scenario design for climate emulation",
        "url": "https://doi.org/10.1073/pnas.2620731123",
        "role": "primary",
        "publisher": "PNAS",
        "doi": "10.1073/pnas.2620731123",
    }
    assert sources[2]["role"] == "primary"
    assert len(sources) == 3  # max_added=2
    assert len(notes) == 2


def test_existing_primary_source_is_kept_and_nothing_is_added():
    sources, notes = assign_source_roles(
        [{"title": "Paper", "url": "https://arxiv.org/abs/1"}],
        primary_links=[{"url": "https://news.mit.edu/x", "title": "t"}],
    )
    assert [s["role"] for s in sources] == ["primary"] and notes == []


def test_first_party_source_page_is_primary():
    url = "https://machinelearning.apple.com/research/electric-sheep"
    sources, _ = assign_source_roles(
        [{"title": "Apple ML", "url": url}], source_url=url, source_first_party=True
    )
    assert sources[0]["role"] == "primary"


def test_doi_on_a_secondary_item_is_dropped_and_none_found_is_noted():
    sources, notes = assign_source_roles(
        [{"title": "Outlet", "url": DECODER, "doi": None}], source_url=DECODER
    )
    assert sources[0]["role"] == "secondary" and "doi" not in sources[0]
    assert notes == ["Sin fuente primaria identificable en la página original."]


class FakeResponse:
    def __init__(self, status=200, body=b"", payload=None, headers=None):
        self.status_code = status
        self.content = body
        self.encoding = "utf-8"
        self._payload = payload
        self.headers = headers or {"Content-Type": "text/html; charset=utf-8"}
        self.closed = False
        self.chunks_yielded = 0

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests

            raise requests.HTTPError(f"HTTP {self.status_code}")

    def json(self):
        return self._payload

    def iter_content(self, chunk_size):
        for offset in range(0, len(self.content), chunk_size):
            self.chunks_yielded += 1
            yield self.content[offset : offset + chunk_size]

    def close(self):
        self.closed = True


class FakeSession:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []
        self.request_details = []

    def get(self, url, **kwargs):
        self.calls.append(url)
        self.request_details.append((url, kwargs))
        for prefix, response in self.routes.items():
            if url.startswith(prefix):
                return response
        return FakeResponse(404)


@pytest.fixture(autouse=True)
def _no_dns(monkeypatch):
    monkeypatch.setattr(resolver, "validate_url_safety", lambda url: None)


def test_resolver_confirms_dois_with_crossref_and_reads_page_titles():
    session = FakeSession(
        {
            DECODER: FakeResponse(body=PAGE.encode()),
            "https://api.crossref.org/works/10.1073/pnas.2620731123": FakeResponse(
                payload={
                    "message": {
                        "title": ["Optimal scenario design for climate emulation"],
                        "container-title": ["PNAS"],
                        "published": {"date-parts": [[2026, 11, 10]]},
                    }
                }
            ),
            "https://news.mit.edu/": FakeResponse(
                body=b'<meta property="og:title" content="New research could lead">'
            ),
        }
    )
    outcome = resolver.resolve_primary_sources(DECODER, session=session)
    assert outcome["status"] == "resolved"
    titles = {link["url"]: link.get("title") for link in outcome["links"]}
    assert titles["https://doi.org/10.1073/pnas.2620731123"] == (
        "Optimal scenario design for climate emulation"
    )
    # The DOI in the text is not confirmed by Crossref (404): never cited.
    assert "https://doi.org/10.1038/s41586-026-11143-w" not in titles
    assert titles["https://news.mit.edu/2026/new-research-climate-prediction-1112"] == (
        "New research could lead"
    )


def test_resolver_reports_fetch_failures_and_self_primary_sources():
    failed = resolver.resolve_primary_sources(DECODER, session=FakeSession({}))
    assert failed["status"] == "fetch_failed" and failed["links"] == []
    own = resolver.resolve_primary_sources(
        "https://arxiv.org/abs/2511.1", session=FakeSession({})
    )
    assert own["status"] == "self_primary"
    empty = resolver.resolve_primary_sources(
        DECODER, session=FakeSession({DECODER: FakeResponse(body=b"<p>none</p>")})
    )
    assert empty["status"] == "none_found"


def test_engine_attaches_resolution_once():
    from news_collector.logic.workflows.refinery_engine import RefineryEngine

    calls = []
    engine = SimpleNamespace(
        primary_source_resolver=lambda url: calls.append(url)
        or {"status": "resolved", "links": [{"url": "https://news.mit.edu/x"}]}
    )
    run = SimpleNamespace(
        stages=[], record_stage=lambda *a, **k: run.stages.append((a, k))
    )
    article = {"url": DECODER, "source_id": "the_decoder"}
    out = RefineryEngine._attach_primary_sources(engine, article, run)
    assert out["primary_resolution"] == "resolved"
    assert out["primary_sources"] == [{"url": "https://news.mit.edu/x"}]
    assert out["source_first_party"] is False
    again = RefineryEngine._attach_primary_sources(engine, out, run)
    assert again is out and calls == [DECODER]
    assert run.stages[0][0][0] == "primary_sources"


def test_resolver_error_paths_never_raise():
    import requests

    class Boom:
        def get(self, url, **kwargs):
            raise requests.ConnectionError("down")

    assert resolver.resolve_primary_sources("", session=Boom())["status"] == (
        "fetch_failed"
    )
    # Crossref down or non-JSON: the DOI is not confirmed, so it is skipped.
    assert resolver._crossref("10.1/x", Boom().get) == {}
    assert resolver._crossref("10.1/x", lambda *a, **k: FakeResponse(503)) == {}
    bad_json = FakeResponse(payload=None)
    bad_json.json = lambda: (_ for _ in ()).throw(ValueError("no json"))
    assert resolver._crossref("10.1/x", lambda *a, **k: bad_json) == {}
    # Titles: request failure, non-200, <title> fallback and nothing at all.
    assert resolver._page_title("https://x.edu/a", Boom().get) == ""
    assert (
        resolver._page_title("https://x.edu/a", lambda *a, **k: FakeResponse(404)) == ""
    )
    titled = FakeResponse(body=b"<html><title> Plain  title </title></html>")
    assert (
        resolver._page_title("https://x.edu/a", lambda *a, **k: titled) == "Plain title"
    )
    blank = FakeResponse(body=b"<html><p>no title</p></html>")
    assert resolver._page_title("https://x.edu/a", lambda *a, **k: blank) == ""


def test_unsafe_redirect_is_rejected_before_following_it(monkeypatch):
    redirect = FakeResponse(status=302, headers={"Location": "http://127.0.0.1/admin"})
    session = FakeSession({DECODER: redirect})

    def reject_loopback(url):
        if "127.0.0.1" in url:
            raise ValueError("blocked private address")

    monkeypatch.setattr(resolver, "validate_url_safety", reject_loopback)
    outcome = resolver.resolve_primary_sources(DECODER, session=session)

    assert outcome["status"] == "fetch_failed"
    assert session.calls == [DECODER]
    assert redirect.closed
    assert session.request_details[0][1]["allow_redirects"] is False
    assert session.request_details[0][1]["stream"] is True


def test_redirect_loop_stops_after_configured_maximum(monkeypatch):
    redirect = FakeResponse(status=302, headers={"Location": "/again"})
    session = FakeSession({"https://the-decoder.com/": redirect})
    validated = []

    def allow_test_host(url):
        validated.append(url)

    monkeypatch.setattr(resolver, "validate_url_safety", allow_test_host)

    outcome = resolver.resolve_primary_sources(DECODER, session=session)

    assert outcome["status"] == "fetch_failed"
    assert len(session.calls) == resolver.MAX_REDIRECTS + 1
    assert validated == session.calls
    assert session.calls[0] == DECODER
    assert (
        session.calls[1:] == ["https://the-decoder.com/again"] * resolver.MAX_REDIRECTS
    )
    assert redirect.closed


def test_html_stream_stops_at_maximum_page_bytes(monkeypatch):
    monkeypatch.setattr(resolver, "MAX_PAGE_BYTES", 10)
    response = FakeResponse(body=b"0123456789abcdefghijklmnop")
    session = FakeSession({DECODER: response})

    result = resolver._safe_get_html(DECODER, session.get)

    assert result == (b"0123456789", "utf-8")
    assert response.chunks_yielded == 1
    assert response.closed


def test_page_details_skips_non_html_content_without_parsing(monkeypatch):
    import bs4

    response = FakeResponse(
        body=b"%PDF-1.7 binary payload",
        headers={"Content-Type": "application/pdf"},
    )
    session = FakeSession({DECODER: response})

    def fail_if_parsed(*args, **kwargs):
        raise AssertionError("non-HTML response was parsed")

    monkeypatch.setattr(bs4, "BeautifulSoup", fail_if_parsed)

    assert resolver._page_details(DECODER, session.get) == ("", "")
    assert response.closed


def test_crossref_encodes_reserved_doi_characters_in_path():
    doi = "10.1000/abc#1?x=2"
    encoded = "https://api.crossref.org/works/10.1000/abc%231%3Fx%3D2"
    session = FakeSession(
        {
            encoded: FakeResponse(
                payload={
                    "message": {"title": ["Confirmed"], "container-title": ["Journal"]}
                }
            )
        }
    )

    result = resolver._crossref(doi, session.get)

    assert result["title"] == "Confirmed"
    assert session.calls == [encoded]


def test_crossref_without_full_date_keeps_title_only():
    payload = {"message": {"title": ["T"], "issued": {"date-parts": [[2026]]}}}
    meta = resolver._crossref("10.1/x", lambda *a, **k: FakeResponse(payload=payload))
    assert meta == {"title": "T", "publisher": "", "date": "", "abstract": ""}


def test_biorxiv_self_primary_fetches_full_html_evidence():
    """Plan 260: bioRxiv RSS links must resolve `.full` HTML text as evidence."""
    full_url = "https://biorxiv.org/content/10.64898/2026.11.18.767653v1.full"
    full_html = (
        "<html><head><title>Zotatifin full text</title></head><body><article>"
        + (
            "<p>Detailed experimental methods, cell lines, dose-response curves, "
            "controls, and statistical limits reported by the authors.</p>" * 12
        )
        + "</article></body></html>"
    )
    session = FakeSession({full_url: FakeResponse(body=full_html.encode("utf-8"))})
    outcome = resolver.resolve_primary_sources(BIORXIV_RSS, session=session)
    assert outcome["status"] == "self_primary"
    assert session.calls == [full_url]
    assert len(outcome["evidence"]) == 1
    assert outcome["evidence"][0]["url"] == full_url
    assert len(outcome["evidence"][0]["text"]) >= 400


def test_arxiv_self_primary_prefers_html5_full_paper():
    """Plan 261: arXiv /abs/ URLs try /html/<id> first for full paper text."""
    abs_url = "https://arxiv.org/abs/2612.01234v1"
    html_url = "https://arxiv.org/html/2612.01234v1"
    full_html = (
        "<html><head><title>Full arXiv HTML5 paper</title></head><body><article>"
        + (
            "<p>We analyze 1950 supply-chain links across 1386 organizations "
            "using public technical disclosures and ablation controls.</p>" * 12
        )
        + "</article></body></html>"
    )
    session = FakeSession({html_url: FakeResponse(body=full_html.encode("utf-8"))})
    outcome = resolver.resolve_primary_sources(abs_url, session=session)
    assert outcome["status"] == "self_primary"
    assert session.calls == [html_url]
    assert outcome["evidence"][0]["url"] == html_url
    assert outcome["evidence"][0]["kind"] == "primary"


def test_institutional_self_primary_hydrates_full_page_text():
    """Plan 261: institutional summary_only URLs (Caltech/Harvard/MIT) hydrate full text."""
    caltech_url = "https://www.caltech.edu/about/news/atmospheric-co2-el-nino"
    caltech_html = (
        "<html><head><title>Caltech CO2 Study</title></head><body><main>"
        + (
            "<p>Satellite observations from OCO-2 show tropical ecosystems released "
            "unusually large pulses of carbon dioxide during the 2026 El Nino.</p>" * 10
        )
        + "</main></body></html>"
    )
    session = FakeSession(
        {caltech_url: FakeResponse(body=caltech_html.encode("utf-8"))}
    )
    outcome = resolver.resolve_primary_sources(caltech_url, session=session)
    assert outcome["status"] == "self_primary"
    assert outcome["evidence"][0]["url"] == caltech_url
    assert outcome["evidence"][0]["kind"] == "source_full_text"
    assert len(outcome["evidence"][0]["text"]) >= 400


def test_with_primary_evidence_skips_redundant_source_full_text_and_labels_corroboration():
    from news_collector.editorial.primary_sources import with_primary_evidence

    full_body = "Detailed science article body with measurements and context. " * 40
    thin_body = "Short 200-char RSS teaser."
    hydrated = {
        "url": "https://medicalxpress.com/news/study.html",
        "title": "MedicalXpress full article",
        "text": "Expanded full article text from MedicalXpress with trial numbers. "
        * 25,
        "kind": "source_full_text",
    }
    corroborating = {
        "url": "https://www.scientificamerican.com/article/same-study/",
        "title": "Scientific American coverage",
        "text": "Additional context and independent researcher quote on trial limits. "
        * 15,
        "kind": "corroborating",
    }

    # Thin RSS teaser gets hydrated AND corroborated.
    enriched_thin = with_primary_evidence(thin_body, [hydrated, corroborating])
    assert "Texto completo del artículo fuente:" in enriched_thin
    assert "Cobertura adicional para contraste (fuente secundaria):" in enriched_thin

    # Already-complete full text skips redundant source_full_text but keeps corroboration.
    enriched_full = with_primary_evidence(full_body, [hydrated, corroborating])
    assert "Texto completo del artículo fuente:" not in enriched_full
    assert "Cobertura adicional para contraste (fuente secundaria):" in enriched_full
