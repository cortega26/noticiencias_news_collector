"""Deterministic editorial grounding check (advisory).

Article 2315 passed every gate yet published figures, populations and scope
claims that its source never made ("miles de células", "millones de personas en
América Latina", rodent/fibrosis/GMP), plus stray typography (U+2011, U+202F).
The ``fact_check`` block is produced by the same model that writes the text, so
it cannot catch this. This module compares the generated article against the
*source text* with cheap, explainable rules:

1. ``number``            – every figure in the generated fields must occur in the source.
2. ``vague_quantifier``  – "miles/millones/decenas…" need a matching source quantifier.
3. ``scope_claim``       – populations/regions/models absent from the source.
4. ``overclaim``         – hype lexicon ("revolucionario", "sin precedentes"…).
5. ``hygiene``           – invisible/non-breaking characters, untranslated glossary terms.
6. ``fact_check``        – a ``confirmed`` item whose label is itself ungrounded.

Pure stdlib + PyYAML: no network, no DB, no LLM. Like readability, the output is
advisory (fail-open) until the backtest shows a precision worth blocking on.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Mapping, Sequence, Tuple

import yaml

from news_collector.editorial.hero_alt import is_boilerplate_alt
from news_collector.editorial.uncertainty import find_replica_scope_mismatches

# Below this many characters the stored source is usually a feed teaser, not the
# text the article was written from: grounding against it would be all noise.
MIN_SOURCE_CHARS = 1500

ERROR = "error"
WARN = "warn"

_FRONTMATTER_RE = re.compile(r"\A\s*---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.DOTALL)
_NUMBER_RE = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)*")
_WORD_BOUNDARY = r"(?<!\w){}(?!\w)"
# "4.1 billion" in an English source is "4.100 millones" in Spanish: the
# translation changes the digits, not the figure (run 253, 2026-12-08).
_SCALED_RE = re.compile(
    r"(?<![\w.,])(\d{1,3}(?:,\d{3})+|\d+(?:[.,]\d+)?)\s*"
    r"(thousand|million|billion|bn|trillion)(?!\w)"
)
_SCALE_EXP = {"thousand": 3, "million": 6, "billion": 9, "bn": 9, "trillion": 12}

# Frontmatter fields whose text is the article's own claims (glossary, sources
# and dates are reference material and are not checked).
_CLAIM_FIELDS = (
    "title",
    "excerpt",
    "summary_points",
    "why_it_matters",
    "fact_check",
    "headlines_variants",
    "confidence",
    "uncertainty_note",
    "evidence_detail",
    "known_points",
    "open_questions",
)

_EN_UNITS = (
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
    "twenty",
)
_ES_UNITS = (
    "cero",
    "uno",
    "dos",
    "tres",
    "cuatro",
    "cinco",
    "seis",
    "siete",
    "ocho",
    "nueve",
    "diez",
    "once",
    "doce",
    "trece",
    "catorce",
    "quince",
    "dieciséis",
    "diecisiete",
    "dieciocho",
    "diecinueve",
    "veinte",
)

_ES_NUMBER_WORDS = tuple(_ES_UNITS[1:]) + (
    "treinta",
    "cuarenta",
    "cincuenta",
    "sesenta",
    "setenta",
    "ochenta",
    "noventa",
    "cien",
    "ciento",
)

_NUMBER_WORDS = {
    **{w: str(i) for i, w in enumerate(_EN_UNITS)},
    **{w: str(i) for i, w in enumerate(_ES_UNITS)},
    "thirty": "30",
    "forty": "40",
    "fifty": "50",
    "sixty": "60",
    "seventy": "70",
    "eighty": "80",
    "ninety": "90",
    "hundred": "100",
    "treinta": "30",
    "cuarenta": "40",
    "cincuenta": "50",
    "sesenta": "60",
    "setenta": "70",
    "ochenta": "80",
    "noventa": "90",
    "cien": "100",
}

# (Spanish regex, source alternatives). Flagged when the generated text uses the
# Spanish form and the source contains none of the alternatives.
_VAGUE = (
    (r"miles", ("thousand",)),
    (r"millones", ("million",)),
    (r"billones", ("billion", "trillion")),
    (r"decenas", ("dozens", "tens of", "ten ")),
    (r"cientos|centenares", ("hundreds", "hundred")),
)
# Plan 226: a vague Spanish quantity is also grounded by an exact source figure
# of that magnitude ("miles de usuarios" for "200,000 people"). Exponent range
# of the figure (10**lo .. 10**hi) that each form summarizes.
_VAGUE_MAGNITUDE = {
    "miles": (3, 5),
    "millones": (6, 8),
    "billones": (9, 14),
    "decenas": (1, 1),
    "cientos": (2, 2),
    "centenares": (2, 2),
}
_FIGURE_RE = re.compile(
    r"(?<![\w.,])\d{1,3}(?:[,\u00a0 ]\d{3})+(?![\d])|(?<![\w.,])\d+(?![\d,.]\d)"
)


def _source_magnitudes(source: str) -> set[int]:
    """Decimal exponents of the plain figures in ``source`` (12 -> 1, 200,000 -> 5)."""
    out: set[int] = set()
    for raw in _FIGURE_RE.findall(source):
        digits = re.sub(r"\D", "", raw)
        if digits and int(digits) > 0:
            out.add(len(digits.lstrip("0")) - 1)
    return out


_SCOPE = (
    (
        "América Latina / Latinoamérica",
        r"am[eé]rica latina|latinoam[eé]rica|iberoam[eé]rica",
        ("latin america", "latam", "south america"),
    ),
    (
        "modelos en roedores",
        r"roedores?|ratones?|murin[oa]s?",
        ("rodent", "mice", "mouse", "murine", "rat ", "rats"),
    ),
    ("fibrosis", r"fibrosis", ("fibro",)),
    (
        "manufactura GMP",
        r"\bGMP\b|buenas pr[aá]cticas de fabricaci[oó]n",
        ("gmp", "good manufacturing"),
    ),
    (
        "ensayo clínico / humanos",
        r"ensayos? cl[ií]nicos?",
        ("clinical trial", "clinical study", "patients", "participants"),
    ),
    (
        "a nivel mundial",
        r"en todo el mundo|a nivel mundial|globalmente",
        ("worldwide", "global", "around the world", "world"),
    ),
)

# (Spanish regex, English source equivalents): a faithful translation of hype
# that the source itself uses is not the writer's overclaim.
_OVERCLAIMS = (
    (r"revolucionari[oa]s?", ("revolutionary", "revolutionize", "revolutionise")),
    (r"sin precedentes", ("unprecedented", "never before", "first of its kind")),
    (r"milagros[oa]s?", ("miracle", "miraculous")),
    (r"cambiar[aá] (?:para siempre|el mundo)", ("change the world", "forever")),
    (r"soluci[oó]n definitiva", ("ultimate solution", "definitive solution", "cure")),
    (r"soluci[oó]n de salud p[uú]blica", ("public health solution",)),
    (
        r"(?:paso|momento|d[ií]a|hito) hist[oó]rico",
        ("historic", "milestone", "landmark"),
    ),
    (r"gran avance", ("breakthrough", "major advance", "major step")),
)

_HYGIENE_CHARS = {
    "\u2011": "guion no separable (U+2011)",
    "\u202f": "espacio fino no separable (U+202F)",
    "\u00a0": "espacio no separable (U+00A0)",
    "\u200b": "espacio de ancho cero (U+200B)",
    "\u2060": "word joiner (U+2060)",
    "\ufeff": "BOM (U+FEFF)",
}
_HYGIENE_REPAIR = {
    "\u2011": "-",
    "\u202f": " ",
    "\u00a0": " ",
    "\u200b": "",
    "\u2060": "",
    "\ufeff": "",
}

_ANGLICISMS = (
    "bead",
    "beads",
    "insulin-producing",
    "scale-up",
    "outcome",
    "outcomes",
    "workflow",
    "endpoint",
    "endpoints",
    "cutoff",
)


@dataclass(frozen=True)
class GroundingFinding:
    kind: str
    severity: str
    field: str
    snippet: str
    detail: str = ""
    value: str = ""

    def as_dict(self) -> Dict[str, str]:
        return {
            "kind": self.kind,
            "severity": self.severity,
            "field": self.field,
            "snippet": self.snippet,
            "detail": self.detail,
        }


@dataclass
class GroundingReport:
    findings: List[GroundingFinding] = field(default_factory=list)
    checked_fields: int = 0
    source_chars: int = 0
    skipped_reason: str = ""

    @property
    def errors(self) -> List[GroundingFinding]:
        return [f for f in self.findings if f.severity == ERROR]

    @property
    def warnings(self) -> List[GroundingFinding]:
        return [f for f in self.findings if f.severity == WARN]

    def by_kind(self) -> Dict[str, int]:
        out: Dict[str, int] = {}
        for f in self.findings:
            out[f.kind] = out.get(f.kind, 0) + 1
        return out

    def stage_details(self, top: int = 5) -> Dict[str, Any]:
        ranked = sorted(self.findings, key=lambda f: f.severity != ERROR)
        return {
            "errors": len(self.errors),
            "warnings": len(self.warnings),
            "by_kind": self.by_kind(),
            "source_chars": self.source_chars,
            "skipped_reason": self.skipped_reason,
            "findings": [f.as_dict() for f in ranked[:top]],
        }


# ---------------------------------------------------------------- normalizing


def normalize_text_hygiene(text: str) -> str:
    """Deterministic repair of invisible/non-breaking characters."""
    for bad, good in _HYGIENE_REPAIR.items():
        text = text.replace(bad, good)
    return text


_GROUPED_SPACE_RE = re.compile(r"(?<=\d)[ ](?=\d{3}(?!\d))")


def repair_text_hygiene(text: str) -> Tuple[str, int]:
    """``normalize_text_hygiene`` plus the number of characters it replaced."""
    repaired = normalize_text_hygiene(text)
    return repaired, sum(text.count(bad) for bad in _HYGIENE_REPAIR)


def _fold(text: str) -> str:
    """Lowercase NFKC text with space-grouped thousands joined ("30 000" -> "30000")."""
    folded = unicodedata.normalize("NFKC", text).lower()
    return _GROUPED_SPACE_RE.sub("", folded)


def fold_text(text: str) -> str:
    """Public alias of the folding used for source comparison (plan 212)."""
    return _fold(text)


def _number_forms(token: str) -> set[str]:
    """Readings of a numeric token (Spanish and English separators)."""
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", token):
        # Grouped thousands ("1,500" / "1.500"): only the integer reading, or
        # "1,500" in a source would also ground an unsupported "1,5".
        return {token, re.sub(r"[.,]", "", token)}
    forms = {token, token.replace(",", ".")}
    return {f.rstrip("0").rstrip(".") if "." in f else f for f in forms}


def _numbers_in(text: str) -> List[Tuple[str, set[str], int]]:
    text = _fold(text)
    out = [
        (m.group(0), _number_forms(m.group(0)), m.start())
        for m in _NUMBER_RE.finditer(text)
    ]
    return out


def _scaled_forms(folded: str) -> set[str]:
    """Integer readings of scaled source figures, whole and counted in miles/millones.

    "4.1 billion" -> 4100000000, 4100000 (miles) and 4100 (millones), so the
    Spanish "4.100 millones" or "4.100.000.000" is grounded. Only exact integers:
    a reading with leftover decimals is not a figure a translation would write.
    """
    out: set[str] = set()
    for raw, word in _SCALED_RE.findall(folded):
        if re.fullmatch(r"\d{1,3}(?:,\d{3})+", raw):
            mantissa = Decimal(raw.replace(",", ""))
        else:
            mantissa = Decimal(raw.replace(",", "."))
        value = mantissa.scaleb(_SCALE_EXP[word])
        for unit in (0, 3, 6):  # unidades, miles, millones
            reading = value.scaleb(-unit)
            if reading == reading.to_integral_value() and reading > mantissa:
                out.add(str(int(reading)))
    return out


def _source_number_set(source: str) -> set[str]:
    folded = _fold(source)
    forms: set[str] = set()
    for _, f, _pos in _numbers_in(folded):
        forms |= f
    forms |= _scaled_forms(folded)
    for word, digits in _NUMBER_WORDS.items():
        if re.search(_WORD_BOUNDARY.format(re.escape(word)), folded):
            forms.add(digits)
    return forms


def _snippet(text: str, start: int, width: int = 70) -> str:
    lo, hi = max(0, start - width // 2), min(len(text), start + width)
    return re.sub(r"\s+", " ", text[lo:hi]).strip()


# ------------------------------------------------------------------- parsing


def _split_frontmatter(markdown: str) -> Tuple[Mapping[str, Any], str]:
    match = _FRONTMATTER_RE.match(markdown or "")
    if not match:
        return {}, markdown or ""
    try:
        loaded = yaml.safe_load(match.group(1))
    except yaml.YAMLError:
        loaded = None
    return (loaded if isinstance(loaded, dict) else {}), match.group(2)


def _field_texts(value: Any) -> List[str]:
    """Strings inside a frontmatter value (str, mapping values, list items or
    ``label``/``text`` of list-of-mapping items such as ``fact_check``)."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, Mapping):
        return [v for v in value.values() if isinstance(v, str)]
    texts: List[str] = []
    if isinstance(value, Sequence):
        for item in value:
            if isinstance(item, Mapping):
                item = item.get("label") or item.get("text")
            if isinstance(item, str):
                texts.append(item)
    return texts


