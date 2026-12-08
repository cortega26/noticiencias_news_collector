"""Plan 252: DOI coverage and title similarity against published posts."""

from news_collector.logic.workflows.published_coverage import (
    PublishedPost,
    candidate_dois,
    find_doi_coverage,
    find_similar_post,
    load_published_posts,
    post_primary_dois,
)
from news_collector.utils.similarity import text_features

DOI = "10.1126/science.adz5646"


def _write(posts_dir, slug, body):
    path = posts_dir / f"{slug}.md"
    path.write_text(f"---\n{body}---\n\nCuerpo.\n", encoding="utf-8")
    return path


def test_primary_dois_come_from_doi_field_and_doi_org_urls_only():
    frontmatter = {
        "sources": [
            {"url": f"https://doi.org/{DOI}", "role": "primary"},
            {"doi": "10.1038/S41586-026-1.", "role": "primary"},
            {"doi": "10.9999/context", "role": "secondary"},
            "not a mapping",
        ]
    }
    assert post_primary_dois(frontmatter) == {DOI, "10.1038/s41586-026-1"}


def test_candidate_dois_read_every_payload_place_and_normalize():
    article = {
        "doi": f'{DOI}"',  # the malformed RSS value of article 8534
        "article_metadata": {
            "source_metadata": {"doi": "10.1101/2026.01.01.123456v2"},
            "primary_source_screen": {"dois": ["10.5555/screened"]},
        },
        "primary_sources": [{"url": "https://doi.org/10.7777/resolved"}],
    }
    assert candidate_dois(article) == {
        DOI,
        "10.1101/2026.01.01.123456",
        "10.5555/screened",
        "10.7777/resolved",
    }
    assert candidate_dois({"metadata": {"source_metadata": {"doi": DOI}}}) == {DOI}
    assert candidate_dois({}) == set()


def _post(slug, dois=(), refinery_id=None, text=""):
    return PublishedPost(slug, refinery_id, frozenset(dois), text_features(text))


def test_doi_coverage_skips_own_post_and_own_open_pr():
    posts = [_post("own", [DOI], refinery_id="8534"), _post("other", [DOI], "4773")]
    hit = find_doi_coverage({DOI}, posts, own_id=8534)
    assert (hit.doi, hit.covered_by) == (DOI, "other")
    assert find_doi_coverage({DOI}, posts[:1], own_id=8534) is None
    assert find_doi_coverage({DOI}, [], in_flight={DOI: 8534}, own_id=8534) is None
    flight = find_doi_coverage({DOI}, [], in_flight={DOI: 4773}, own_id=8534)
    assert flight.covered_by == "articulo 4773"
    assert find_doi_coverage(set(), posts) is None


def test_similarity_flags_the_real_duplicate_and_not_a_related_story(tmp_path):
    # Real titles from the plan 252 backtest.
    _write(
        tmp_path,
        "2026-10-29-un-trozo-de-marte",
        "refinery_id: '4773'\n"
        "source_url: https://scientificamerican.com/article/"
        "oldest-known-mars-rock-is-a-rosetta-stone-for-the-red-planets-watery-past/\n"
        "sources:\n"
        "  - title: A Martian meteorite that formed more than 4.1 billion years ago"
        " samples Mars’ early crust and mantle\n",
    )
    _write(
        tmp_path,
        "2026-02-16-un-agujero-negro",
        "refinery_id: '1'\nsources:\n"
        "  - title: A black hole formed without a supernova\n",
    )
    posts = load_published_posts(tmp_path)
    slug, score = find_similar_post(
        "A Rosetta Stone for Mars: Oldest-known Martian Meteorite Discovered", posts
    )
    assert slug == "2026-10-29-un-trozo-de-marte" and score >= 0.45
    assert (
        find_similar_post(
            "Event Horizon Telescope views the dynamics of a black hole", posts
        )
        is None
    )
    assert find_similar_post("A Rosetta Stone for Mars", posts, own_id="4773") is None


def test_unreadable_post_is_skipped_not_fatal(tmp_path):
    _write(tmp_path, "good", f"sources:\n  - doi: {DOI}\n    role: primary\n")
    _write(tmp_path, "broken", "sources: [unclosed\n")
    posts = load_published_posts(tmp_path)
    assert [p.slug for p in posts] == ["good"]
