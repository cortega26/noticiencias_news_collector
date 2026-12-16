"""Plan 260: pure source-substance and article-completeness publication gates.

Prevents thin RSS abstracts (e.g., ``summary_only`` preprints without full text)
from burning 10 editorial LLM stages, and blocks under-developed or truncated
drafts before any branch or PR is opened.

Pure policy module: no network, no DB, no filesystem, no env lookups
(LAW-B3, LAW-B4).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence, Tuple

from news_collector.editorial.primary_sources import with_primary_evidence

SOURCE_SUBSTANCE_ERROR_CODE = "insufficient_source_substance"
ARTICLE_SUBSTANCE_ERROR_CODE = "editorial_article_substance_blocked"

MIN_SUMMARY_EVIDENCE_CHARS = 1800
MIN_FULL_TEXT_EVIDENCE_CHARS = 1200
MIN_PUBLISHABLE_WORDS = 480
MIN_SECTION_WORDS = 45
MIN_H2_SECTIONS = 2

_THIN_CONTENT_MODES = frozenset({"summary_only", "summary_fallback"})
_FRONTMATTER_RE = re.compile(r"\A\s*---\s*\n.*?\n---\s*\n*", re.DOTALL)
_COMMENT_RE = re.compile(r"<!--[\s\S]*?-->")
_SOURCE_FOOTER_RE = re.compile(
    r"(?mi)^\s*(?:\*{1,2}|_{1,2})?Fuente(?:\s+original)?(?:\*{1,2}|_{1,2})?:"
    r"(?:\*{1,2}|_{1,2})?\s*(?:\[[^\]]+\]\([^)]+\)|https?://\S+)\s*$"
)
_TRAILING_THEMATIC_BREAK_RE = re.compile(r"(?:\n\s*(?:---+|\*\*\*+|___+)\s*)+\Z")
_FENCE_RE = re.compile(r"^\s*(```+|~~~+)")
_H2_RE = re.compile(r"^\s{0,3}##\s+(.*\S)\s*$")
_ANY_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+")
_WORD_RE = re.compile(r"\b[\wÁÉÍÓÚÜáéíóúüÑñ'-]+\b", re.UNICODE)
_TERMINAL_PUNCT_RE = re.compile(r"[.!?»\"')*_]\s*$")


@dataclass(frozen=True)
class SourceSubstanceDecision:
    ok: bool
    reason: str
    content_mode: str
    evidence_chars: int
    min_required_chars: int

    def stage_details(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "reason": self.reason,
            "content_mode": self.content_mode,
            "evidence_chars": self.evidence_chars,
            "min_required_chars": self.min_required_chars,
        }


@dataclass(frozen=True)
class SectionMetric:
    heading: str
    words: int

    def as_dict(self) -> dict[str, Any]:
        return {"heading": self.heading, "words": self.words}


@dataclass(frozen=True)
class ArticleSubstanceDecision:
    ok: bool
    reasons: Tuple[str, ...] = field(default_factory=tuple)
    word_count: int = 0
    h2_count: int = 0
    min_section_words: int = 0
    short_sections: Tuple[SectionMetric, ...] = field(default_factory=tuple)
    ends_cleanly: bool = True

    def message(self) -> str:
        if self.ok:
            return "Substance gate passed."
        return "Substance gate blocked draft: " + "; ".join(self.reasons)

    def stage_details(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "word_count": self.word_count,
            "h2_count": self.h2_count,
            "min_section_words": self.min_section_words,
            "ends_cleanly": self.ends_cleanly,
            "short_sections": [s.as_dict() for s in self.short_sections],
            "reasons": list(self.reasons),
        }


def _strip_scaffolding(markdown: str) -> str:
    body = _FRONTMATTER_RE.sub("", (markdown or "").strip())
    body = _COMMENT_RE.sub("", body)
    body = _SOURCE_FOOTER_RE.sub("", body)
    body = _TRAILING_THEMATIC_BREAK_RE.sub("", body.rstrip())
    return body.strip()


def _lines_without_fences(body: str) -> list[str]:
    out: list[str] = []
    active_fence: str | None = None
    for line in body.split("\n"):
        match = _FENCE_RE.match(line)
        if match:
            char = match.group(1)[0]
            if active_fence is None:
                active_fence = char
            elif active_fence == char:
                active_fence = None
            continue
        if active_fence is None:
            out.append(line)
    return out


def _count_words(lines: Sequence[str]) -> int:
    text = " ".join(
        line for line in lines if line.strip() and not _ANY_HEADING_RE.match(line)
    )
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    return len(_WORD_RE.findall(text))


def _h2_sections(lines: Sequence[str]) -> list[SectionMetric]:
    sections: list[tuple[str, list[str]]] = []
    current_heading: str | None = None
    current_lines: list[str] = []
    for line in lines:
        match = _H2_RE.match(line)
        if match:
            if current_heading is not None:
                sections.append((current_heading, current_lines))
            current_heading = match.group(1).strip()
            current_lines = []
        elif current_heading is not None:
            current_lines.append(line)
    if current_heading is not None:
        sections.append((current_heading, current_lines))
    return [SectionMetric(h, _count_words(body_lines)) for h, body_lines in sections]


def evaluate_source_substance(
    article: Mapping[str, Any],
    *,
    min_summary_chars: int = MIN_SUMMARY_EVIDENCE_CHARS,
    min_full_text_chars: int = MIN_FULL_TEXT_EVIDENCE_CHARS,
) -> SourceSubstanceDecision:
    """Reject thin summary-only/fallback or under-sized sources before LLM spend."""
    content = str(article.get("content") or "").strip()
    summary = str(article.get("summary") or "").strip()
    content_mode = str(article.get("content_mode") or "").strip()
    if not content and summary:
        content = summary
        if content_mode != "summary_only":
            content_mode = "summary_fallback"
    if not content_mode:
        content_mode = "full_text"

    combined = with_primary_evidence(content, article.get("primary_evidence"))
    evidence_chars = len(combined.strip())
    is_thin_mode = content_mode in _THIN_CONTENT_MODES
    min_required = min_summary_chars if is_thin_mode else min_full_text_chars

    if evidence_chars < min_required:
        return SourceSubstanceDecision(
            ok=False,
            reason=(
                f"fuente {content_mode} insuficiente ({evidence_chars} < "
                f"{min_required} caracteres de evidencia total); "
                "se requiere texto completo o evidencia primaria suficiente"
            ),
            content_mode=content_mode,
            evidence_chars=evidence_chars,
            min_required_chars=min_required,
        )

    return SourceSubstanceDecision(
        ok=True,
        reason="evidencia fuente suficiente",
        content_mode=content_mode,
        evidence_chars=evidence_chars,
        min_required_chars=min_required,
    )


def evaluate_article_substance(
    markdown: str,
    *,
    min_words: int = MIN_PUBLISHABLE_WORDS,
    min_section_words: int = MIN_SECTION_WORDS,
    min_h2_sections: int = MIN_H2_SECTIONS,
) -> ArticleSubstanceDecision:
    """Verify a refined Markdown post has substantive length and intact sections."""
    body = _strip_scaffolding(markdown)
    prose_lines = _lines_without_fences(body)
    word_count = _count_words(prose_lines)
    sections = _h2_sections(prose_lines)
    h2_count = len(sections)
    min_sec = min((s.words for s in sections), default=0)
    short_sections = tuple(s for s in sections if s.words < min_section_words)

    non_empty_prose = [line.strip() for line in prose_lines if line.strip()]
    last_line = non_empty_prose[-1] if non_empty_prose else ""
    ends_cleanly = bool(
        last_line
        and not _ANY_HEADING_RE.match(last_line)
        and _TERMINAL_PUNCT_RE.search(last_line)
    )

    reasons: list[str] = []
    if word_count < min_words:
        reasons.append(f"cuerpo demasiado breve ({word_count} < {min_words} palabras)")
    if h2_count < min_h2_sections:
        reasons.append(
            f"estructura insuficiente ({h2_count} < {min_h2_sections} secciones ##)"
        )
    for sec in short_sections:
        reasons.append(
            f"sección truncada o sin desarrollo «{sec.heading}» "
            f"({sec.words} < {min_section_words} palabras)"
        )
    if not ends_cleanly:
        reasons.append("cierre truncado o encabezado huérfano al final")

    return ArticleSubstanceDecision(
        ok=not reasons,
        reasons=tuple(reasons),
        word_count=word_count,
        h2_count=h2_count,
        min_section_words=min_sec,
        short_sections=short_sections,
        ends_cleanly=ends_cleanly,
    )
