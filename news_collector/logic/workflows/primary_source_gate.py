"""Primary-source gate for automatic publication.

A post may be published only when its frontmatter cites at least one primary
source: an item marked `role: primary`, an item with a DOI, or an item whose
host is a preprint server, journal, bibliographic index or institutional
(classification shared with plan 228: ``editorial.primary_sources``)
domain. Items that only point to news outlets do not pass.

Fail closed: frontmatter that cannot be read, or a post without sources, is
held.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import yaml

from news_collector.editorial.primary_sources import host_of, link_kind


@dataclass(frozen=True)
class PrimarySourceVerdict:
    ok: bool
    reason: str


def _frontmatter(post_markdown: str) -> dict[str, Any] | None:
    if not post_markdown.startswith("---\n"):
        return None
    end = post_markdown.find("\n---", 4)
    if end == -1:
        return None
    try:
        data = yaml.safe_load(post_markdown[4:end])
    except yaml.YAMLError:
        return None
    return data if isinstance(data, dict) else None


def _host(url: Any) -> str | None:
    if not isinstance(url, str) or not url.strip():
        return None
    return host_of(url) or None


def primary_source_verdict(post_markdown: str) -> PrimarySourceVerdict:
    """Decide whether a candidate post cites at least one primary source."""
    frontmatter = _frontmatter(post_markdown)
    if frontmatter is None:
        return PrimarySourceVerdict(False, "frontmatter no legible")
    sources = frontmatter.get("sources")
    if not isinstance(sources, list) or not sources:
        return PrimarySourceVerdict(False, "sin fuentes citadas")

    seen_hosts: list[str] = []
    for source in sources:
        if not isinstance(source, dict):
            continue
        if source.get("role") == "primary":
            return PrimarySourceVerdict(True, "fuente marcada como primaria")
        if source.get("doi"):
            return PrimarySourceVerdict(True, "fuente con DOI")
        host = _host(source.get("url"))
        if host is None:
            continue
        if link_kind(str(source.get("url"))):
            return PrimarySourceVerdict(True, f"fuente primaria: {host}")
        seen_hosts.append(host)

    hosts = ", ".join(sorted(set(seen_hosts))) or "sin URL utilizable"
    return PrimarySourceVerdict(False, f"solo fuentes de medios o sin URL: {hosts}")