_URL_IN_TEXT_RE = re.compile(r"https?://[^\s)\]>\"']+")
_HTML_COMMENT_RE = re.compile(r"<!--[\s\S]*?-->")
_SOURCE_FOOTER_RE = re.compile(
    r"(?mi)^\s*(?:\*{1,2}|_{1,2})?Fuente(?:\s+original)?(?:\*{1,2}|_{1,2})?:"
    r"(?:\*{1,2}|_{1,2})?\s*(?:\[[^\]]+\]\([^)]+\)|https?://\S+)\s*$"
)


def extract_claim_segments(markdown: str) -> List[Tuple[str, str]]:
    """``(field, text)`` pairs of the article's own claims (frontmatter fields
    plus body). Tolerates missing/invalid frontmatter (body only)."""
    meta, body = _split_frontmatter(markdown)
    segments = [
        (key, text) for key in _CLAIM_FIELDS for text in _field_texts(meta.get(key))
    ]
    body = re.sub(r"```.*?```", " ", body, flags=re.DOTALL)
    body = _HTML_COMMENT_RE.sub(" ", body)
    body = _SOURCE_FOOTER_RE.sub("", body)
    if body.strip():
        segments.append(("body", body))
    return segments


# --------------------------------------------------------------------- rules


def _check_numbers(
    field_name: str, text: str, source_numbers: set[str]
) -> List[GroundingFinding]:
    out = []
    # Mask URLs with equal-length spaces so numeric article IDs/dates inside
    # links never trigger false-positive unsupported-number blocks while
    # preserving snippet offsets and keeping DOI checks intact elsewhere.
    scrubbed = _URL_IN_TEXT_RE.sub(lambda m: " " * len(m.group(0)), text)
    for raw, forms, pos in _numbers_in(scrubbed):
        if forms & source_numbers:
            continue
        out.append(
            GroundingFinding(
                "number",
                ERROR,
                field_name,
                _snippet(text, pos),
                f"la cifra «{raw}» no aparece en la fuente",
                value=raw,
            )
        )
    return out


