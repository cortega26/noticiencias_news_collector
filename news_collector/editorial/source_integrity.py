"""Deterministic source and claim integrity rules for generated articles.

Plan 211. Four draft PRs reached the frontend with defects no gate caught: an
invented DOI and paper title (HTTP 404), a source dated two years before the
article, a university homepage listed as a source, author claims marked
``confirmed`` although an independent expert disputed them, a loose headline
line at the top of the body, a ``#hashtag`` that breaks a frontend test, and a
person named differently in the frontmatter and in the body.

The generation model produces ``sources`` and ``fact_check`` itself, so it
cannot police them. These rules compare the generated fields with the
*ingested evidence* and repair or flag what they find.

Pure stdlib: no network, no DB, no LLM. ``ground_sources``,
``downgrade_unattributed_certainty`` and the two body sanitizers repair their
input; the ``find_*`` helpers are advisory and only report.

Complements ``editorial/grounding.py`` (numbers, scope, hype), which stays
advisory and is not duplicated here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import urlsplit

from news_collector.editorial.primary_sources import DOI_RE, doi_of, normalize_doi
from news_collector.editorial.scientific_notation import (
    format_scientific_notation,
    to_subscript,
    to_superscript,
)

# A DOI is a stable identifier: it either appears in the evidence or it does
# not. The pattern is primary_sources.DOI_RE (plan 249: one DOI extractor);
# these wrappers only add the evidence-specific boundaries.
_EVIDENCE_DOI_RE = re.compile(
    rf"(?<![0-9A-Za-z._/-])(?:{DOI_RE.pattern})", DOI_RE.flags
)
_DOI_RESOLVER_RE = re.compile(
    rf"(?<![0-9A-Za-z.-])(?:https?://)?(?:dx\.)?doi\.org/({DOI_RE.pattern})",
    DOI_RE.flags,
)
_TRAILING_PUNCT = ".,;:)]}'\""

# Source dates are kept only when they are plausible for the article: not after
# it and at most this many days before it.
SOURCE_DATE_MAX_AGE_DAYS = 90


def _norm_url(url: str) -> str:
    """Compare URLs ignoring scheme, ``www.``, query, fragment and trailing slash."""
    parts = urlsplit(url.strip())
    host = parts.netloc.lower().removeprefix("www.")
    path = parts.path.rstrip("/")
    return f"{host}{path}".lower()


def _is_homepage(url: str) -> bool:
    parts = urlsplit(url.strip())
    return bool(parts.netloc) and parts.path.strip("/") == ""


def _as_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if len(text) == 10:
            try:
                return date.fromisoformat(text)
            except ValueError:
                return None
        normalized = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
        try:
            return datetime.fromisoformat(normalized).date()
        except ValueError:
            return None
    return None


# Inline LaTeX math delimiters in scraped arXiv/journal titles (Plan 270):
# matches `$τ$`, `$\alpha_s$`, `$CO_2$` without touching currency like `$500`
# or `$10 millones`. Numeric spans are only treated as math when they carry an
# explicit script (`$10^{-5}$`), never plain currency (`$10`).
_INLINE_LATEX_RE = re.compile(r"\$([^$\d\s][^$]{0,40})\$")
_NUMERIC_SCRIPT_LATEX_RE = re.compile(
    r"\$(\d+(?:[.,]\d+)?(?:[_^](?:\{[^{}]*\}|[^\s$])))\$"
)
_LATEX_SCRIPT_RE = re.compile(r"([_^])(?:\{([^{}]*)\}|(.))")
_LATEX_MACROS: tuple[tuple[str, str], ...] = (
    (r"\Lambda", "Λ"),
    (r"\lambda", "λ"),
    (r"\Delta", "Δ"),
    (r"\delta", "δ"),
    (r"\Sigma", "Σ"),
    (r"\sigma", "σ"),
    (r"\Omega", "Ω"),
    (r"\omega", "ω"),
    (r"\alpha", "α"),
    (r"\beta", "β"),
    (r"\gamma", "γ"),
    (r"\epsilon", "ε"),
    (r"\varepsilon", "ε"),
    (r"\theta", "θ"),
    (r"\mu", "μ"),
    (r"\pi", "π"),
    (r"\tau", "τ"),
    (r"\phi", "φ"),
    (r"\varphi", "φ"),
    (r"\times", "×"),
    (r"\pm", "±"),
    (r"\approx", "≈"),
    (r"\sim", "~"),
    (r"\leq", "≤"),
    (r"\geq", "≥"),
)


def _latex_script(match: re.Match[str]) -> str:
    marker = match.group(1)
    body = match.group(2) if match.group(2) is not None else match.group(3)
    return to_subscript(body) if marker == "_" else to_superscript(body)


def _latex_span_to_text(match: re.Match[str]) -> str:
    inner = match.group(1)
    for macro, symbol in _LATEX_MACROS:
        inner = re.sub(rf"{re.escape(macro)}(?![A-Za-z])", symbol, inner)
    inner = re.sub(r"\\[A-Za-z]+\s*", "", inner)
    inner = _LATEX_SCRIPT_RE.sub(_latex_script, inner)
    inner = inner.replace("{", "").replace("}", "")
    inner = re.sub(r"[_^]", "", inner)
    return format_scientific_notation(inner.strip())


def strip_inline_latex(text: str) -> str:
    """Replace unrendered inline ``$...$`` LaTeX spans with Unicode text.

    Sub/superscript scripts become Unicode characters (``$CO_2$`` → ``CO₂``,
    ``$10^{-5}$`` → ``10⁻⁵``) instead of being flattened. Leaves currency
    figures (``$500``, ``$10 millones``) untouched because plain numeric spans
    are not math unless they carry an explicit script.
    """
    if not text or "$" not in text:
        return text
    converted = _NUMERIC_SCRIPT_LATEX_RE.sub(_latex_span_to_text, text)
    return _INLINE_LATEX_RE.sub(_latex_span_to_text, converted)


@dataclass(frozen=True)
class SourceGrounding:
    """Outcome of :func:`ground_sources`."""

    sources: list[dict[str, Any]]
    dropped: list[str] = field(default_factory=list)
    dates_removed: list[str] = field(default_factory=list)
    primary_added: bool = False
    source_date_filled: bool = False
    latex_sanitized: bool = False

    @property
    def changed(self) -> bool:
        return bool(
            self.dropped
            or self.dates_removed
            or self.primary_added
            or self.source_date_filled
            or self.latex_sanitized
        )


def _is_grounded(
    url: str,
    *,
    primary: str | None,
    evidence_urls: frozenset[str],
    evidence_dois: frozenset[str],
) -> bool:
    if primary and _norm_url(url) == primary:
        return True
    if _is_homepage(url):
        return False
    if _norm_url(url) in evidence_urls:
        return True
    doi = doi_of(url)
    return doi is not None and doi in evidence_dois


def _plausible_source_date(when: Any, published: date | None) -> bool:
    parsed = _as_date(when)
    return (
        parsed is not None
        and published is not None
        and parsed <= published
        and published - parsed <= timedelta(days=SOURCE_DATE_MAX_AGE_DAYS)
    )


def _valid_ingested_source_date(source_date: Any, published: date | None) -> str | None:
    parsed = _as_date(source_date)
    if parsed is None:
        return None
    if published is not None and parsed > published:
        return None
    return parsed.isoformat()


def _backfill_base_source_date(
    item: dict[str, Any],
    *,
    is_base_source: bool,
    ingested_iso: str | None,
    published: date | None,
) -> bool:
    if not is_base_source or not ingested_iso:
        return False
    current = item.get("date")
    if not current:
        item["date"] = ingested_iso
        return True
    current_date = _as_date(current)
    ingested_date = _as_date(ingested_iso)
    if (
        published is not None
        and current_date == published
        and ingested_date is not None
        and ingested_date < published
    ):
        item["date"] = ingested_iso
        return True
    return False


def _sanitize_source_title(item: dict[str, Any]) -> bool:
    raw_title = item.get("title")
    if not isinstance(raw_title, str):
        return False
    clean_title = format_scientific_notation(strip_inline_latex(raw_title))
    if clean_title == raw_title:
        return False
    item["title"] = clean_title
    return True


def ground_sources(
    sources: Sequence[Mapping[str, Any]],
    *,
    source_url: str | None,
    source_title: str | None,
    source_publisher: str | None,
    evidence_text: str,
    article_date: Any,
    source_date: Any = None,
) -> SourceGrounding:
    """Keep only sources the ingested evidence supports.

    A source survives when its URL is the article's own ``source_url``, occurs
    as an exact normalized URL in ``evidence_text``, or is a DOI that occurs
    there as a complete identifier. Bare homepages are never sources. When
    nothing survives, the primary source is added with the known title and
    publisher, so ``sources`` is never empty because of this rule. A date
    survives only when ISO, not after the article and at most
    ``SOURCE_DATE_MAX_AGE_DAYS`` before it. When ``source_date`` (the verified
    ingested publication date of ``source_url``, Plan 267) is supplied and not
    after ``article_date``, it is deterministically stamped onto the entry
    matching ``source_url`` whenever omitted, removed as implausible, or
    erroneously copied from Noticiencias' newer publication date.
    """
    primary = _norm_url(source_url) if source_url else None
    evidence_url_texts = tuple(
        m.group(0).rstrip(_TRAILING_PUNCT)
        for m in re.finditer(
            r"https?://[^\s\"'<>)\]]+", evidence_text, flags=re.IGNORECASE
        )
    )
    evidence_urls = frozenset(_norm_url(url) for url in evidence_url_texts)
    evidence_dois = frozenset(
        {
            normalize_doi(match.group(0))
            for match in _EVIDENCE_DOI_RE.finditer(evidence_text)
        }
        | {
            normalize_doi(match.group(1))
            for match in _DOI_RESOLVER_RE.finditer(evidence_text)
        }
        | {doi for url in evidence_url_texts if (doi := doi_of(url)) is not None}
    )
    published = _as_date(article_date)
    ingested_source_iso = _valid_ingested_source_date(source_date, published)

    kept: list[dict[str, Any]] = []
    dropped: list[str] = []
    dates_removed: list[str] = []
    source_date_filled = False
    latex_sanitized = False
    for raw in sources:
        item = dict(raw)
        if _sanitize_source_title(item):
            latex_sanitized = True
        url = str(item.get("url") or "").strip()
        if not url or not _is_grounded(
            url,
            primary=primary,
            evidence_urls=evidence_urls,
            evidence_dois=evidence_dois,
        ):
            dropped.append(url or str(item.get("title") or "(sin URL)"))
            continue
        is_base_source = bool(primary and _norm_url(url) == primary)
        when = item.get("date")
        matches_ingested = bool(
            is_base_source
            and ingested_source_iso
            and when
            and _as_date(when) == _as_date(ingested_source_iso)
        )
        if (
            when
            and not matches_ingested
            and not _plausible_source_date(when, published)
        ):
            dates_removed.append(f"{url} ({when})")
            item.pop("date")
        if _backfill_base_source_date(
            item,
            is_base_source=is_base_source,
            ingested_iso=ingested_source_iso,
            published=published,
        ):
            source_date_filled = True
        kept.append(item)

    if not kept and not source_url:
        # Nothing to ground against and no primary source to fall back on:
        # dropping everything would leave the article without sources.
        return SourceGrounding([dict(s) for s in sources])

    primary_added = False
    if source_url and not kept:
        entry: dict[str, Any] = {
            "title": format_scientific_notation(
                strip_inline_latex((source_title or source_url).strip())
            ),
            "url": source_url,
        }
        if source_publisher:
            entry["publisher"] = source_publisher
        if ingested_source_iso:
            entry["date"] = ingested_source_iso
            source_date_filled = True
        kept.insert(0, entry)
        primary_added = True
    return SourceGrounding(
        kept,
        dropped,
        dates_removed,
        primary_added,
        source_date_filled,
        latex_sanitized,
    )


# Categorical wording: what a source usually attributes to its authors and an
# article must not state as established fact when it carries an uncertainty note.
_CATEGORICAL_RE = re.compile(
    r"\b(m[aá]s\s+(?:antigu[ao]|s[oó]lid[ao]|import\w+|grande)s?|"
    r"prim(?:er|era|eros|eras)|[uú]nic[oa]s?|"
    r"explica(?:n|r[ií]a)?|demuestr\w+|demostr\w+|confirm[oó]\w*|"
    r"prueba(?:s)?\s+(?:qu[ií]mica|definitiva|concluyente)\w*|"
    r"resuelve\w*|cura\w*|causa(?:n)?)\b",
    re.IGNORECASE,
)


# Explicit attribution or methodological scope qualifiers (Plan 265): a claim
# that already states its attribution or preclinical/preliminary scope is not
# unattributed certainty, so we avoid over-downgrading well-caveated facts.
_SCOPED_OR_ATTRIBUTED_RE = re.compile(
    r"\b(seg[uú]n\s+(?:los\s+autores|el\s+estudio|el\s+equipo|la\s+investigaci[oó]n|"
    r"el\s+informe|el\s+comunicado)|"
    r"en\s+(?:ratones|roedores|ratas|modelos?\s+animales?|c[eé]lulas|cultivos?|"
    r"laboratorio|simulaci[oó]n|r[eé]plicas?|vitro|silico)|"
    r"preprint|sin\s+revisi[oó]n\s+por\s+pares|preliminar\w*|"
    r"falta\s+validaci[oó]n|a[uú]n\s+no\s+se\s+ha\s+probado)\b",
    re.IGNORECASE,
)


def downgrade_unattributed_certainty(
    fact_check: Sequence[Mapping[str, Any]],
    *,
    requires_uncertainty_note: bool,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Lower ``confirmed`` to ``uncertain`` for categorical claims under a caveat.

    Only applies when the article declares an uncertainty note and the claim
    lacks explicit attribution or methodological scope qualifiers. ``uncertain``
    is advisory and never blocks, so this cannot mask a ``disputed`` verdict;
    the disputed gate reads the verifier's own output, not this list.
    """
    items = [dict(item) for item in fact_check]
    if not requires_uncertainty_note:
        return items, []
    downgraded: list[str] = []
    for item in items:
        label = str(item.get("label") or "")
        if (
            item.get("status") == "confirmed"
            and _CATEGORICAL_RE.search(label)
            and not _SCOPED_OR_ATTRIBUTED_RE.search(label)
        ):
            item["status"] = "uncertain"
            downgraded.append(label)
    return items, downgraded


