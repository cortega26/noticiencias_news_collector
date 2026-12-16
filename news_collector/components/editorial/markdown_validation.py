"""Markdown body normalization, executable-content blocking, and truncation guards.

Extracted from ``news_collector/components/editorial/ai_editor.py`` (Wave 3
SOLID split) so pure generated-article validation lives independently of LLM
orchestration and stage caching.
"""

from __future__ import annotations

import re

from news_collector.components.editorial.editorial_publication_artifact import (
    GeneratedArticleValidationError,
)

SOURCE_IDENTITY_COMMENT_RE = re.compile(
    r"<!--\s*source_identity:[\s\S]*?-->",
    flags=re.IGNORECASE,
)
FRONTMATTER_BLOCK_RE = re.compile(r"\A---\s*\n.*?\n---\s*\n*", flags=re.DOTALL)
SOURCE_FOOTER_RE = re.compile(
    r"(?mi)^\s*(?:\*{1,2}|_{1,2})?Fuente(?:\s+original)?(?:\*{1,2}|_{1,2})?:"
    r"(?:\*{1,2}|_{1,2})?\s*(?:\[[^\]]+\]\([^)]+\)|https?://\S+)\s*$"
)
_TRAILING_THEMATIC_BREAK_RE = re.compile(r"(?:\n\s*(?:---+|\*\*\*+|___+)\s*)+\Z")
_FENCE_DELIMITER_RE = re.compile(r"^\s*(```+|~~~+)")
_HEADING_LINE_RE = re.compile(r"^(\s{0,3})(#{1,6})\s+(.*\S)\s*$")
_NARRATIVE_WORD_RE = re.compile(r"\b[\wÁÉÍÓÚáéíóúÑñ'-]+\b", flags=re.UNICODE)
GENERATED_BODY_MIN_WORDS = 80
MAX_GENERATED_BODY_CHARS = 20_000
MIN_H2_SECTION_WORDS_GUARD = 25
_TERMINAL_ENDING_RE = re.compile(r"[.!?»\"')*_>]\s*$")
_FENCE_SENTINEL = "<<CODE_FENCE_BLOCK>>"

BLOCKED_GENERATED_BODY_PATTERNS = (
    re.compile(r"ilegible\s+y\s+corrupt", flags=re.IGNORECASE),
    re.compile(
        r"impidiendo\s+la\s+elaboraci[oó]n\s+de\s+un\s+texto",
        flags=re.IGNORECASE,
    ),
    re.compile(
        r"no\s+se\s+pudo\s+(?:elaborar|construir|redactar)\s+un\s+art[ií]culo",
        flags=re.IGNORECASE,
    ),
    re.compile(
        r"source\s+(?:was|is)\s+unreadable|content\s+provided\s+for\s+this\s+article\s+is\s+unreadable",
        flags=re.IGNORECASE,
    ),
)

_EXECUTABLE_SCRIPT_TAG = re.compile(
    r"<\s*(?:script|iframe|object|embed)\b", re.IGNORECASE
)
_EXECUTABLE_SVG_TAG = re.compile(r"<\s*svg\b[^>]*\bon[a-z]+\s*=", re.IGNORECASE)
_EXECUTABLE_EVENT_ATTR = re.compile(r"<\s*\w+[^>]*\son[a-z]+\s*=", re.IGNORECASE)
_EXECUTABLE_JAVASCRIPT_URL = re.compile(
    r"""(?xi)
    (?:href|src|action|formaction|data)\s*=\s*
    ["']?\s*javascript\s*:
    """,
)
_EXECUTABLE_JAVASCRIPT_MD_LINK = re.compile(r"\]\s*\(\s*javascript\s*:", re.IGNORECASE)
_EXECUTABLE_MDX_EXPR = re.compile(
    r"(?:^|\n)\s*(?:export\s+|import\s+.*\s+from\s+)" r"|\{[^}`]*(?:`[^`]*`[^}`]*)*\}"
)


def _extract_publishable_body(markdown: str) -> str:
    """Remove frontmatter/footer scaffolding so body quality checks inspect only article prose."""
    body = FRONTMATTER_BLOCK_RE.sub("", markdown.strip())
    body = SOURCE_IDENTITY_COMMENT_RE.sub("", body)
    body = SOURCE_FOOTER_RE.sub("", body)
    body = _TRAILING_THEMATIC_BREAK_RE.sub("", body.rstrip())
    return body.strip()