def _check_vague(field_name: str, text: str, source: str) -> List[GroundingFinding]:
    out = []
    folded = _fold(text)
    magnitudes = _source_magnitudes(source)
    for pattern, alternatives in _VAGUE:
        for m in re.finditer(_WORD_BOUNDARY.format(f"(?:{pattern})"), folded):
            if any(a in source for a in alternatives):
                continue
            lo, hi = _VAGUE_MAGNITUDE.get(m.group(0), (99, 99))
            if (
                m.group(0) == "miles"
                and folded[m.end() : m.end() + 12] == " de millones"
            ):
                lo, hi = 9, 11  # "miles de millones" is billions, not thousands
            if any(lo <= mag <= hi for mag in magnitudes):
                continue
            before = folded[max(0, m.start() - 16) : m.start()]
            if re.search(r"[\d$€]\s*$", before) or re.search(
                r"(?<!\w)(?:mil|" + "|".join(_ES_NUMBER_WORDS) + r")\s+$", before
            ):
                continue  # "2.200 millones", "treinta mil millones": a figure
            out.append(
                GroundingFinding(
                    "vague_quantifier",
                    ERROR,
                    field_name,
                    _snippet(text, m.start()),
                    f"«{m.group(0)}» sin cantidad equivalente en la fuente",
                    value=m.group(0),
                )
            )
    return out


