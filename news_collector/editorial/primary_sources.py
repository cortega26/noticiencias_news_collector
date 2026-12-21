"""Primary-source resolution rules (plan 228). Pure: no network, no DB.

Most candidates come from science news outlets (37 of 58 sources), and the
drafts cited only that outlet. On 2026-12-02 the owner retired four November
posts for lacking a checkable primary source, and the first two PRs after the
pipeline was unblocked (2026-12-03) had the same defect: the MIT release and
the PNAS paper behind one of them were one link away on the source page.

These rules decide which URLs are primary (the study, its DOI, the institution
that produced it), pull them out of a source page's links, and assign a
``role`` to every ``sources`` item (46 of 186 November sources had none).
The network fetch lives in ``news_collector/enrichment/primary_source_resolver``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import urljoin, urlsplit

# Journals, preprint servers and bibliographic indexes. A host matches when it
# equals the suffix or ends with "." + suffix ("sciencenews.org" never matches
# "science.org").
RESEARCH_HOST_SUFFIXES: tuple[str, ...] = (
    "doi.org",
    "arxiv.org",
    "biorxiv.org",
    "medrxiv.org",
    "chemrxiv.org",
    "ssrn.com",
    "osf.io",
    "pubmed.ncbi.nlm.nih.gov",
    "ncbi.nlm.nih.gov",
    "europepmc.org",
    "science.org",
    "nature.com",
    "pnas.org",
    "cell.com",
    "cambridge.org",
    "thelancet.com",
    "nejm.org",
    "jamanetwork.com",
    "bmj.com",
    "plos.org",
    "springer.com",
    "sciencedirect.com",
    "wiley.com",
    "aps.org",
    "iop.org",
    "acs.org",
    "rsc.org",
    "frontiersin.org",
    "mdpi.com",
    "elifesciences.org",
    "royalsocietypublishing.org",
    "oup.com",
    "academic.oup.com",
    "tandfonline.com",
    "sagepub.com",
    "aaas.org",
    "agu.org",
    "copernicus.org",
    "iopscience.iop.org",
    "aanda.org",
    "openreview.net",
    "aclanthology.org",
    "proceedings.mlr.press",
    "neurips.cc",
)
# Press-release services that publish the institutions' own releases.
INSTITUTIONAL_RELEASE_HOSTS: tuple[str, ...] = ("eurekalert.org", "newswise.com")
# Agencies, universities and intergovernmental bodies.
INSTITUTIONAL_TLDS: tuple[str, ...] = ("gov", "edu", "int", "mil")
INSTITUTIONAL_SECOND_LEVEL: tuple[str, ...] = ("ac", "edu", "gov", "gob", "gouv")
# First-party groups in news_collector/config/sources.yaml: their own page is
# the institution or lab speaking about its own work.
FIRST_PARTY_GROUPS = frozenset({"INSTITUTIONAL_SOURCES", "AI_LABS", "PREPRINT_SOURCES"})


def screen_blocks(screen: Mapping[str, Any] | None) -> bool:
    """True when the article cannot pass the primary-source gate.

    Only a page that was read and linked nothing primary blocks; an unread
    page (``fetch_failed``) or an unscreened article stays a candidate.
    """
    if not isinstance(screen, Mapping):
        return False
    return screen.get("status") == "none_found" and not screen.get("first_party")


def is_first_party_source(source_id: str) -> bool:
    """A lab, institution or preprint server writing about its own work."""
    from news_collector.config.sources import ALL_SOURCES

    source = ALL_SOURCES.get(str(source_id or "")) or {}
    return source.get("_group") in FIRST_PARTY_GROUPS


# ``?`` and ``#`` end a DOI taken from a URL: the query string or fragment
# (bioRxiv RSS links end in ``?rss=1``) is not part of the identifier.
DOI_RE = re.compile(r"\b10\.\d{4,9}/[^\s\"'<>)\]?#]+", re.IGNORECASE)
_TRAILING = ".,;:)]}'\""
# bioRxiv/medRxiv paths append the article version (``…767653v1``); the
# registered DOI never carries it, so doi.org answers 404 when it does.
_VERSIONED_PREPRINT_DOI = re.compile(r"^(10\.(?:1101|64898)/[0-9.]+)v\d+$")
# Links on a source page that are never the study: navigation, sharing, ads.
_NOISE_HOSTS = (
    "facebook.com",
    "twitter.com",
    "x.com",
    "linkedin.com",
    "instagram.com",
    "youtube.com",
    "reddit.com",
    "t.co",
    "bsky.app",
    "threads.net",
    "mastodon.social",
    "google.com",
    "apple.com",
    "addtoany.com",
)
MAX_PRIMARY_LINKS = 3


def host_of(url: str) -> str:
    host = (urlsplit(url.strip()).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _matches(host: str, suffixes: Iterable[str]) -> bool:
    return any(host == s or host.endswith("." + s) for s in suffixes)


def is_institutional_host(host: str) -> bool:
    labels = host.split(".")
    if labels[-1] in INSTITUTIONAL_TLDS:
        return True
    # mit.edu style handled above; ox.ac.uk, unam.edu.mx, gob.mx, conicet.gov.ar
    return len(labels) >= 3 and labels[-2] in INSTITUTIONAL_SECOND_LEVEL


def link_kind(url: str) -> str | None:
    """``doi``, ``research``, ``institutional`` or None (not primary)."""
    if doi_of(url):
        return "doi"
    host = host_of(url)
    if not host:
        return None
    if _matches(host, RESEARCH_HOST_SUFFIXES):
        return "research"
    if _matches(host, INSTITUTIONAL_RELEASE_HOSTS) or is_institutional_host(host):
        return "institutional"
    return None


def normalize_doi(raw: str) -> str:
    """The registered identifier: lowercase, no trailing punctuation or version."""
    doi = raw.rstrip(_TRAILING).lower()
    versioned = _VERSIONED_PREPRINT_DOI.match(doi)
    return versioned.group(1) if versioned else doi


def doi_of(text: str) -> str | None:
    match = DOI_RE.search(text or "")
    return normalize_doi(match.group(0)) if match else None


def _is_homepage(url: str) -> bool:
    return urlsplit(url).path.strip("/") == ""


@dataclass(frozen=True)
class PrimaryLink:
    url: str
    kind: str
    anchor: str = ""
    doi: str | None = None

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"url": self.url, "kind": self.kind}
        if self.anchor:
            out["anchor"] = self.anchor
        if self.doi:
            out["doi"] = self.doi
        return out


_KIND_RANK = {"doi": 0, "research": 1, "institutional": 2}


def _anchor_link(anchor: Any, base_url: str, own_host: str) -> PrimaryLink | None:
    """One ``<a>`` as a primary link, or None (self, social, homepage, media)."""
    href = urljoin(base_url, str(anchor["href"]).strip())
    host = host_of(href) if href.startswith(("http://", "https://")) else ""
    if not host or host == own_host or _matches(host, _NOISE_HOSTS):
        return None
    doi = doi_of(href)
    kind = link_kind(href)
    if kind is None or (not doi and _is_homepage(href)):
        return None
    text = " ".join(anchor.get_text(" ", strip=True).split())[:200]
    return PrimaryLink(href.split("#")[0], kind, text, doi)


def _link_key(link: PrimaryLink) -> str:
    return f"doi:{link.doi}" if link.doi else link.url.rstrip("/")


def extract_primary_links(
    html: str, base_url: str, *, limit: int = MAX_PRIMARY_LINKS
) -> list[PrimaryLink]:
    """Primary links cited inside a source page's article body.

    Prefers the ``<article>``/``<main>`` element so footers and nav menus do not
    count, skips the page's own host, social/sharing hosts and bare homepages,
    and ranks DOIs before journal pages before institutional pages.
    """
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html or "", "html.parser")
    for tag in soup(["nav", "footer", "header", "aside", "script", "style"]):
        tag.decompose()
    scope = soup.find("article") or soup.find("main") or soup.body or soup
    own_host = host_of(base_url)
    found: dict[str, PrimaryLink] = {}
    for anchor in scope.find_all("a", href=True):
        link = _anchor_link(anchor, base_url, own_host)
        if link is not None:
            found.setdefault(_link_key(link), link)
    # DOIs written in the text without a link ("doi:10.1038/...").
    for raw in DOI_RE.findall(scope.get_text(" ")):
        doi = normalize_doi(raw)
        found.setdefault(
            f"doi:{doi}", PrimaryLink(f"https://doi.org/{doi}", "doi", "", doi)
        )
    order = list(found)
    ranked = sorted(order, key=lambda k: (_KIND_RANK[found[k].kind], order.index(k)))
    return [found[k] for k in ranked[:limit]]


def _with_role(
    raw: Mapping[str, Any], own: str, source_first_party: bool
) -> dict[str, Any]:
    item = dict(raw)
    url = str(item.get("url") or "")
    given = item.get("doi")
    doi = doi_of(str(given)) if given else doi_of(url)
    first_party_page = bool(
        source_first_party and own and url.split("#")[0].rstrip("/") == own
    )
    if doi or link_kind(url) or first_party_page:
        item["role"] = "primary"
        if doi:
            item["doi"] = doi
        else:
            item.pop("doi", None)  # not a DOI: never render a broken link
    else:
        item["role"] = "secondary"
        item.pop("doi", None)
    return item


def _primary_entry(link: Mapping[str, Any]) -> dict[str, Any]:
    from news_collector.editorial.source_integrity import strip_inline_latex

    url = str(link.get("url") or "")
    title = strip_inline_latex(
        str(link.get("title") or link.get("anchor") or "").strip()
    )
    entry: dict[str, Any] = {
        "title": title or f"Fuente primaria ({host_of(url)})",
        "url": url,
        "role": "primary",
    }
    for key in ("publisher", "doi"):
        if link.get(key):
            entry[key] = str(link[key])
    return entry


def assign_source_roles(
    sources: Sequence[Mapping[str, Any]],
    *,
    primary_links: Sequence[Mapping[str, Any]] = (),
    source_url: str | None = None,
    source_first_party: bool = False,
    report_missing: bool = True,
    max_added: int = 2,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Give every source a role and add resolved primary links when missing.

    - A DOI, journal/preprint or institutional URL is ``primary``; so is the
      article's own source URL when the source is first-party (a lab or
      institution writing about its own work).
    - Everything else is ``secondary`` (news outlets reporting on the work).
    - When no source ends up primary, up to ``max_added`` resolved primary
      links are appended (DOI first), with their DOI when they have one.
      Dates are not copied: source dates follow the plan 211 plausibility rule.

    Returns ``(sources, notes)``. Never removes or reorders existing sources.
    ``report_missing`` adds a note when nothing primary exists (only when a
    resolution was actually attempted).
    """
    own = (source_url or "").split("#")[0].rstrip("/")
    out = [_with_role(raw, own, source_first_party) for raw in sources]
    if any(item["role"] == "primary" for item in out):
        return out, []
    seen = {str(item.get("url") or "").rstrip("/") for item in out}
    notes: list[str] = []
    for link in primary_links:
        url = str(link.get("url") or "")
        if len(notes) >= max_added or not url or url.rstrip("/") in seen:
            continue
        out.append(_primary_entry(link))
        seen.add(url.rstrip("/"))
        notes.append(f"Fuente primaria añadida desde la página original: {url}")
    if not notes and report_missing:
        notes.append("Sin fuente primaria identificable en la página original.")
    return out, notes