def _count_narrative_words(markdown: str) -> int:
    cleaned = _extract_publishable_body(markdown)
    cleaned = re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", cleaned)
    cleaned = re.sub(r"(?m)^\s*>\s?", "", cleaned)
    cleaned = re.sub(r"\[[^\]]+\]\([^)]+\)", " enlace ", cleaned)
    return len(_NARRATIVE_WORD_RE.findall(cleaned))


def _normalize_article_body_heading_levels(markdown: str) -> str:
    """Normalize article body headings to start at H2 and avoid skipped levels."""
    lines = markdown.split("\n")
    normalized_lines: list[str] = []
    active_fence: str | None = None
    previous_level = 1

    for line in lines:
        fence_match = _FENCE_DELIMITER_RE.match(line)
        if fence_match:
            fence_char = fence_match.group(1)[0]
            if active_fence is None:
                active_fence = fence_char
            elif active_fence == fence_char:
                active_fence = None
            normalized_lines.append(line)
            continue

        if active_fence is not None:
            normalized_lines.append(line)
            continue

        heading_match = _HEADING_LINE_RE.match(line)
        if not heading_match:
            normalized_lines.append(line)
            continue

        indent, hashes, text = heading_match.groups()
        level = len(hashes)
        normalized_level = max(2, level)
        if normalized_level > previous_level + 1:
            normalized_level = previous_level + 1

        normalized_lines.append(f"{indent}{'#' * normalized_level} {text}")
        previous_level = normalized_level

    return "\n".join(normalized_lines)


def _collect_heading_structure_issues(markdown: str) -> list[str]:
    body = _extract_publishable_body(markdown)
    if not body:
        return []

    issues: list[str] = []
    active_fence: str | None = None
    previous_level = 1

    for line_number, line in enumerate(body.split("\n"), start=1):
        fence_match = _FENCE_DELIMITER_RE.match(line)
        if fence_match:
            fence_char = fence_match.group(1)[0]
            if active_fence is None:
                active_fence = fence_char
            elif active_fence == fence_char:
                active_fence = None
            continue

        if active_fence is not None:
            continue

        heading_match = _HEADING_LINE_RE.match(line)
        if not heading_match:
            continue

        _indent, hashes, text = heading_match.groups()
        level = len(hashes)

        if level == 1:
            issues.append(f'body heading uses H1 at line {line_number}: "{text}"')
        elif level > previous_level + 1:
            issues.append(
                f'body heading skips from H{previous_level} to H{level} at line {line_number}: "{text}"'
            )

        previous_level = level
    return issues


def _strip_fenced_regions(text: str) -> str:
    """Remove code-fence regions so legitimate code snippets are not flagged."""
    lines = text.split("\n")
    result: list[str] = []
    active_fence: str | None = None
    for line in lines:
        fence_match = _FENCE_DELIMITER_RE.match(line)
        if fence_match:
            fence_char = fence_match.group(1)[0]
            if active_fence is None:
                active_fence = fence_char
                result.append("")
                continue
            elif active_fence == fence_char:
                active_fence = None
                result.append("")
                continue
        if active_fence is not None:
            result.append("")
        else:
            result.append(line)
    return "\n".join(result)


def _reject_executable_content(prose: str) -> None:
    """Raise if prose contains script-capable HTML, event handlers, javascript: URLs, or MDX/JSX."""
    for label, pattern in (
        ("script-capable element", _EXECUTABLE_SCRIPT_TAG),
        ("SVG with event handler", _EXECUTABLE_SVG_TAG),
        ("inline event handler", _EXECUTABLE_EVENT_ATTR),
        ("javascript: URL", _EXECUTABLE_JAVASCRIPT_URL),
        ("javascript: Markdown link", _EXECUTABLE_JAVASCRIPT_MD_LINK),
        ("MDX/JSX expression", _EXECUTABLE_MDX_EXPR),
    ):
        match = pattern.search(prose)
        if match:
            snippet = match.group(0)[:80]
            raise GeneratedArticleValidationError(
                f"Generated article contains executable {label}: {snippet}",
                error_code="editorial_executable_content_blocked",
            )