def _check_scope(
    field_name: str, text: str, source: str, allow: Iterable[str]
) -> List[GroundingFinding]:
    out = []
    folded = _fold(text)
    allowed = {_fold(a) for a in allow}
    for label, pattern, alternatives in _SCOPE:
        if _fold(label) in allowed:
            continue
        if label.startswith("América Latina") and field_name == "why_it_matters":
            continue  # editorial-voice framing for the LatAm audience
        for m in re.finditer(pattern, folded, flags=re.IGNORECASE):
            if m.group(0) in allowed or any(a in source for a in alternatives):
                continue
            out.append(
                GroundingFinding(
                    "scope_claim",
                    WARN,
                    field_name,
                    _snippet(text, m.start()),
                    f"alcance «{label}» no respaldado por la fuente",
                )
            )
            break  # one finding per label per segment
    return out


def _check_overclaims(
    field_name: str, text: str, source: str
) -> List[GroundingFinding]:
    out = []
    folded = _fold(text)
    for pattern, alternatives in _OVERCLAIMS:
        m = re.search(pattern, folded)
        if (
            m
            and m.group(0) not in source
            and not any(a in source for a in alternatives)
        ):
            out.append(
                GroundingFinding(
                    "overclaim",
                    WARN,
                    field_name,
                    _snippet(text, m.start()),
                    f"lenguaje exagerado «{m.group(0)}»",
                )
            )
    return out


