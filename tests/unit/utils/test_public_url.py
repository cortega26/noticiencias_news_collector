"""public_url: the link readers see keeps the feed's host (bare caltech.edu has broken TLS)."""

from __future__ import annotations

import pytest

from news_collector.utils.url_canonicalizer import (
    article_public_url,
    canonicalize_url,
    public_url,
)

CALTECH = "https://www.caltech.edu/about/news/a-rosetta-stone-for-mars"


# Real canonical/original pairs from the collector DB, one per difference kind.
@pytest.mark.parametrize(
    ("original", "expected"),
    [
        (CALTECH, CALTECH),
        (
            "https://www.wired.com/story/scientists-used-ai/",
            "https://www.wired.com/story/scientists-used-ai/",
        ),
        (
            "http://security.googleblog.com/2026/04/ai-threats.html",
            "https://security.googleblog.com/2026/04/ai-threats.html",
        ),
        (
            "https://www.newscientist.com/article/2583831-postbiotic/"
            "?utm_campaign=RSS|NSNS&utm_content=home&utm_medium=RSS&utm_source=NSNS",
            "https://www.newscientist.com/article/2583831-postbiotic/",
        ),
        (
            "https://restofworld.org/2026/india-github/?utm_source=rss&utm_medium=rss",
            "https://restofworld.org/2026/india-github/",
        ),
    ],
)
def test_public_url_keeps_www_and_drops_tracking(original: str, expected: str) -> None:
    assert public_url(original, canonicalize_url(original)) == expected


def test_canonical_key_still_drops_www() -> None:
    assert (
        canonicalize_url(CALTECH)
        == "https://caltech.edu/about/news/a-rosetta-stone-for-mars"
    )


def test_mobile_hosts_are_not_published() -> None:
    original = "https://m.example.com/story"
    assert (
        public_url(original, canonicalize_url(original)) == "https://example.com/story"
    )


@pytest.mark.parametrize("original", [None, "", "   "])
def test_missing_original_falls_back_to_canonical(original: str | None) -> None:
    assert public_url(original, "https://caltech.edu/x") == "https://caltech.edu/x"


def test_original_naming_another_resource_falls_back_to_canonical() -> None:
    assert (
        public_url("https://www.other.org/y", "https://caltech.edu/x")
        == "https://caltech.edu/x"
    )


@pytest.mark.parametrize(
    "article",
    [
        {"url": canonicalize_url(CALTECH), "original_url": CALTECH},
        {
            "url": canonicalize_url(CALTECH),
            "article_metadata": {"original_url": CALTECH},
        },
        {"url": canonicalize_url(CALTECH), "metadata": {"original_url": CALTECH}},
    ],
)
def test_article_public_url_reads_every_payload_shape(article: dict) -> None:
    assert article_public_url(article) == CALTECH


def test_article_public_url_without_original_uses_url_or_source_url() -> None:
    assert (
        article_public_url({"url": "https://caltech.edu/x"}) == "https://caltech.edu/x"
    )
    assert (
        article_public_url({"source_url": "https://caltech.edu/x"})
        == "https://caltech.edu/x"
    )
    assert article_public_url({}) is None