def _collapse_fenced_blocks(body: str) -> list[str]:
    """Replace fenced code blocks with a sentinel line so section checks see them."""
    out: list[str] = []
    active_fence: str | None = None
    for line in body.split("\n"):
        fence_match = _FENCE_DELIMITER_RE.match(line)
        if fence_match:
            fence_char = fence_match.group(1)[0]
            if active_fence is None:
                active_fence = fence_char
                out.append(_FENCE_SENTINEL)
            elif active_fence == fence_char:
                active_fence = None
            continue
        if active_fence is None:
            out.append(line)
    return out


def _extract_h2_sections_with_fences(
    body: str,
) -> tuple[list[tuple[str, list[str], bool]], str]:
    """Parse level-2 sections while preserving code-fence markers."""
    sections: list[tuple[str, list[str], bool]] = []
    current_h2: str | None = None
    current_lines: list[str] = []
    current_has_fence = False
    last_line = ""

    for line in _collapse_fenced_blocks(body):
        stripped = line.strip()
        if stripped:
            last_line = stripped
        heading_match = _HEADING_LINE_RE.match(line)
        if heading_match and len(heading_match.group(2)) == 2:
            if current_h2 is not None:
                sections.append((current_h2, current_lines, current_has_fence))
            current_h2, current_lines, current_has_fence = (
                heading_match.group(3).strip(),
                [],
                False,
            )
        elif current_h2 is not None:
            if stripped == _FENCE_SENTINEL:
                current_has_fence = True
            elif not heading_match:
                current_lines.append(line)

    if current_h2 is not None:
        sections.append((current_h2, current_lines, current_has_fence))
    return sections, last_line


def _reject_truncated_structure(body: str) -> None:
    """Plan 260: block dangling/amputated H2 sections and abrupt prose endings."""
    sections, last_line = _extract_h2_sections_with_fences(body)

    for heading_text, section_lines, has_fence in sections:
        if has_fence:
            continue
        section_text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", " ".join(section_lines))
        section_words = len(_NARRATIVE_WORD_RE.findall(section_text))
        if section_words < MIN_H2_SECTION_WORDS_GUARD:
            raise GeneratedArticleValidationError(
                f'Generated article section "{heading_text}" is truncated or under-developed '
                f"({section_words} < {MIN_H2_SECTION_WORDS_GUARD} words).",
                error_code="editorial_section_truncated",
            )

    if (
        last_line
        and last_line != _FENCE_SENTINEL
        and (
            _HEADING_LINE_RE.match(last_line)
            or not _TERMINAL_ENDING_RE.search(last_line)
        )
    ):
        raise GeneratedArticleValidationError(
            "Generated article body ends abruptly without terminal punctuation.",
            error_code="editorial_body_truncated",
        )


def validate_generated_article_markdown(markdown: str) -> None:
    """Block placeholder/error prose, thin bodies, executable HTML/MDX, and truncation."""
    body = _extract_publishable_body(markdown)
    normalized = re.sub(r"\s+", " ", body).strip()
    if not normalized:
        raise GeneratedArticleValidationError(
            "Generated article body is empty after removing metadata/footer scaffolding."
        )

    for pattern in BLOCKED_GENERATED_BODY_PATTERNS:
        if pattern.search(normalized):
            raise GeneratedArticleValidationError(
                "Generated article body contains placeholder/error language and cannot be published."
            )

    heading_issues = _collect_heading_structure_issues(markdown)
    if heading_issues:
        raise GeneratedArticleValidationError(
            f"Generated article body has invalid heading structure: {heading_issues[0]}",
            error_code="editorial_heading_structure_invalid",
        )

    word_count = _count_narrative_words(body)
    if word_count < GENERATED_BODY_MIN_WORDS:
        raise GeneratedArticleValidationError(
            f"Generated article body is too thin to publish safely ({word_count} < {GENERATED_BODY_MIN_WORDS} words)."
        )

    prose = _strip_fenced_regions(body)
    _reject_executable_content(prose)
    _reject_truncated_structure(body)


def _reason_indicates_missing_text(reason: str | None) -> bool:
    normalized = str(reason or "").strip().lower()
    if not normalized:
        return False
    markers = (
        "no text provided",
        "no content provided",
        "text is empty",
        "content is empty",
        "sin texto",
        "texto vacío",
        "texto vacio",
        "empty after removing",
        "too thin to publish safely",
    )
    return any(marker in normalized for marker in markers)