def _check_hygiene(field_name: str, text: str) -> List[GroundingFinding]:
    out = []
    for char, name in _HYGIENE_CHARS.items():
        idx = text.find(char)
        if idx != -1:
            out.append(
                GroundingFinding(
                    "hygiene",
                    WARN,
                    field_name,
                    _snippet(text, idx),
                    f"carácter especial: {name} ({text.count(char)}×)",
                )
            )
    folded = text.lower()
    for term in _ANGLICISMS:
        m = re.search(_WORD_BOUNDARY.format(re.escape(term)), folded)
        if m:
            out.append(
                GroundingFinding(
                    "hygiene",
                    WARN,
                    field_name,
                    _snippet(text, m.start()),
                    f"anglicismo sin traducir «{term}»",
                )
            )
    return out


def _check_replica_scope(meta: Mapping[str, Any]) -> List[GroundingFinding]:
    """Warn when summary-level results read as obtained on the authentic
    object while the post's own `uncertainty_note` confines them to
    replicas/models (Codex P2 on frontend PR #191). Advisory only."""
    if not isinstance(meta, Mapping):
        return []
    mismatches = find_replica_scope_mismatches(
        meta,
        requires_uncertainty_note=bool(meta.get("requires_uncertainty_note")),
        uncertainty_note=meta.get("uncertainty_note"),
    )
    return [
        GroundingFinding(
            "replica_scope",
            WARN,
            mismatch.split(":", 1)[0],
            mismatch.split(":", 1)[1].strip()[:70],
            "resultado presentado sobre el objeto auténtico mientras la nota "
            "de incertidumbre lo limita a réplicas/modelos",
        )
        for mismatch in mismatches
    ]