# --- Plan 230 / Plan 261: primary & multi-source text as editorial evidence --
MAX_EVIDENCE_CHARS_PER_SOURCE = 12000
MAX_EVIDENCE_CHARS_TOTAL = 22000
MIN_EVIDENCE_CHARS = 400
_REDUNDANT_FULL_TEXT_FLOOR = 1800
_JATS_TAG_RE = re.compile(r"<[^>]+>")


def clean_jats(abstract: str) -> str:
    """Crossref abstracts come as JATS XML: keep the text, drop the tags."""
    text = _JATS_TAG_RE.sub(" ", abstract or "")
    text = re.sub(r"^\s*(abstract|resumen)\s*", "", " ".join(text.split()), flags=re.I)
    return text.strip()


def page_text(html: str, *, limit: int = MAX_EVIDENCE_CHARS_PER_SOURCE) -> str:
    """Main text of an institutional page (article/main), whitespace-collapsed."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html or "", "html.parser")
    for tag in soup(
        ["script", "style", "nav", "footer", "header", "aside", "noscript", "form"]
    ):
        tag.decompose()
    scope = soup.find("article") or soup.find("main") or soup.body or soup
    paragraphs = [
        " ".join(p.get_text(" ", strip=True).split()) for p in scope.find_all("p")
    ]
    text = "\n".join(p for p in paragraphs if len(p) > 40)
    if not text:
        text = " ".join(scope.get_text(" ", strip=True).split())
    if len(text) > limit:
        cut = text[:limit]
        text = cut[: cut.rfind(".") + 1] or cut
    return text


def _evidence_heading(kind: str, label: str, url: str) -> str:
    if kind == "source_full_text":
        return f"Texto completo del artículo fuente: {label} ({url})"
    if kind == "corroborating":
        return (
            f"Cobertura adicional para contraste (fuente secundaria): {label} ({url})"
        )
    return f"Fuente primaria: {label} ({url})"


def with_primary_evidence(content: str, evidence: Any) -> str:
    """Source text plus hydrated/primary/corroborating text, labelled and bounded.

    The same composition feeds the editor and every evidence check (grounding,
    evidence gate, source substance gate), so every fact taken from a hydrated
    article, primary paper/release, or corroborating report is supported and
    traceable through its cited URL.
    """
    base = (content or "").rstrip()
    blocks: list[str] = []
    budget = MAX_EVIDENCE_CHARS_TOTAL
    for item in evidence or []:
        if not isinstance(item, Mapping):
            continue
        text = str(item.get("text") or "").strip()
        if len(text) < MIN_EVIDENCE_CHARS or budget <= 0:
            continue
        kind = str(item.get("kind") or "primary").strip().lower()
        # Avoid duplicating the source article when full text is already present.
        if (
            kind == "source_full_text"
            and len(base) >= _REDUNDANT_FULL_TEXT_FLOOR
            and len(base) >= len(text) - 200
        ):
            continue
        text = text[:budget]
        budget -= len(text)
        url = str(item.get("url") or "").strip()
        label = str(item.get("title") or url).strip()
        heading = _evidence_heading(kind, label, url)
        blocks.append(f"{heading}\n{text}")
    if not blocks:
        return content
    return base + "\n\n---\n" + "\n\n---\n".join(blocks)
