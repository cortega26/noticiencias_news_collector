"""Corrección automática tras la verificación de respaldo (plan 205 / plan 265).

Cuando el verificador independiente (etapa 7 o auditoría del cuerpo) marca
afirmaciones como ``disputed``, este módulo decide sin intervención humana
entre dos salidas:

1. El artículo se corrige y se publica: el redactor corrige o elimina los
   datos contradichos, se regeneran titulares y enriquecimiento, se re-ejecutan
   los controles post-reescritura (citas y specifics), y el verificador
   confirma de forma completa que no queda nada contradicho.
2. El artículo no se publica (``editorial_fact_check_unpublishable``): el
   error contradice el titular o la tesis central, o persiste tras los
   intentos de corrección.

Una falla de infraestructura o verificación incompleta que impide decidir nunca
se convierte en aprobación silenciosa ni en rechazo definitivo: conserva un
bloqueo reintentable (``editorial_fact_check_disputed`` o
``editorial_fact_check_unverified``).

Módulo de política: sin red ni E/S. Todas las llamadas a modelos llegan como
hooks del ``EditorAgent``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, NoReturn

from news_collector.components.editorial.editorial_publication_artifact import (
    GeneratedArticleValidationError,
)
from news_collector.editorial.fact_check_policy import FACT_CHECK_UNVERIFIED_ERROR_CODE

MAX_FACT_CHECK_CORRECTIONS = 2
MIN_PRUNED_FACT_CHECK_CLAIMS = 2

UNPUBLISHABLE_ERROR_CODE = "editorial_fact_check_unpublishable"
UNDECIDED_ERROR_CODE = "editorial_fact_check_disputed"
UNVERIFIED_ERROR_CODE = FACT_CHECK_UNVERIFIED_ERROR_CODE


@dataclass(frozen=True)
class DisputedClaim:
    """Afirmación que la fuente contradice, con el motivo del verificador."""

    label: str
    reason: str = ""

    def describe(self) -> str:
        return f"'{self.label}' ({self.reason})" if self.reason else f"'{self.label}'"


@dataclass(frozen=True)
class SeverityJudgement:
    """¿El error contradice lo que promete el titular?

    ``headline_affected`` es ``None`` cuando no se pudo determinar.
    """

    headline_affected: bool | None
    reason: str = ""


@dataclass(frozen=True)
class DerivedArticle:
    """Cuerpo más los campos que se derivan de él (etapas 5 y 6)."""

    content: str
    headlines: dict[str, Any]
    enrichment_fields: dict[str, Any]


@dataclass(frozen=True)
class FactCheckCorrectionHooks:
    """Colaboradores del ``EditorAgent`` que el bucle utiliza."""

    # Etapa 7 sobre una lista de afirmaciones; devuelve las afirmaciones con
    # el estado del verificador.
    verify: Callable[[list[dict]], list[dict]]
    # Motivos del último ``verify``, por ``label``.
    reasons: Callable[[], dict[str, str]]
    judge_severity: Callable[[list[DisputedClaim], dict[str, Any]], SeverityJudgement]
    # Devuelve el cuerpo corregido. Si no puede, lanza una excepción.
    correct: Callable[[str, list[DisputedClaim]], str]
    # Etapas 5 y 6 sobre el cuerpo corregido.
    rederive: Callable[[str], DerivedArticle]
    # ¿El cuerpo sigue sosteniendo la afirmación? ``None`` = no concluyente.
    still_asserted: Callable[[str, DisputedClaim], bool | None]
    # Plan 265 / 209: valida que el último ``verify`` terminó ``reviewed`` y completo.
    verification_complete: Callable[[], tuple[bool, list[str]]] | None = None
    # Plan 265 (P0-3): re-ejecuta Stage 6b (evidence_repair) y 6c (quote_fidelity).
    post_correction_verify: Callable[[DerivedArticle], DerivedArticle] | None = None
    # Plan 265 (P0-2): auditoría del cuerpo + frontmatter completo tras corregir.
    audit_body: Callable[[DerivedArticle], list[DisputedClaim]] | None = None
    # Plan 265 (P1-4): control residual por lotes sobre cuerpo + titulares + metadatos.
    residual_batch: (
        Callable[[DerivedArticle, list[DisputedClaim]], dict[str, bool | None]] | None
    ) = None
    # Plan 266: comprueba en el verificador independiente si el borrador actual
    # realmente sostiene cada afirmación ``disputed`` del panel ``fact_check``.
    # ``False`` explícito indica artefacto de extracción del panel; ``True`` o
    # ``None`` se tratan fail-closed como afirmaciones del borrador.
    draft_grounding_check: (
        Callable[[DerivedArticle, list[DisputedClaim]], dict[str, bool | None]] | None
    ) = None
    # Plan 266: regenera solo Stage 6 (sin caché) cuando únicamente el panel
    # ``fact_check`` contiene afirmaciones que el borrador no sostiene.
    regenerate_enrichment: (
        Callable[[DerivedArticle, list[DisputedClaim]], DerivedArticle] | None
    ) = None


@dataclass(frozen=True)
class FactCheckCorrectionOutcome:
    article: DerivedArticle
    verified_fact_check: list[dict]
    record: dict[str, Any] = field(default_factory=dict)

    @property
    def corrected(self) -> bool:
        return bool(self.record.get("attempts"))


def disputed_claims(
    verified_fact_check: list[Any], reasons: dict[str, str]
) -> list[DisputedClaim]:
    """Afirmaciones con estado ``disputed``, en orden y sin duplicados."""
    seen: set[str] = set()
    result: list[DisputedClaim] = []
    for item in verified_fact_check:
        if not isinstance(item, dict) or item.get("status") != "disputed":
            continue
        label = str(item.get("label", "")).strip() or "(sin descripción)"
        if label in seen:
            continue
        seen.add(label)
        result.append(DisputedClaim(label, reasons.get(label, "")))
    return result


def _merge_disputed(
    base: list[DisputedClaim], extra: Sequence[DisputedClaim]
) -> list[DisputedClaim]:
    seen = {claim.label for claim in base}
    merged = list(base)
    for claim in extra:
        if claim.label not in seen:
            seen.add(claim.label)
            merged.append(claim)
    return merged


def _labels(claims: list[DisputedClaim]) -> list[str]:
    return [claim.label for claim in claims]


def _raise_with_record(
    message: str, error_code: str, record: dict[str, Any]
) -> NoReturn:
    error = GeneratedArticleValidationError(message, error_code=error_code)
    # The caller persists the trace even when the decision is negative (A8).
    error.correction_record = record  # type: ignore[attr-defined]
    raise error


def _unpublishable(message: str, record: dict[str, Any]) -> NoReturn:
    record["decision"] = "unpublishable"
    _raise_with_record(f"No se publica: {message}", UNPUBLISHABLE_ERROR_CODE, record)


def _undecided(message: str, record: dict[str, Any]) -> NoReturn:
    record["decision"] = "undecided"
    _raise_with_record(
        f"Verificación sin decisión (se reintentará): {message}",
        UNDECIDED_ERROR_CODE,
        record,
    )


def _unverified(message: str, record: dict[str, Any]) -> NoReturn:
    record["decision"] = "unverified"
    _raise_with_record(
        f"Verificación incompleta tras corrección (se reintentará): {message}",
        UNVERIFIED_ERROR_CODE,
        record,
    )


def _decide_before_correcting(
    pending: list[DisputedClaim],
    severity: SeverityJudgement,
    attempt: int,
    max_corrections: int,
    record: dict[str, Any],
) -> None:
    """Rechazo definitivo, bloqueo reintentable o permiso para corregir."""
    record.setdefault("severity", []).append(
        {
            "claims": _labels(pending),
            "headline_affected": severity.headline_affected,
            "reason": severity.reason,
        }
    )
    described = "; ".join(claim.describe() for claim in pending)
    if severity.headline_affected is True:
        _unpublishable(
            "la fuente contradice lo que afirma el titular. "
            f"Afirmaciones contradichas: {described}. "
            f"Motivo: {severity.reason or 'sin detalle'}",
            record,
        )
    if severity.headline_affected is None:
        _undecided(
            "no se pudo evaluar si las afirmaciones contradichas "
            f"{_labels(pending)} afectan al titular. Detalle: "
            f"{severity.reason or 'sin respuesta válida del verificador'}",
            record,
        )
    if attempt >= max_corrections:
        _unpublishable(
            f"tras {max_corrections} intento(s) de corrección la fuente "
            f"sigue contradiciendo el artículo: {described}",
            record,
        )


def _correct_or_undecided(
    hooks: FactCheckCorrectionHooks,
    content: str,
    pending: list[DisputedClaim],
    record: dict[str, Any],
) -> str:
    try:
        return hooks.correct(content, pending)
    except GeneratedArticleValidationError as exc:
        _undecided(f"la corrección automática falló: {exc}", record)
    except Exception as exc:  # cualquier fallo del redactor es infraestructura
        _undecided(
            f"la corrección automática falló ({type(exc).__name__}: {exc})",
            record,
        )


def _rederive_and_verify(
    hooks: FactCheckCorrectionHooks,
    corrected_body: str,
    record: dict[str, Any],
) -> tuple[DerivedArticle, list[dict]]:
    try:
        current = hooks.rederive(corrected_body)
        if hooks.post_correction_verify is not None:
            current = hooks.post_correction_verify(current)
        current_verified = hooks.verify(
            list(current.enrichment_fields.get("fact_check") or [])
        )
    except GeneratedArticleValidationError as exc:
        record["decision"] = "undecided"
        exc.correction_record = record  # type: ignore[attr-defined]
        raise
    except Exception as exc:  # etapas 5-6 sobre el cuerpo corregido
        _undecided(
            "falló la regeneración de titulares o enriquecimiento tras la "
            f"corrección ({type(exc).__name__}: {exc})",
            record,
        )
    if hooks.verification_complete is not None:
        ok, issues = hooks.verification_complete()
        if not ok:
            detail = "; ".join(issues) or "el verificador no completó la revisión"
            _unverified(detail, record)
    return current, current_verified


def _audit_corrected_body(
    hooks: FactCheckCorrectionHooks,
    article: DerivedArticle,
    record: dict[str, Any],
) -> list[DisputedClaim]:
    if hooks.audit_body is None:
        return []
    try:
        return hooks.audit_body(article)
    except GeneratedArticleValidationError as exc:
        record["decision"] = "unverified"
        exc.correction_record = record  # type: ignore[attr-defined]
        raise
    except Exception as exc:
        _unverified(
            f"falló la auditoría del cuerpo ({type(exc).__name__}: {exc})", record
        )


def _split_panel_grounding(
    hooks: FactCheckCorrectionHooks,
    article: DerivedArticle,
    panel_disputed: list[DisputedClaim],
    body_disputed: Sequence[DisputedClaim],
    history: dict[str, DisputedClaim],
) -> tuple[list[DisputedClaim], list[DisputedClaim]]:
    """Separa errores presentes en el borrador de artefactos del panel ``fact_check``.

    Fail-closed: toda afirmación reportada por ``audit_body`` o vista en
    ``history``, o cuyo resultado en ``draft_grounding_check`` sea ``True``,
    ``None`` o lance excepción, se trata como afirmación real del borrador.
    Solo un ``False`` explícito del verificador independiente clasifica una
    etiqueta del panel como no sostenida por el borrador.
    """
    body_labels = {claim.label for claim in body_disputed}
    panel_only = [
        claim
        for claim in panel_disputed
        if claim.label not in body_labels and claim.label not in history
    ]
    if hooks.draft_grounding_check is None or not panel_only:
        return _merge_disputed(panel_disputed, body_disputed), []
    try:
        grounded = hooks.draft_grounding_check(article, panel_only)
    except Exception:  # noqa: BLE001 - fail closed when grounding check fails
        return _merge_disputed(panel_disputed, body_disputed), []
    phantom: list[DisputedClaim] = []
    real_panel: list[DisputedClaim] = []
    for claim in panel_disputed:
        if claim.label in body_labels or claim.label in history:
            real_panel.append(claim)
        elif isinstance(grounded, dict) and grounded.get(claim.label) is False:
            phantom.append(claim)
        else:
            real_panel.append(claim)
    return _merge_disputed(real_panel, body_disputed), phantom


def _regenerate_enrichment_and_verify(
    hooks: FactCheckCorrectionHooks,
    article: DerivedArticle,
    avoided: list[DisputedClaim],
    record: dict[str, Any],
) -> tuple[DerivedArticle, list[dict]]:
    try:
        if hooks.regenerate_enrichment is not None:
            current = hooks.regenerate_enrichment(article, avoided)
        else:
            current = hooks.rederive(article.content)
        current_verified = hooks.verify(
            list(current.enrichment_fields.get("fact_check") or [])
        )
    except GeneratedArticleValidationError as exc:
        record["decision"] = "undecided"
        exc.correction_record = record  # type: ignore[attr-defined]
        raise
    except Exception as exc:
        _undecided(
            "falló la regeneración del panel de fact_check "
            f"({type(exc).__name__}: {exc})",
            record,
        )
    if hooks.verification_complete is not None:
        ok, issues = hooks.verification_complete()
        if not ok:
            detail = "; ".join(issues) or "el verificador no completó la revisión"
            _unverified(detail, record)
    return current, current_verified


def _residual_check(
    hooks: FactCheckCorrectionHooks,
    article: DerivedArticle,
    pending: list[DisputedClaim],
    history: dict[str, DisputedClaim],
) -> list[str]:
    """Añade a ``pending`` lo que el borrador corregido aún sostiene.

    Devuelve las afirmaciones cuyo control no fue concluyente.
    """
    pending_labels = set(_labels(pending))
    to_check = [
        claim for claim in history.values() if claim.label not in pending_labels
    ]
    if not to_check:
        return []
    inconclusive: list[str] = []
    if hooks.residual_batch is not None:
        results = hooks.residual_batch(article, to_check)
        for claim in to_check:
            asserted = results.get(claim.label)
            if asserted is True:
                pending.append(claim)
                pending_labels.add(claim.label)
            elif asserted is None:
                inconclusive.append(claim.label)
        return inconclusive

    for claim in to_check:
        asserted = hooks.still_asserted(article.content, claim)
        if asserted is True:
            pending.append(claim)
            pending_labels.add(claim.label)
        elif asserted is None:
            inconclusive.append(claim.label)
    return inconclusive


def _merge_residual_into_body(
    panel_pending: list[DisputedClaim],
    body_pending: list[DisputedClaim],
    residual_pending: list[DisputedClaim],
) -> None:
    """Promueve a ``body_pending`` toda afirmación reintroducida por el control residual."""
    seen_known = {claim.label for claim in panel_pending} | {
        claim.label for claim in body_pending
    }
    for claim in residual_pending:
        if claim.label not in seen_known:
            body_pending.append(claim)
            seen_known.add(claim.label)


def _apply_correction_step(
    hooks: FactCheckCorrectionHooks,
    current: DerivedArticle,
    *,
    real_pending: list[DisputedClaim],
    phantom_pending: list[DisputedClaim],
    history: dict[str, DisputedClaim],
    phantom_history: dict[str, DisputedClaim],
    attempt: int,
    max_corrections: int,
    record: dict[str, Any],
) -> tuple[DerivedArticle, list[dict], str, list[str]]:
    """Ejecuta una ronda de corrección del cuerpo o regeneración del panel Stage 6."""
    if real_pending:
        for claim in real_pending:
            history.setdefault(claim.label, claim)
        severity = hooks.judge_severity(real_pending, current.headlines)
        _decide_before_correcting(
            real_pending, severity, attempt, max_corrections, record
        )
        corrected_body = _correct_or_undecided(
            hooks, current.content, real_pending, record
        )
        next_article, next_verified = _rederive_and_verify(
            hooks, corrected_body, record
        )
        return next_article, next_verified, "body_correction", list(history)

    if attempt >= max_corrections:
        described = "; ".join(claim.describe() for claim in phantom_pending)
        _undecided(
            f"tras {max_corrections} intento(s) de regenerar el panel "
            "de fact_check persisten afirmaciones que el borrador no "
            f"sostiene: {described}",
            record,
        )
    next_article, next_verified = _regenerate_enrichment_and_verify(
        hooks, current, list(phantom_history.values()), record
    )
    return (
        next_article,
        next_verified,
        "enrichment_regeneration",
        _labels(phantom_pending),
    )


_PRUNE_ALLOWED_STATUSES = frozenset({"confirmed", "uncertain"})


def _prune_verified_phantom_claims(
    article: DerivedArticle,
    verified_fact_check: Sequence[dict[str, Any]],
    phantom_pending: Sequence[DisputedClaim],
    *,
    min_remaining: int = MIN_PRUNED_FACT_CHECK_CLAIMS,
) -> tuple[DerivedArticle, list[dict[str, Any]]] | None:
    """Drop verifier-confirmed ungrounded panel labels when enough verified claims remain.

    Fail-closed: returns ``None`` if any non-phantom item is malformed, still
    ``disputed``, or carries an unrecognized status, or if fewer than
    ``max(1, min_remaining)`` verified non-disputed claims would survive.
    """
    effective_min = max(1, min_remaining)
    phantom_labels = {claim.label for claim in phantom_pending}
    surviving: list[dict[str, Any]] = []
    for item in verified_fact_check:
        if not isinstance(item, dict):
            return None
        label = str(item.get("label") or "").strip()
        status = str(item.get("status") or "").strip().lower()
        if not label:
            return None
        if label in phantom_labels:
            continue
        if status not in _PRUNE_ALLOWED_STATUSES:
            return None
        surviving.append(dict(item))
    if len(surviving) < effective_min:
        return None
    pruned_enrichment = {**article.enrichment_fields, "fact_check": surviving}
    pruned_article = DerivedArticle(
        content=article.content,
        headlines=article.headlines,
        enrichment_fields=pruned_enrichment,
    )
    return pruned_article, surviving


def _try_prune_phantom_panel(
    hooks: FactCheckCorrectionHooks,
    current: DerivedArticle,
    current_verified: Sequence[dict[str, Any]],
    *,
    real_pending: Sequence[DisputedClaim],
    body_pending: Sequence[DisputedClaim],
    history: Mapping[str, DisputedClaim],
    phantom_pending: Sequence[DisputedClaim],
    body_audit_clean: bool,
    min_pruned_claims: int,
) -> tuple[DerivedArticle, list[dict[str, Any]]] | None:
    """Fail-closed eligibility check for deterministic phantom-claim pruning."""
    if (
        real_pending
        or body_pending
        or history
        or not phantom_pending
        or not body_audit_clean
    ):
        return None
    if hooks.verification_complete is not None:
        ok, _ = hooks.verification_complete()
        if not ok:
            return None
    return _prune_verified_phantom_claims(
        current,
        current_verified,
        phantom_pending,
        min_remaining=min_pruned_claims,
    )


def run_fact_check_correction(
    article: DerivedArticle,
    verified_fact_check: list[dict],
    hooks: FactCheckCorrectionHooks,
    *,
    max_corrections: int = MAX_FACT_CHECK_CORRECTIONS,
    initial_extra_disputed: Sequence[DisputedClaim] = (),
    min_pruned_claims: int = MIN_PRUNED_FACT_CHECK_CLAIMS,
    body_audit_clean: bool = True,
) -> FactCheckCorrectionOutcome:
    """Corrige el artículo o decide que no se publica.

    Sin afirmaciones ``disputed`` devuelve la entrada sin llamar a ningún
    hook. Lanza ``GeneratedArticleValidationError`` con
    ``UNPUBLISHABLE_ERROR_CODE`` (decisión definitiva),
    ``UNDECIDED_ERROR_CODE`` (infraestructura; reintentable) o
    ``UNVERIFIED_ERROR_CODE`` (re-verificación incompleta; reintentable).
    """
    panel_pending = disputed_claims(verified_fact_check, hooks.reasons())
    body_pending = list(initial_extra_disputed)
    initial_pending = _merge_disputed(panel_pending, body_pending)
    record: dict[str, Any] = {"decision": "clean", "attempts": []}
    if not initial_pending:
        return FactCheckCorrectionOutcome(article, verified_fact_check, record)

    # Todas las afirmaciones contradichas realmente sostenidas por el borrador:
    # el control residual exige que ninguna siga presente en el artículo final.
    history: dict[str, DisputedClaim] = {}
    phantom_history: dict[str, DisputedClaim] = {}
    current = article
    current_verified: list[dict] = list(verified_fact_check)
    current_body_audit_clean = body_audit_clean
    record["initial_disputed"] = [
        {"label": claim.label, "reason": claim.reason} for claim in initial_pending
    ]

    for attempt in range(max_corrections + 1):
        real_pending, phantom_pending = _split_panel_grounding(
            hooks, current, panel_pending, body_pending, history
        )
        for claim in phantom_pending:
            phantom_history.setdefault(claim.label, claim)
        if phantom_pending:
            record.setdefault("ungrounded_panel_claims", []).append(
                {"attempt": attempt, "claims": _labels(phantom_pending)}
            )

        pruned = _try_prune_phantom_panel(
            hooks,
            current,
            current_verified,
            real_pending=real_pending,
            body_pending=body_pending,
            history=history,
            phantom_pending=phantom_pending,
            body_audit_clean=current_body_audit_clean,
            min_pruned_claims=min_pruned_claims,
        )
        if pruned is not None:
            pruned_article, pruned_verified = pruned
            pruned_labels = _labels(phantom_pending)
            record["pruned_panel_claims"] = pruned_labels
            record["attempts"].append(
                {
                    "attempt": attempt + 1,
                    "mode": "panel_prune",
                    "addressed": pruned_labels,
                    "remaining_disputed": [],
                    "residual_inconclusive": [],
                }
            )
            record["decision"] = "corrected"
            return FactCheckCorrectionOutcome(pruned_article, pruned_verified, record)

        current, current_verified, mode, addressed = _apply_correction_step(
            hooks,
            current,
            real_pending=real_pending,
            phantom_pending=phantom_pending,
            history=history,
            phantom_history=phantom_history,
            attempt=attempt,
            max_corrections=max_corrections,
            record=record,
        )

        panel_pending = disputed_claims(current_verified, hooks.reasons())
        body_pending = _audit_corrected_body(hooks, current, record)
        current_body_audit_clean = True
        for claim in body_pending:
            history.setdefault(claim.label, claim)
        residual_pending = _merge_disputed(panel_pending, body_pending)
        inconclusive = _residual_check(hooks, current, residual_pending, history)
        _merge_residual_into_body(panel_pending, body_pending, residual_pending)

        remaining = _merge_disputed(panel_pending, body_pending)
        record["attempts"].append(
            {
                "attempt": attempt + 1,
                "mode": mode,
                "addressed": addressed,
                "remaining_disputed": _labels(remaining),
                "residual_inconclusive": inconclusive,
            }
        )
        if remaining:
            continue
        if inconclusive:
            _undecided(
                "no se pudo confirmar que el texto corregido ya no "
                f"sostiene: {inconclusive}",
                record,
            )
        record["decision"] = "corrected"
        return FactCheckCorrectionOutcome(current, current_verified, record)

    raise AssertionError("unreachable: the loop always returns or raises")