_HASHTAG_RE = re.compile(r"(?<![\w&/#])#(?=[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]\w)")


def strip_stray_hashtags(body: str) -> tuple[str, int]:
    """Remove the ``#`` of inline hashtags; Markdown headings are untouched."""
    out: list[str] = []
    count = 0
    in_fence = False
    for line in body.split("\n"):
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
        if in_fence or re.match(r"\s{0,3}#{1,6}\s", line):
            out.append(line)
            continue
        new, n = _HASHTAG_RE.subn("", line)
        count += n
        out.append(new)
    return "\n".join(out), count


_SENTENCE_END = '.?!…»"”:;'
_MAX_HEADLINE_LEN = 160


def strip_leading_headline_line(body: str) -> tuple[str, str | None]:
    """Drop a loose headline line that duplicates the title at the top of the body.

    The line must be a single short line, either fully bold or without closing
    punctuation, followed by a blank line and a paragraph. Real lead sentences
    end in punctuation, so they are never removed.
    """
    stripped = body.lstrip("\n")
    lines = stripped.split("\n")
    if len(lines) < 3 or lines[1].strip():
        return body, None
    first = lines[0].strip()
    if not first or first.startswith(("#", ">", "-", "|", "<", "* ", "1.")):
        return body, None
    fully_bold = first.startswith("**") and first.endswith("**") and len(first) > 4
    if len(first) > _MAX_HEADLINE_LEN:
        return body, None
    if not (fully_bold or first[-1] not in _SENTENCE_END) or not lines[2].strip():
        return body, None
    return "\n".join(lines[2:]).lstrip("\n"), first


_NAME_RE = re.compile(
    r"\b([A-ZÁÉÍÓÚÑ][a-záéíóúñü]{2,})\s+([A-ZÁÉÍÓÚÑ][a-záéíóúñü]{2,})\b"
)


def find_name_inconsistencies(frontmatter_texts: Iterable[str], body: str) -> list[str]:
    """Full names in the frontmatter whose surname appears in the body alone.

    ``Valeriy Mazur`` in a summary while the body says ``Pavlo Mazur`` is the
    pattern. Advisory: place names and institutions can match too.
    """
    flagged: list[str] = []
    for text in frontmatter_texts:
        for match in _NAME_RE.finditer(text):
            full, surname = match.group(0), match.group(2)
            if full in body or full in flagged:
                continue
            if re.search(rf"\b{re.escape(surname)}\b", body):
                flagged.append(full)
    return flagged


_SECOND_PERSON_RE = re.compile(
    r"\b(tus?|te has preguntado|has o[ií]do|imagina|sab[ií]as que|puedes)\b",
    re.IGNORECASE,
)


def find_second_person_address(body: str) -> list[str]:
    """Spans addressing the reader directly; the house voice is third person."""
    return [m.group(0) for m in _SECOND_PERSON_RE.finditer(body)]
