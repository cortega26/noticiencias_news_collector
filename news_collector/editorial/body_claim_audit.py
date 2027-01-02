"""Pure full-draft body & frontmatter claim audit (Plan 265 / Plan 212 Phase 4).

Stage 7 originally verified only the 1–6 short labels self-selected by Stage 6.
This pure policy module formats the claim-bearing sections of the whole draft
(body + headlines + summary_points + known_points + evidence_detail +
open_questions) for the independent verifier and strictly parses material
contradictions/fabrications into typed findings.

Pure policy module: stdlib only, zero network, DB, filesystem, or env I/O
(LAW-B3, LAW-B4).
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field, replace
from typing import Any, Mapping, Sequence

from news_collector.editorial.quote_fidelity import quote_spans

BODY_AUDIT_CATEGORIES = frozenset(
    {
        "species_scope",
        "causality",
        "figure",
        "attribution",
        "chronology",
        "headline_mismatch",
        "fabrication",
    }
)
BODY_AUDIT_BLOCKING_SEVERITIES = frozenset({"critical", "major"})
BODY_AUDIT_ALL_SEVERITIES = frozenset({"critical", "major", "minor"})
MAX_BODY_AUDIT_CHARS = 18_000
MAX_EVIDENCE_QUOTE_CHARS = 220
MAX_REASON_CHARS = 500
MAX_DRAFT_CHARS = 20_000


@dataclass(frozen=True)
class BodyClaimFinding:
    """One material contradiction or fabrication detected in the full draft."""

    category: str
    field: str
    claim: str
    source_says: str
    evidence_quote: str = ""
    severity: str = "major"
    span: tuple[int, int] | None = None

    @property
    def is_blocking(self) -> bool:
        return self.severity in BODY_AUDIT_BLOCKING_SEVERITIES

    def as_dict(self) -> dict[str, str]:
        return {
            **({"range": str(self.span)} if self.span else {}),
            "category": self.category,
            "field": self.field,
            "claim": self.claim,
            "source_says": self.source_says,
            "evidence_quote": self.evidence_quote,
            "severity": self.severity,
        }

    def to_disputed_reason(self) -> str:
        prefix = f"[{self.category}/{self.field}] "
        body = self.source_says.strip()
        if self.evidence_quote:
            body = f"{body} (Fuente: «{self.evidence_quote}»)"
        return (prefix + body)[:MAX_REASON_CHARS]


@dataclass(frozen=True)
class BodyClaimAuditResult:
    """Strict parse outcome of one full-draft claim audit call."""

    status: str  # "clean" | "issues_found" | "unverified"
    findings: tuple[BodyClaimFinding, ...] = field(default_factory=tuple)
    issues: tuple[str, ...] = field(default_factory=tuple)

    @property
    def blocking_findings(self) -> tuple[BodyClaimFinding, ...]:
        return tuple(f for f in self.findings if f.is_blocking)

    @property
    def advisory_findings(self) -> tuple[BodyClaimFinding, ...]:
        return tuple(f for f in self.findings if not f.is_blocking)

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "blocking_count": len(self.blocking_findings),
            "advisory_count": len(self.advisory_findings),
            "findings": [f.as_dict() for f in self.findings],
            "issues": list(self.issues),
        }


def _bullet_lines(items: Any) -> list[str]:
    if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
        return []
    return [f"- {str(item).strip()}" for item in items if str(item or "").strip()]


def build_body_audit_draft_block(
    body: str,
    headlines: Mapping[str, Any] | None = None,
    enrichment: Mapping[str, Any] | None = None,
    *,
    max_body_chars: int = MAX_DRAFT_CHARS,
) -> str:
    """Assemble all claim-bearing draft surfaces (headlines + metadata + body)."""
    hl = headlines or {}
    enr = enrichment or {}
    sections: list[str] = []

    headline_lines = [
        f"{label}: {str(hl.get(key)).strip()}"
        for key, label in (
            ("direct", "Titular principal"),
            ("question", "Titular pregunta"),
            ("benefit", "Titular relevancia"),
            ("excerpt", "Entradilla"),
        )
        if str(hl.get(key) or "").strip()
    ]
    if headline_lines:
        sections.append("### Titulares y entradilla\n" + "\n".join(headline_lines))

    for key, heading in (
        ("summary_points", "Puntos clave"),
        ("known_points", "Lo que muestra el estudio"),
        ("open_questions", "Preguntas abiertas"),
        ("why_it_matters", "Por qué importa"),
    ):
        bullets = _bullet_lines(enr.get(key))
        if bullets:
            sections.append(f"### {heading}\n" + "\n".join(bullets))

    detail = str(enr.get("evidence_detail") or "").strip()
    if detail:
        sections.append(f"### Detalle de evidencia\n{detail}")
    confidence = str(enr.get("confidence") or "").strip()
    if confidence:
        sections.append(f"### Nivel de confianza declarado\n{confidence}")
    meta_bits = [
        f"{k}={enr.get(k)}"
        for k in ("evidence_subject_type", "publication_status", "institution")
        if str(enr.get(k) or "").strip()
    ]
    if meta_bits:
        sections.append("### Metadatos de estudio\n" + ", ".join(meta_bits))

    for key in (
        "glossary",
        "sources",
        "uncertainty_note",
        "investigation",
        "final_panel",
    ):
        if enr.get(key):
            sections.append(
                f"### {key}\n" + json.dumps(enr[key], ensure_ascii=False, default=str)
            )
    clean_body = (body or "").strip()
    if len(clean_body) > max_body_chars:
        raise ValueError("El cuerpo excede la capacidad de auditoría")
    sections.append(f"### Cuerpo del artículo\n{clean_body}")
    return "\n\n".join(sections)


def _coerce_response_dict(response: Any) -> dict[str, Any] | None:
    if isinstance(response, dict):
        return response
    if isinstance(response, str):
        match = re.search(r"\{.*\}", response, re.DOTALL)
        if not match:
            return None
        try:
            loaded = json.loads(match.group(0))
        except ValueError:
            return None
        return loaded if isinstance(loaded, dict) else None
    return None


def _parse_single_finding(raw: Any, problems: list[str]) -> BodyClaimFinding | None:
    if not isinstance(raw, Mapping):
        problems.append("Hallazgo de auditoría con formato inválido")
        return None
    if any(
        not isinstance(raw.get(k, ""), str)
        for k in ("claim", "source_says", "field", "evidence_quote", "category")
    ):
        problems.append("Tipo inválido en hallazgo")
        return None
    claim = str(raw.get("claim") or "").strip()
    source_says = str(raw.get("source_says") or "").strip()
    if not claim or not source_says:
        problems.append("Hallazgo sin 'claim' o 'source_says'")
        return None
    severity = str(raw.get("severity") or "").strip().lower()
    if severity not in BODY_AUDIT_ALL_SEVERITIES:
        problems.append(f"Severidad no reconocida en auditoría: {severity!r}")
        return None
    category = str(raw.get("category") or "fabrication").strip().lower()
    if category not in BODY_AUDIT_CATEGORIES:
        category = "fabrication"
    field_name = str(raw.get("field") or "body").strip() or "body"
    quote = str(raw.get("evidence_quote") or "").strip()[:MAX_EVIDENCE_QUOTE_CHARS]
    return BodyClaimFinding(
        category=category,
        field=field_name,
        claim=claim,
        source_says=source_says[:MAX_REASON_CHARS],
        evidence_quote=quote,
        severity=severity,
    )


def parse_body_audit_response(response: Any) -> BodyClaimAuditResult:
    """Strictly parse the verifier JSON response; fail closed on malformed output."""
    payload = _coerce_response_dict(response)
    if payload is None:
        return BodyClaimAuditResult(
            status="unverified",
            issues=("Respuesta de auditoría del cuerpo no es un objeto JSON",),
        )
    overall = str(payload.get("overall_status") or "").strip().lower()
    raw_findings = payload.get("material_findings")
    if overall not in ("clean", "issues_found") or not isinstance(raw_findings, list):
        return BodyClaimAuditResult(
            status="unverified",
            issues=(
                "Respuesta de auditoría sin 'overall_status' o 'material_findings' válidos",
            ),
        )

    problems: list[str] = []
    findings: list[BodyClaimFinding] = []

    for item in raw_findings:
        parsed = _parse_single_finding(item, problems)
        if parsed is None:
            continue
        findings.append(parsed)
    findings = _strongest(findings)

    if problems:
        return BodyClaimAuditResult(
            status="unverified",
            findings=tuple(findings),
            issues=tuple(dict.fromkeys(problems)),
        )
    if overall == "issues_found" and not findings:
        return BodyClaimAuditResult(
            status="unverified",
            issues=("La auditoría indicó 'issues_found' sin hallazgos detallados",),
        )
    effective_status = "issues_found" if findings else "clean"
    return BodyClaimAuditResult(status=effective_status, findings=tuple(findings))


@dataclass(frozen=True)
class AuditBlock:
    start: int
    end: int
    revision: str


def audit_blocks(body: str) -> list[AuditBlock]:
    """Partition the exact Unicode revision, preserving sentences and quotes."""
    if not body.strip() or len(body) > MAX_DRAFT_CHARS:
        raise ValueError("Cuerpo vacío o fuera del máximo editorial")
    revision = hashlib.sha256(body.encode()).hexdigest()
    spans = iter(quote_spans(body))
    left, right = next(spans, (len(body), len(body)))
    boundaries = []
    for match in re.finditer(r"\n\n+|[.!?…][»”\"]?\s+", body):
        offset = match.end()
        while right <= offset and right < len(body):
            left, right = next(spans, (len(body), len(body)))
        if not left < offset < right:
            boundaries.append(offset)
    result = []
    start = 0
    while len(body) - start > MAX_BODY_AUDIT_CHARS:
        end = max(
            (n for n in boundaries if start < n <= start + MAX_BODY_AUDIT_CHARS),
            default=start,
        )
        if end == start:
            raise ValueError("Unidad indivisible fuera del presupuesto de auditoría")
        result.append(AuditBlock(start, end, revision))
        start = end
    result.append(AuditBlock(start, len(body), revision))
    return result


def _strongest(findings: list[BodyClaimFinding]) -> list[BodyClaimFinding]:
    ranks = {"critical": 2, "major": 1, "minor": 0}
    merged = {}
    for item in findings:
        key = (item.span, item.field.casefold(), item.claim.casefold())
        if key not in merged or ranks[item.severity] > ranks[merged[key].severity]:
            merged[key] = item
    return list(merged.values())


def merge_audits(
    body: str,
    rows: list[tuple[AuditBlock, BodyClaimAuditResult]],
    global_review: BodyClaimAuditResult | None,
) -> BodyClaimAuditResult:
    expected = audit_blocks(body)
    if [block for block, _ in rows] != expected or (
        len(expected) > 1 and global_review is None
    ):
        return BodyClaimAuditResult(
            "unverified", issues=("Cobertura incompleta o de otra revisión",)
        )
    reviews = [((block.start, block.end), review) for block, review in rows]
    if global_review is not None:
        reviews.append(((0, len(body)), global_review))
    findings = []
    for span, review in reviews:
        if review.status not in {"clean", "issues_found"} or review.issues:
            return BodyClaimAuditResult(
                "unverified", issues=review.issues or ("Bloque sin verificar",)
            )
        findings.extend(replace(f, span=span) for f in review.findings)
    return BodyClaimAuditResult(
        "issues_found" if findings else "clean", tuple(_strongest(findings))
    )
