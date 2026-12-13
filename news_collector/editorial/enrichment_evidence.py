"""Pure normalization for optional Wave 2/3 editorial evidence fields.

Mirrors the sealed frontend/backend contract (`frontend_schema.py` /
`src/schemas/post.ts`) without importing Pydantic, network clients, or I/O.
Invalid, blank, or unstated values are dropped (returning ``None`` or empty
lists) rather than guessed or upgraded — missing evidence stays absent.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Mapping

OPTIONAL_EVIDENCE_ENRICHMENT_KEYS: tuple[str, ...] = (
    "evidence_subject_type",
    "evidence_detail",
    "publication_status",
    "institution",
    "known_points",
    "open_questions",
)

EVIDENCE_DETAIL_MAX_LENGTH = 280
INSTITUTION_MAX_LENGTH = 160
EVIDENCE_POINTS_MAX_ITEMS = 3

_WHITESPACE_RE = re.compile(r"\s+")

_EVIDENCE_SUBJECT_ALIASES: dict[str, str] = {
    "humans": "humans",
    "human": "humans",
    "humanos": "humans",
    "personas": "humans",
    "pacientes": "humans",
    "clinical": "humans",
    "animals": "animals",
    "animal": "animals",
    "animales": "animals",
    "ratones": "animals",
    "roedores": "animals",
    "in_vitro": "in_vitro",
    "in vitro": "in_vitro",
    "in-vitro": "in_vitro",
    "cultivo celular": "in_vitro",
    "celulas": "in_vitro",
    "computational": "computational",
    "computacional": "computational",
    "simulacion": "computational",
    "simulacion computacional": "computational",
    "in_silico": "computational",
    "in silico": "computational",
    "observational": "observational",
    "observacional": "observational",
    "estudio observacional": "observational",
    "experimental": "experimental",
    "experimento de laboratorio": "experimental",
    "laboratorio": "experimental",
    "mixed": "mixed",
    "mixto": "mixed",
    "mixta": "mixed",
    "fases mixtas": "mixed",
    "unknown": "unknown",
    "desconocido": "unknown",
    "no clasificado": "unknown",
}

_PUBLICATION_STATUS_ALIASES: dict[str, str] = {
    "peer_reviewed": "peer_reviewed",
    "peer-reviewed": "peer_reviewed",
    "peer reviewed": "peer_reviewed",
    "revisado por pares": "peer_reviewed",
    "revisada por pares": "peer_reviewed",
    "revision por pares": "peer_reviewed",
    "preprint": "preprint",
    "pre-print": "preprint",
    "preimpresion": "preprint",
    "conference": "conference",
    "congreso": "conference",
    "conferencia": "conference",
    "ponencia de congreso": "conference",
    "other": "other",
    "otro": "other",
    "otra": "other",
}


def _fold_key(raw: str) -> str:
    """Lowercase, collapse whitespace, and strip diacritics for alias lookup."""
    collapsed = _WHITESPACE_RE.sub(" ", raw.strip()).lower()
    decomposed = unicodedata.normalize("NFKD", collapsed)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def normalize_evidence_subject_type(raw: Any) -> str | None:
    """Return canonical ``evidence_subject_type`` enum value or ``None``."""
    if not isinstance(raw, str):
        return None
    key = _fold_key(raw)
    if not key:
        return None
    return _EVIDENCE_SUBJECT_ALIASES.get(key)


def normalize_publication_status(raw: Any) -> str | None:
    """Return canonical ``publication_status`` enum value or ``None``."""
    if not isinstance(raw, str):
        return None
    key = _fold_key(raw)
    if not key:
        return None
    return _PUBLICATION_STATUS_ALIASES.get(key)


def normalize_bounded_text(raw: Any, *, max_length: int) -> str | None:
    """Trim, collapse whitespace, and cap text on a word boundary."""
    if not isinstance(raw, str):
        return None
    text = _WHITESPACE_RE.sub(" ", raw.strip())
    if not text:
        return None
    if len(text) <= max_length:
        return text
    if max_length <= 1:
        return text[:max_length]
    clipped = text[: max_length - 1].rsplit(" ", 1)[0].rstrip(" ,;:-")
    if not clipped:
        clipped = text[: max_length - 1]
    return f"{clipped}…"


def normalize_evidence_points(
    raw: Any, *, max_items: int = EVIDENCE_POINTS_MAX_ITEMS
) -> list[str]:
    """Return up to ``max_items`` unique, non-empty strings."""
    if not isinstance(raw, list):
        return []
    result: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            continue
        cleaned = _WHITESPACE_RE.sub(" ", item.strip())
        if not cleaned:
            continue
        dedup_key = cleaned.casefold()
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        result.append(cleaned)
        if len(result) >= max_items:
            break
    return result


def sanitize_evidence_enrichment(data: Mapping[str, Any]) -> dict[str, Any]:
    """Extract and normalize valid Wave 2/3 evidence fields from raw Stage 6 JSON.

    Fields that are absent, blank, or invalid are omitted from the returned dict
    so Stage 6 never fails on an optional field and never fabricates defaults.
    """
    cleaned: dict[str, Any] = {}

    subject = normalize_evidence_subject_type(data.get("evidence_subject_type"))
    if subject is not None:
        cleaned["evidence_subject_type"] = subject

    detail = normalize_bounded_text(
        data.get("evidence_detail"), max_length=EVIDENCE_DETAIL_MAX_LENGTH
    )
    if detail is not None:
        cleaned["evidence_detail"] = detail

    pub_status = normalize_publication_status(data.get("publication_status"))
    if pub_status is not None:
        cleaned["publication_status"] = pub_status

    institution = normalize_bounded_text(
        data.get("institution"), max_length=INSTITUTION_MAX_LENGTH
    )
    if institution is not None:
        cleaned["institution"] = institution

    known_points = normalize_evidence_points(data.get("known_points"))
    if known_points:
        cleaned["known_points"] = known_points

    open_questions = normalize_evidence_points(data.get("open_questions"))
    if open_questions:
        cleaned["open_questions"] = open_questions

    return cleaned