def _check_hero_alt(meta: Mapping[str, Any]) -> List[GroundingFinding]:
    """Warn when the hero alt is the pipeline boilerplate instead of a visual
    description (Codex P2 on frontend PR #191): it hides the image from
    screen-reader users and mislabels it in the visible caption. Advisory
    only — the frontend `check-image-alt` gate is what blocks the merge."""
    if not isinstance(meta, Mapping):
        return []
    alt = meta.get("image_alt")
    if alt is None:
        return []
    if not is_boilerplate_alt(alt):
        return []
    text = str(alt).strip()
    return [
        GroundingFinding(
            "hero_alt",
            WARN,
            "image_alt",
            text[:70],
            "alt genérico del pipeline; describir la imagen real antes de mergear",
        )
    ]


def _code_span(text: str) -> str:
    """Inline code span: generated text is inert in it (no @mentions, links,
    HTML or comment openers); backticks and newlines are neutralised."""
    return "`" + re.sub(r"\s+", " ", text.replace("`", "'")).strip() + "`"


def format_pr_section(report: GroundingReport, limit: int = 8) -> str:
    """Markdown section for the content PR body ("" when there is nothing to
    review), so the human reviewer sees the advisory findings at merge time."""
    if not report.findings:
        return ""
    ranked = sorted(report.findings, key=lambda f: f.severity != ERROR)
    lines = [
        "## Verificación de grounding (advisory)",
        "",
        f"{len(report.errors)} errores y {len(report.warnings)} avisos al comparar el "
        "artículo con el texto fuente. Revisar antes de mergear; no bloquea.",
        "",
    ]
    for f in ranked[:limit]:
        lines.append(
            f"- **{f.kind}** ({f.severity}, `{f.field}`): {f.detail} — "
            f"{_code_span(f.snippet)}"
        )
    hidden = len(ranked) - limit
    if hidden > 0:
        lines.append(f"- … y {hidden} hallazgos más no listados.")
    return "\n".join(lines)


def build_source_text(article: Mapping[str, Any]) -> str:
    """Source text the editor wrote from: title + content, plus the summary only
    when the content does not already contain it."""
    title = str(article.get("title") or "")
    content = str(article.get("content") or "")
    summary = str(article.get("summary") or "")
    parts = [p for p in (title, content) if p]
    if summary and summary not in content:
        parts.append(summary)
    # Plan 230: the primary sources' own text is evidence too (same composition
    # the editor wrote from).
    from news_collector.editorial.primary_sources import with_primary_evidence

    return with_primary_evidence("\n".join(parts), article.get("primary_evidence"))


def check_grounding(
    markdown: str,
    source_text: str,
    *,
    allow_terms: Iterable[str] = (),
    min_source_chars: int = MIN_SOURCE_CHARS,
) -> GroundingReport:
    """Compare a generated Markdown article with its source text.

    Never raises on odd input. A missing/too-short source yields an empty report
    with ``skipped_reason='source_too_short'``: nothing reliable to ground
    against, so no signal rather than a false alarm.
    """
    report = GroundingReport(source_chars=len(source_text or ""))
    if len((source_text or "").strip()) < min_source_chars:
        report.skipped_reason = "source_too_short"
        return report
    source = _fold(source_text)
    source_numbers = _source_number_set(source_text)
    allow = tuple(allow_terms)

    segments = extract_claim_segments(markdown)
    report.checked_fields = len(segments)
    ungrounded_fact_labels: List[str] = []
    for field_name, text in segments:
        found: List[GroundingFinding] = []
        found += _check_numbers(field_name, text, source_numbers)
        found += _check_vague(field_name, text, source)
        found += _check_scope(field_name, text, source, allow)
        found += _check_overclaims(field_name, text, source)
        found += _check_hygiene(field_name, text)
        report.findings += found
        if field_name == "fact_check" and any(f.severity == ERROR for f in found):
            ungrounded_fact_labels.append(text)

    for label in ungrounded_fact_labels:
        report.findings.append(
            GroundingFinding(
                "fact_check",
                WARN,
                "fact_check",
                label[:70],
                "ítem de fact_check con cifras/cantidades no respaldadas",
            )
        )

    # Internal-consistency checks (no source needed, but they ride along with
    # this advisory stage so findings reach the PR body and terminal).
    meta, _body = _split_frontmatter(markdown)
    report.findings += _check_replica_scope(meta)
    report.findings += _check_hero_alt(meta)
    return report
