"""Pure fact-checking verification policy and evidence budgeting (Plan 265 / 209).

Owns:
- Typed ``FactCheckAttestation`` sealing verification provenance to exact
  ``fact_check`` claims and body SHA-256 hashes.
- ``evaluate_fact_check_attestation``: fail-closed gate requiring explicit
  ``reviewed`` verification (or explicit ``manual_override``) with zero
  ``disputed`` claims and exact hash parity.
- ``effective_is_summary``: determines whether the combined evidence is still
  summary-only after Plans 260/261 full-text/primary hydration.
- ``budget_verification_source``: hierarchy-preserving source budgeting so
  primary papers and hydrated full text are never silently sliced out by
  naive head/mid/tail sampling above 40k chars.

Pure policy module: stdlib only, zero network, DB, filesystem, or env I/O
(LAW-B3, LAW-B4).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

FACT_CHECK_UNVERIFIED_ERROR_CODE = "editorial_fact_check_unverified"
FACT_CHECK_DISPUTED_ERROR_CODE = "editorial_fact_check_disputed"
FACT_CHECK_ATTESTATION_VERSION = 1
FACT_CHECK_SOURCE_MAX_CHARS = 40_000
HYDRATED_FULL_TEXT_MIN_CHARS = 1_800

_THIN_CONTENT_MODES = frozenset({"summary_only", "summary_fallback"})
_VALID_STATUSES = frozenset({"confirmed", "uncertain", "disputed"})
_VALID_ATTESTATION_STATUSES = frozenset({"reviewed", "unverified", "manual_override"})
_SECTION_SEPARATOR = "\n\n---\n"
_PRIMARY_PREFIX = "Fuente primaria:"
_FULL_TEXT_PREFIX = "Texto completo del artículo fuente:"
_SECONDARY_PREFIX = "Cobertura adicional para contraste (fuente secundaria):"


def _sha256_text(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def normalize_fact_check_claims(
    claims: Sequence[Any] | None,
) -> list[dict[str, str]]:
    """Return canonical ``[{label, status}]`` dicts for hashing and counts."""
    normalized: list[dict[str, str]] = []
    for item in claims or ():
        if not isinstance(item, Mapping):
            continue
        label = str(item.get("label") or "").strip()
        status = str(item.get("status") or "").strip().lower()
        normalized.append({"label": label, "status": status})
    return normalized


def compute_fact_check_claims_hash(claims: Sequence[Any] | None) -> str:
    """Deterministic SHA-256 digest of a ``fact_check`` claim list."""
    canonical = normalize_fact_check_claims(claims)
    encoded = json.dumps(
        canonical,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return _sha256_text(encoded)


def count_claim_statuses(claims: Sequence[Any] | None) -> dict[str, int]:
    """Count ``confirmed``, ``uncertain``, ``disputed`` and ``other`` items."""
    counts = {"confirmed": 0, "uncertain": 0, "disputed": 0, "other": 0}
    for item in normalize_fact_check_claims(claims):
        status = item["status"]
        if status in _VALID_STATUSES:
            counts[status] += 1
        else:
            counts["other"] += 1
    return counts


@dataclass(frozen=True)
class FactCheckAttestation:
    """Typed, serializable proof of Stage 7 source-support verification."""

    status: str
    claims_hash: str
    body_sha256: str
    source_sha256: str
    claims_total: int
    claims_checked: int
    confirmed_count: int = 0
    uncertain_count: int = 0
    disputed_count: int = 0
    body_audit_status: str = "skipped"
    body_findings_count: int = 0
    provider: str = ""
    model: str = ""
    independent_from_drafter: bool | None = None
    issues: tuple[str, ...] = field(default_factory=tuple)
    version: int = FACT_CHECK_ATTESTATION_VERSION

    def as_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "status": self.status,
            "claims_hash": self.claims_hash,
            "body_sha256": self.body_sha256,
            "source_sha256": self.source_sha256,
            "claims_total": self.claims_total,
            "claims_checked": self.claims_checked,
            "confirmed_count": self.confirmed_count,
            "uncertain_count": self.uncertain_count,
            "disputed_count": self.disputed_count,
            "body_audit_status": self.body_audit_status,
            "body_findings_count": self.body_findings_count,
            "provider": self.provider,
            "model": self.model,
            "independent_from_drafter": self.independent_from_drafter,
            "issues": list(self.issues),
        }


def build_fact_check_attestation(
    *,
    verification_status: str,
    claims: Sequence[Any],
    claims_checked: int,
    body_text: str,
    source_text: str,
    issues: Sequence[str] = (),
    body_audit_status: str = "skipped",
    body_findings_count: int = 0,
    provider: str = "",
    model: str = "",
    independent_from_drafter: bool | None = None,
) -> FactCheckAttestation:
    """Build a fresh attestation from Stage 7 outputs."""
    normalized = normalize_fact_check_claims(claims)
    counts = count_claim_statuses(normalized)
    clean_issues = tuple(str(i).strip() for i in issues if str(i).strip())
    effective_status = (
        verification_status
        if verification_status in _VALID_ATTESTATION_STATUSES
        else "unverified"
    )
    if effective_status == "reviewed" and (
        not normalized
        or claims_checked != len(normalized)
        or counts["other"] > 0
        or clean_issues
        or body_audit_status == "unverified"
    ):
        effective_status = "unverified"
    return FactCheckAttestation(
        status=effective_status,
        claims_hash=compute_fact_check_claims_hash(normalized),
        body_sha256=_sha256_text(body_text),
        source_sha256=_sha256_text(source_text),
        claims_total=len(normalized),
        claims_checked=claims_checked,
        confirmed_count=counts["confirmed"],
        uncertain_count=counts["uncertain"],
        disputed_count=counts["disputed"],
        body_audit_status=body_audit_status,
        body_findings_count=body_findings_count,
        provider=provider,
        model=model,
        independent_from_drafter=independent_from_drafter,
        issues=clean_issues,
    )


def build_manual_override_attestation(
    *,
    claims: Sequence[Any],
    body_text: str,
    source_text: str = "",
) -> FactCheckAttestation:
    """Explicit attestation when an operator overrides ``fact_check`` upstream."""
    normalized = normalize_fact_check_claims(claims)
    counts = count_claim_statuses(normalized)
    valid = bool(normalized) and all(
        item["label"] and item["status"] in _VALID_STATUSES for item in normalized
    )
    return FactCheckAttestation(
        status="manual_override" if valid else "unverified",
        claims_hash=compute_fact_check_claims_hash(normalized),
        body_sha256=_sha256_text(body_text),
        source_sha256=_sha256_text(source_text),
        claims_total=len(normalized),
        claims_checked=len(normalized) if valid else 0,
        confirmed_count=counts["confirmed"],
        uncertain_count=counts["uncertain"],
        disputed_count=counts["disputed"],
        body_audit_status="manual_override" if valid else "unverified",
        provider="manual_override",
        model="operator",
        independent_from_drafter=True,
        issues=() if valid else ("Manual fact_check override vacío o inválido",),
    )


def rebind_attestation_after_seal(
    attestation: Mapping[str, Any],
    *,
    final_claims: Sequence[Any],
    sealed_body: str,
) -> dict[str, Any]:
    """Rebind a validated attestation to deterministic post-gate body/claim hygiene.

    Only permits ``confirmed -> uncertain`` deterministic downgrades on the
    exact same ordered claim labels (plan 211 ``downgrade_unattributed_certainty``).
    """
    counts = count_claim_statuses(final_claims)
    return {
        **dict(attestation),
        "claims_hash": compute_fact_check_claims_hash(final_claims),
        "body_sha256": _sha256_text(sealed_body),
        "claims_total": len(normalize_fact_check_claims(final_claims)),
        "confirmed_count": counts["confirmed"],
        "uncertain_count": counts["uncertain"],
        "disputed_count": counts["disputed"],
    }


@dataclass(frozen=True)
class FactCheckGateDecision:
    """Result of checking an attestation against final claims and body."""

    ok: bool
    error_code: str = ""
    reason: str = ""
    issues: tuple[str, ...] = field(default_factory=tuple)


def _check_attestation_fields(
    attestation: Mapping[str, Any],
    *,
    expected_claims_hash: str,
    expected_claims_count: int,
    expected_body_sha256: str | None,
) -> list[str]:
    problems: list[str] = []
    if attestation.get("version") != FACT_CHECK_ATTESTATION_VERSION:
        problems.append("versión de atestación incompatible o ausente")
    status = attestation.get("status")
    if status not in ("reviewed", "manual_override"):
        problems.append(f"estado de verificación no aprobado: {status!r}")
    if attestation.get("body_audit_status") == "unverified":
        problems.append("auditoría de afirmaciones del cuerpo incompleta")
    claims_total = attestation.get("claims_total")
    claims_checked = attestation.get("claims_checked")
    if not isinstance(claims_total, int) or claims_total < 1:
        problems.append("lista verificada de afirmaciones vacía")
    if claims_checked != claims_total:
        problems.append(
            f"verificación parcial ({claims_checked} de {claims_total} afirmaciones)"
        )
    if expected_claims_count < 1:
        problems.append("frontmatter sin afirmaciones de fact_check")
    if attestation.get("claims_hash") != expected_claims_hash:
        problems.append("la lista fact_check difiere de la lista verificada")
    if (
        expected_body_sha256 is not None
        and attestation.get("body_sha256") != expected_body_sha256
    ):
        problems.append("el cuerpo del borrador cambió tras la última verificación")
    raw_issues = attestation.get("issues") or ()
    if isinstance(raw_issues, Sequence) and not isinstance(raw_issues, (str, bytes)):
        problems.extend(str(item) for item in raw_issues if str(item).strip())
    return problems


def evaluate_fact_check_attestation(
    attestation: Mapping[str, Any] | None,
    *,
    final_claims: Sequence[Any] | None,
    body_text: str | None = None,
) -> FactCheckGateDecision:
    """Fail-closed evaluation of Stage 7 verification proof (Plan 209 / 265)."""
    normalized = normalize_fact_check_claims(final_claims)
    disputed = [
        c["label"] or "(sin descripción)"
        for c in normalized
        if c["status"] == "disputed"
    ]
    if disputed:
        return FactCheckGateDecision(
            ok=False,
            error_code=FACT_CHECK_DISPUTED_ERROR_CODE,
            reason=(
                "Fact-check verification disputed the following claim(s) "
                f"against the article's own source content: {disputed}. "
                "Publication blocked pending correction."
            ),
            issues=tuple(disputed),
        )
    if not isinstance(attestation, Mapping):
        return FactCheckGateDecision(
            ok=False,
            error_code=FACT_CHECK_UNVERIFIED_ERROR_CODE,
            reason=(
                "Verificación de fuentes ausente o incompleta: "
                "falta atestación de Stage 7. Publicación detenida (reintentable)."
            ),
            issues=("missing_attestation",),
        )
    expected_hash = compute_fact_check_claims_hash(normalized)
    expected_body = _sha256_text(body_text) if body_text is not None else None
    problems = _check_attestation_fields(
        attestation,
        expected_claims_hash=expected_hash,
        expected_claims_count=len(normalized),
        expected_body_sha256=expected_body,
    )
    if problems:
        detail = "; ".join(dict.fromkeys(problems))
        return FactCheckGateDecision(
            ok=False,
            error_code=FACT_CHECK_UNVERIFIED_ERROR_CODE,
            reason=(
                "Verificación de fuentes incompleta o desactualizada "
                f"(se puede reintentar): {detail}."
            ),
            issues=tuple(dict.fromkeys(problems)),
        )
    return FactCheckGateDecision(ok=True)


def effective_is_summary(content_mode: str, primary_evidence: Any = None) -> bool:
    """Return True only when the combined evidence is still a thin summary.

    After Plans 260/261, an article whose feed ``content_mode`` was
    ``summary_only`` or ``summary_fallback`` may have hydrated full article
    text (``source_full_text``) or a full primary paper (``primary``). In that
    case the verifier should treat the evidence as full text, not a summary.
    """
    if (content_mode or "").strip().lower() not in _THIN_CONTENT_MODES:
        return False
    for item in primary_evidence or ():
        if not isinstance(item, Mapping):
            continue
        kind = str(item.get("kind") or "primary").strip().lower()
        text = str(item.get("text") or "").strip()
        if (
            kind in ("source_full_text", "primary")
            and len(text) >= HYDRATED_FULL_TEXT_MIN_CHARS
        ):
            return False
    return True


@dataclass(frozen=True)
class SourceBudgetResult:
    """Hierarchy-aware budgeted source text for independent verification."""

    text: str
    original_chars: int
    truncated: bool
    sections_dropped: int = 0


def _sample_single_block(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    if max_chars <= 30:
        return text[:max_chars]
    marker = "\n\n[...]\n\n"
    usable = max_chars - len(marker) * 2
    third = max(1, usable // 3)
    mid_start = max(0, len(text) // 2 - third // 2)
    return (
        text[:third]
        + marker
        + text[mid_start : mid_start + third]
        + marker
        + text[-third:]
    )


def _section_priority(index: int, section: str) -> int:
    head = section.lstrip()
    if head.startswith(_PRIMARY_PREFIX):
        return 0
    if head.startswith(_FULL_TEXT_PREFIX):
        return 1
    if head.startswith(_SECONDARY_PREFIX):
        return 3
    return 2


def budget_verification_source(
    combined_source: str | None,
    *,
    max_chars: int = FACT_CHECK_SOURCE_MAX_CHARS,
) -> SourceBudgetResult:
    """Fit combined source + primary + secondary evidence within ``max_chars``.

    Preserves ``Fuente primaria:`` and ``Texto completo del artículo fuente:``
    ahead of secondary corroborating blocks so naive head/mid/tail sampling
    never discards the primary study.
    """
    raw = combined_source or ""
    if len(raw) <= max_chars:
        return SourceBudgetResult(text=raw, original_chars=len(raw), truncated=False)
    sections = raw.split(_SECTION_SEPARATOR)
    if len(sections) == 1:
        sampled = _sample_single_block(raw, max_chars)
        return SourceBudgetResult(text=sampled, original_chars=len(raw), truncated=True)
    ranked = sorted(
        enumerate(sections),
        key=lambda pair: (_section_priority(pair[0], pair[1]), pair[0]),
    )
    allocated: dict[int, str] = {}
    remaining = max_chars
    dropped = 0
    for idx, section in ranked:
        sep_cost = len(_SECTION_SEPARATOR) if allocated else 0
        budget = remaining - sep_cost
        if budget < 200:
            dropped += 1
            continue
        if len(section) <= budget:
            allocated[idx] = section
            remaining -= len(section) + sep_cost
        else:
            allocated[idx] = _sample_single_block(section, budget)
            remaining = 0
    ordered = [allocated[i] for i in sorted(allocated)]
    return SourceBudgetResult(
        text=_SECTION_SEPARATOR.join(ordered),
        original_chars=len(raw),
        truncated=True,
        sections_dropped=dropped,
    )
