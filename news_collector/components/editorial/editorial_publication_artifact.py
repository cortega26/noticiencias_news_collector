"""
Module role: Typed final publication artifact stage for `EditorAgent`
(plan 060 Phase 7c-4).

Owns:
- GeneratedArticleValidationError: typed publication-gate failures + codes
- _capability_overclaim_block: plan-111 health-scope escalation
- PublicationArtifactInput / PublicationArtifactHooks / PublicationArtifact
- run_publication_artifact_stage: frontmatter build, publication gates and
  Markdown serialization

Does NOT own:
- Headline/enrichment/fact-check generation (EditorAgent LLM stages)
- Frontmatter YAML normalization, source-identity comment and emoji stripping
  (EditorAgent hooks)
- Provider/model provenance (deferred until a consumer exists)
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import yaml
from pydantic import ValidationError

from news_collector.contracts.editorial_draft import EditorialDraft
from news_collector.contracts.frontend_schema import AstroPost
from news_collector.editorial.enrichment_evidence import (
    OPTIONAL_EVIDENCE_ENRICHMENT_KEYS,
)
from news_collector.editorial.fact_check_policy import (
    build_manual_override_attestation,
    evaluate_fact_check_attestation,
    rebind_attestation_after_seal,
)
from news_collector.editorial.grounding import normalize_text_hygiene
from news_collector.editorial.health_scope import is_health_scope
from news_collector.editorial.hero_alt import resolve_hero_alt_text
from news_collector.editorial.primary_sources import assign_source_roles
from news_collector.editorial.scientific_notation import format_scientific_notation
from news_collector.editorial.source_integrity import (
    downgrade_unattributed_certainty,
    find_name_inconsistencies,
    find_second_person_address,
    ground_sources,
    strip_inline_latex,
    strip_leading_headline_line,
    strip_stray_hashtags,
)
from news_collector.editorial.uncertainty import (
    find_unvalidated_capability_claims,
    resolve_uncertainty_counterweight,
)
from news_collector.utils.logger import get_logger

# Same logger name as the pre-extraction call site so observability output is
# byte-identical after the move (plan 060 Phase 7c-4).
logger = get_logger().create_module_logger("components.editorial.ai_editor")

# Plan 169: the frontend renders `image_alt` as the visible `<figcaption>`
# (PostLayout.astro), so the alt prefix IS the AI disclosure — no body note and
# no new cross-repo contract field. Keep the wording stable: it is the label
# readers see under the hero image.
AI_IMAGE_ALT_PREFIX = "Ilustración generada con IA: "


class GeneratedArticleValidationError(ValueError):
    """Raised when the generated article body is not publishable."""

    def __init__(
        self, message: str, *, error_code: str = "editorial_placeholder_blocked"
    ):
        super().__init__(message)
        self.error_code = error_code


def _capability_overclaim_block(
    overclaims: list[str],
    *,
    categories: Any = None,
    raw_category: Any = None,
    metadata_category: Any = None,
    claim_text: Any = None,
) -> str | None:
    """Health-scope escalation for plan-083 overclaims (plan 111).

    Returns the block message when publication must stop, else None.
    Outside health scope the caller keeps the advisory warning; inside
    health scope an unvalidated present-tense clinical-capability claim
    is a patient-safety-grade defect. Pure: no I/O, fully unit-testable —
    the inline call site only raises on a non-None return.
    """
    if not overclaims:
        return None
    if not is_health_scope(
        categories=categories,
        category=raw_category,
        metadata_category=metadata_category,
        text=claim_text,
    ):
        return None
    return (
        "Unvalidated clinical-capability claim(s) in health scope — "
        "reframe as prospective before publication: " + " | ".join(overclaims)
    )


@dataclass(frozen=True)
class PublicationArtifactInput:
    """Typed inputs of the final publication artifact stage."""

    final_content: str
    headlines: dict[str, Any]
    enrichment_fields: dict[str, Any]
    verified_fact_check: list[Any]
    raw_text: str | dict
    override_date: str | None
    article_id: str
    title: str
    final_category: str
    raw_category: str
    metadata_category: str | None
    image_url: str | None
    image_alt: str | None
    image_origin: str | None
    source_id: str | None
    source_name: str | None
    source_url: str | None
    required_enrichment_fields: tuple[str, ...]
    # Ingested source text the generated sources and claims are checked against
    # (plan 211). Empty means "no evidence supplied": source grounding is skipped.
    evidence_text: str = ""
    # Plan 265 / 209: Stage 7 verification attestation bound to final_content and
    # verified_fact_check. Missing or unverified attestations fail closed.
    fact_check_attestation: dict[str, Any] | None = None
    # Plan 267: ingested publication date of the base source (ISO YYYY-MM-DD),
    # preserved on sources[].date when frontmatter.date is Noticiencias' date.
    source_published_date: str | None = None


@dataclass(frozen=True)
class PublicationArtifactHooks:
    """EditorAgent collaborators the stage drives."""

    normalize_frontmatter: Callable[[dict[str, Any]], dict[str, Any]]
    upsert_source_identity: Callable[[str, str | None, str | None], str]
    strip_emojis: Callable[[str], str]
    review_final: Callable[[EditorialDraft], EditorialDraft] | None = None


@dataclass(frozen=True)
class PublicationArtifact:
    """Serialized article plus the normalized frontmatter it was built from."""

    markdown: str
    frontmatter: dict[str, Any]


def _sanitize_headline(value: Any, *, list_fallback: str) -> str:
    # Sanitize title/excerpt: ensure it's a string and not a list representation
    if isinstance(value, list):
        value = value[0] if value else list_fallback
    return str(value).replace('"', '\\"')


def _raw_tags(headlines: dict[str, Any], raw_category: str) -> list[Any]:
    raw_tags = headlines.get("tags") or []
    # Fallback if raw_tags is None or empty, use category if not 'other'
    if not raw_tags and raw_category.lower() != "other":
        raw_tags = [raw_category]
    return raw_tags


def _log_tag_validation(normalizer: Any, final_tags: list[Any]) -> None:
    # VALIDATE
    val_result = normalizer.validate_tags(final_tags)
    if val_result.needs_review:
        logger.warning(f"Tags require review: {val_result.errors}")
        # We could add a frontmatter flag 'needs_tag_review: true' here if desired
        # for now, we just log it.


def _log_tag_audit(norm_result: Any) -> None:
    # Audit log
    if any((norm_result.replaced, norm_result.removed, norm_result.merged)):
        logger.info(
            f"Tag Audit: {norm_result.model_dump_json(exclude={'tags', 'warnings'})}"
        )


def _normalize_tags(headlines: dict[str, Any], raw_category: str) -> list[Any]:
    # Sanitize and Validate Tags (Repo-Truth Implementation)
    try:
        from news_collector.taxonomy.normalizer import TagNormalizer

        normalizer = TagNormalizer()

        # SANITIZE
        norm_result = normalizer.sanitize_tags(_raw_tags(headlines, raw_category))
        final_tags = norm_result.tags

        _log_tag_validation(normalizer, final_tags)
        _log_tag_audit(norm_result)

    except Exception as e:
        logger.error(f"Tag Normalization Failed: {e}")
        final_tags = headlines.get("tags") or []  # Fallback to raw
    return final_tags


def _parse_publication_date(override_date: str | None) -> Any:
    # Date parsing for PyYAML type coercion. LAW-B5: the canonical
    # publication date must never fall back to the runtime clock —
    # the caller (RefineryEngine) always passes the deterministically
    # derived canonical_date; a missing date is a wiring bug.
    if not override_date:
        raise ValueError(
            "process_article requires override_date (canonical "
            "publication date); refusing to use the runtime clock "
            "in frontmatter (LAW-B5)."
        )
    date_str = override_date
    parsed_date_val: Any = date_str
    if isinstance(date_str, str):
        from datetime import datetime

        try:
            if len(date_str) == 10:
                parsed_date_val = datetime.strptime(date_str, "%Y-%m-%d").date()
            else:
                parsed_date_val = datetime.fromisoformat(date_str)
        except ValueError:
            pass
    return parsed_date_val


def _headline_variants(headlines: dict[str, Any]) -> dict[str, str] | None:
    # Prepare optional fields
    if headlines and headlines.get("question") and headlines.get("benefit"):
        return {
            "question": headlines.get("question", ""),
            "benefit": headlines.get("benefit", ""),
        }
    return None


def _base_frontmatter(
    data: PublicationArtifactInput,
    *,
    final_title: str,
    final_excerpt: str,
    final_tags: list[Any],
    parsed_date: Any,
) -> dict[str, Any]:
    # Categories is a list in schema, but currently single string. Wrap it.
    # Schema expects list[str].
    categories_list = [data.final_category] if data.final_category else []
    return {
        "title": final_title,
        # REVIEW: canonical default is SCHEMA_VERSION=1; is this intentionally 2?
        "schema_version": 2,
        "date": parsed_date,
        "author": "Noticiencias AI",
        "categories": categories_list,
        "tags": final_tags,
        "excerpt": final_excerpt,
    }


def apply_ai_image_disclosure(
    image_alt: str | None, image_origin: str | None
) -> str | None:
    """Prefix the visible caption of an AI-generated hero image.

    The frontend renders `image_alt` as the `<figcaption>` under the hero, so
    the prefix is the reader-facing disclosure. Only `ai_generated` briefs are
    labeled; every other origin (and a missing alt) is returned unchanged.

    Idempotent: a value that already starts with the prefix (case-insensitive)
    is returned untouched, so reprocessing a post cannot stack labels.
    """
    if not image_alt or image_origin != "ai_generated":
        return image_alt
    if image_alt.casefold().startswith(AI_IMAGE_ALT_PREFIX.casefold()):
        return image_alt
    return f"{AI_IMAGE_ALT_PREFIX}{image_alt}"


def _apply_identity_frontmatter(
    model_dict: dict[str, Any],
    data: PublicationArtifactInput,
    *,
    hl_variants: dict[str, str] | None,
) -> None:
    if data.article_id and data.article_id != "unknown":
        model_dict["refinery_id"] = data.article_id
    if hl_variants:
        model_dict["headlines_variants"] = hl_variants


_ENRICHMENT_KEYS = (
    "summary_points",
    "glossary",
    "fact_check",
    "why_it_matters",
    "confidence",
    "sources",
    *OPTIONAL_EVIDENCE_ENRICHMENT_KEYS,
)
_PASSTHROUGH_KEYS = (
    "uncertainty_note",
    "featured",
    "featured_rank",
    "investigation",
)


def _apply_generated_enrichment(
    model_dict: dict[str, Any], enrichment_fields: dict[str, Any]
) -> None:
    # V2 Editorial Enrichment Fields (Stage 6 generated).
    # Generated values serve as defaults. Upstream raw_text values
    # take precedence when present (allows pipeline overrides and
    # manual editorial corrections from the Refinery UI).
    for key in _ENRICHMENT_KEYS:
        generated_value = enrichment_fields.get(key)
        if generated_value:
            model_dict[key] = generated_value


def _apply_upstream_enrichment(
    model_dict: dict[str, Any], raw_text: str | dict
) -> None:
    # Upstream raw_text overrides for enrichment fields
    if not isinstance(raw_text, dict):
        return
    for key in _ENRICHMENT_KEYS:
        if key in raw_text and raw_text[key]:
            model_dict[key] = raw_text[key]


def _apply_passthrough_fields(model_dict: dict[str, Any], raw_text: str | dict) -> None:
    # Non-enrichment passthrough fields (not generated by Stage 6)
    if not isinstance(raw_text, dict):
        return
    for key in _PASSTHROUGH_KEYS:
        if key in raw_text:
            model_dict[key] = raw_text[key]


def _apply_enrichment_fields(
    model_dict: dict[str, Any],
    enrichment_fields: dict[str, Any],
    raw_text: str | dict,
) -> None:
    _apply_generated_enrichment(model_dict, enrichment_fields)
    _apply_upstream_enrichment(model_dict, raw_text)
    _apply_passthrough_fields(model_dict, raw_text)


def _overclaim_claim_text(final_title: str, model_dict: dict[str, Any]) -> str:
    return " ".join(
        [
            str(final_title or ""),
            *[
                str(item)
                for item in (model_dict.get("why_it_matters") or [])
                if isinstance(item, str)
            ],
            str((model_dict.get("headlines_variants") or {}).get("benefit", "")),
        ]
    )


def _enforce_overclaim_gate(
    model_dict: dict[str, Any],
    data: PublicationArtifactInput,
    *,
    final_title: str,
    requires_uncertainty_note: bool,
    uncertainty_note: str | None,
) -> None:
    # Flag reader-facing narrative that contradicts that counterweight
    # (plan 083): a post that disclaims clinical validation should not
    # also assert the capability in the present tense in
    # `why_it_matters` / `headlines_variants.benefit`. Advisory by
    # default — the PR reviewer (and the Codex re-review) act on it —
    # except inside health scope, where plan 111 escalates to a
    # hard block below.
    overclaims = find_unvalidated_capability_claims(
        model_dict,
        requires_uncertainty_note=requires_uncertainty_note,
        uncertainty_note=uncertainty_note,
    )
    if not overclaims:
        return
    joined_overclaims = " | ".join(overclaims)
    logger.warning(
        "Present-tense capability claim(s) under a declared "
        "uncertainty counterweight — reframe as prospective before "
        f"merge: {joined_overclaims}"
    )
    # Health-scope escalation (plan 111): outside health scope
    # the warning above stays advisory for the PR reviewer.
    # Inside health scope (clinical categories or trigger
    # vocabulary in the claim-bearing fields) an unvalidated
    # present-tense capability claim is a patient-safety-grade
    # defect — block publication until reframed as prospective.
    # The universal verifier-disputed gate below is untouched.
    block_message = _capability_overclaim_block(
        overclaims,
        categories=model_dict.get("categories"),
        raw_category=data.raw_category,
        metadata_category=data.metadata_category,
        claim_text=_overclaim_claim_text(final_title, model_dict),
    )
    if block_message is not None:
        raise GeneratedArticleValidationError(
            block_message,
            error_code="editorial_capability_overclaim",
        )


def _ground_generated_sources(
    model_dict: dict[str, Any], data: PublicationArtifactInput
) -> list[str]:
    """Contrast generated ``sources`` with the ingested evidence (plan 211)."""
    sources = model_dict.get("sources")
    manual = isinstance(data.raw_text, dict) and bool(data.raw_text.get("sources"))
    if manual or not data.evidence_text.strip() or not isinstance(sources, list):
        return []
    grounding = ground_sources(
        [s for s in sources if isinstance(s, dict)],
        source_url=data.source_url,
        source_title=data.title,
        source_publisher=data.source_name,
        evidence_text=data.evidence_text,
        article_date=model_dict.get("date"),
        source_date=data.source_published_date,
    )
    if not grounding.changed:
        return []
    model_dict["sources"] = grounding.sources
    notes: list[str] = []
    if grounding.dropped:
        notes.append(
            "Fuentes descartadas por no estar en la evidencia ingerida: "
            + " | ".join(grounding.dropped)
        )
    if grounding.dates_removed:
        notes.append(
            "Fechas de fuente omitidas por inverosímiles: "
            + " | ".join(grounding.dates_removed)
        )
    if grounding.primary_added:
        notes.append("Se añadió la fuente primaria del artículo.")
    return notes


def _lower_categorical_claims(
    model_dict: dict[str, Any], *, caveated: bool
) -> list[str]:
    fact_check = model_dict.get("fact_check")
    if not isinstance(fact_check, list):
        return []
    lowered, downgraded = downgrade_unattributed_certainty(
        [f for f in fact_check if isinstance(f, dict)],
        requires_uncertainty_note=caveated,
    )
    if not downgraded:
        return []
    model_dict["fact_check"] = lowered
    return [
        "Afirmaciones categóricas bajadas de confirmed a uncertain: "
        + " | ".join(downgraded)
    ]


def _sanitize_body(final_content: str) -> tuple[str, list[str]]:
    notes: list[str] = []
    body, hashtags = strip_stray_hashtags(final_content)
    if hashtags:
        notes.append(f"Se quitaron {hashtags} #etiqueta(s) del cuerpo.")
    body, loose_headline = strip_leading_headline_line(body)
    if loose_headline:
        notes.append(f"Se quitó una línea de titular suelta: {loose_headline!r}")
    formatted = format_scientific_notation(body)
    if formatted != body:
        body = formatted
        notes.append("Se normalizó notación científica en el cuerpo.")
    return body, notes


# Reader-facing frontmatter fields eligible for scientific notation formatting.
# Tags, categories, dates, slugs, URLs and identity fields are never touched.
_SCIENTIFIC_TEXT_FIELDS = (
    "title",
    "excerpt",
    "headlines_variants",
    "summary_points",
    "glossary",
    "fact_check",
    "why_it_matters",
    "uncertainty_note",
    "evidence_detail",
    "known_points",
    "open_questions",
    "sources",
)
_SCIENTIFIC_PROTECTED_KEYS = frozenset({"url", "doi", "source_url"})


def _format_scientific_value(value: Any) -> Any:
    if isinstance(value, str):
        return format_scientific_notation(value)
    if isinstance(value, list):
        return [_format_scientific_value(item) for item in value]
    if isinstance(value, dict):
        return {
            key: (
                item
                if key in _SCIENTIFIC_PROTECTED_KEYS
                else _format_scientific_value(item)
            )
            for key, item in value.items()
        }
    return value


def _format_scientific_fields(model_dict: dict[str, Any]) -> list[str]:
    changed: list[str] = []
    for key in _SCIENTIFIC_TEXT_FIELDS:
        if key not in model_dict:
            continue
        formatted = _format_scientific_value(model_dict[key])
        if formatted != model_dict[key]:
            model_dict[key] = formatted
            changed.append(key)
    return changed


def _reader_facing_strings(model_dict: dict[str, Any]) -> list[str]:
    strings: list[str] = []
    for key in ("summary_points", "why_it_matters", "excerpt", "title"):
        value = model_dict.get(key)
        values = value if isinstance(value, list) else [value]
        strings.extend(v for v in values if isinstance(v, str))
    return strings


def _advisory_integrity_notes(model_dict: dict[str, Any], body: str) -> list[str]:
    notes: list[str] = []
    names = find_name_inconsistencies(_reader_facing_strings(model_dict), body)
    if names:
        notes.append(
            "Nombres del frontmatter ausentes del cuerpo: " + " | ".join(names)
        )
    second_person = {s.lower() for s in find_second_person_address(body)}
    if second_person:
        notes.append(
            "Interpelación al lector en segunda persona: "
            + ", ".join(sorted(second_person))
        )
    return notes


def _assign_source_roles(
    model_dict: dict[str, Any], data: PublicationArtifactInput
) -> list[str]:
    """Plan 228: role every source and add the resolved primary source.

    Operator-supplied ``sources`` are never touched (same rule as plan 211).
    """
    raw = data.raw_text if isinstance(data.raw_text, dict) else {}
    sources = model_dict.get("sources")
    if raw.get("sources") or not isinstance(sources, list):
        return []
    roled, notes = assign_source_roles(
        [s for s in sources if isinstance(s, dict)],
        primary_links=raw.get("primary_sources") or [],
        source_url=data.source_url,
        source_first_party=bool(raw.get("source_first_party")),
        report_missing="primary_resolution" in raw,
    )
    model_dict["sources"] = roled
    return notes


def _apply_source_integrity(
    model_dict: dict[str, Any],
    data: PublicationArtifactInput,
    *,
    requires_uncertainty_note: bool,
) -> tuple[str, str]:
    """Repair or flag source/claim defects (plan 211); return ``(body, notes)``.

    Operator-supplied ``sources`` in ``raw_text`` are never touched. The
    verifier-driven ``disputed`` gate is not affected: it reads
    ``verified_fact_check``.
    """
    notes = _ground_generated_sources(model_dict, data)
    notes += _assign_source_roles(model_dict, data)
    for field_name in ("title", "excerpt"):
        raw_val = model_dict.get(field_name)
        if isinstance(raw_val, str):
            clean_val = strip_inline_latex(raw_val)
            if clean_val != raw_val:
                model_dict[field_name] = clean_val
                notes.append(f"Se limpió LaTeX en línea de {field_name}.")
    notes += _lower_categorical_claims(model_dict, caveated=requires_uncertainty_note)
    body, body_notes = _sanitize_body(data.final_content)
    notes += body_notes
    notes += _advisory_integrity_notes(model_dict, body)
    for note in notes:
        logger.warning("Source integrity (plan 211): {}", note)
    return body, " ".join(notes)


def _enforce_v2_completeness_gate(
    model_dict: dict[str, Any],
    required_enrichment_fields: tuple[str, ...],
) -> None:
    # V2 contract enforcement: a schema_version >= 2 article MUST
    # carry every enrichment field.  Omission means Stage 6 produced
    # empty or invalid output — treat as retryable editorial failure.
    schema_ver = model_dict.get("schema_version", 1)
    if isinstance(schema_ver, int) and schema_ver >= 2:
        missing = [k for k in required_enrichment_fields if not model_dict.get(k)]
        if missing:
            raise GeneratedArticleValidationError(
                f"V2 article missing required enrichment fields: {missing}. "
                "Stage 6 output is incomplete; retry or supply fields manually.",
                error_code="editorial_v2_incomplete",
            )


def _enforce_fact_check_gate(
    verified_fact_check: list[Any],
    *,
    model_dict: dict[str, Any],
    data: PublicationArtifactInput,
) -> dict[str, Any]:
    """Fail-closed Stage 7 gate (Phase 2c + Plan 209 / Plan 265).

    1. Blocks immediately if the independent verifier returned any ``disputed``
       claim (``editorial_fact_check_disputed``).
    2. Handles explicit upstream ``raw_text["fact_check"]`` manual overrides by
       building a typed ``manual_override`` attestation (invalid/empty overrides
       fail closed instead of bypassing verification).
    3. Otherwise requires an explicit, complete ``reviewed`` attestation whose
       ``claims_hash`` and ``body_sha256`` match the final verified claims and
       body (``editorial_fact_check_unverified``, retryable).
    """
    disputed_labels = [
        str(item.get("label", "")).strip() or "(sin descripción)"
        for item in verified_fact_check
        if isinstance(item, dict) and item.get("status") == "disputed"
    ]
    if disputed_labels:
        raise GeneratedArticleValidationError(
            "Fact-check verification disputed the following claim(s) "
            f"against the article's own source content: {disputed_labels}. "
            "Publication blocked pending correction.",
            error_code="editorial_fact_check_disputed",
        )

    attestation: dict[str, Any] | None
    if isinstance(data.raw_text, dict) and "fact_check" in data.raw_text:
        override_claims = data.raw_text.get("fact_check")
        model_dict["fact_check"] = (
            override_claims if isinstance(override_claims, list) else []
        )
        attestation = build_manual_override_attestation(
            claims=model_dict["fact_check"],
            body_text=data.final_content,
            source_text=data.evidence_text,
        ).as_dict()
        decision = evaluate_fact_check_attestation(
            attestation,
            final_claims=model_dict["fact_check"],
            body_text=data.final_content,
        )
    else:
        attestation = (
            dict(data.fact_check_attestation)
            if isinstance(data.fact_check_attestation, dict)
            else None
        )
        decision = evaluate_fact_check_attestation(
            attestation,
            final_claims=model_dict.get("fact_check"),
            body_text=data.final_content,
        )
    if not decision.ok:
        raise GeneratedArticleValidationError(
            decision.reason,
            error_code=decision.error_code,
        )
    assert attestation is not None  # guaranteed when decision.ok is True
    return attestation


def _serialize_article(
    model_dict: dict[str, Any],
    hooks: PublicationArtifactHooks,
    final_content: str,
) -> tuple[dict[str, Any], str]:
    # Dump to YAML
    # Use python mode to preserve native date types and emit
    # YAML date tokens without quotes for Astro z.date() compatibility.
    model_dict = hooks.normalize_frontmatter(model_dict)

    # Custom dumper to ensure correct formatting (e.g. no aliases)
    # Safe dump usually avoids complex tags
    yaml_frontmatter = yaml.safe_dump(
        model_dict,
        allow_unicode=True,
        default_flow_style=False,
        sort_keys=False,
        width=1000,  # Avoid wrapping long lines unnecessarily
    ).strip()

    # Prepare full article
    return model_dict, f"---\n{yaml_frontmatter}\n---\n\n{final_content}"


def _apply_uncertainty_counterweight(
    model_dict: dict[str, Any], headlines: dict[str, Any]
) -> tuple[bool, str | None]:
    requires_uncertainty_note, uncertainty_note = resolve_uncertainty_counterweight(
        headlines, model_dict.get("confidence")
    )
    model_dict["requires_uncertainty_note"] = requires_uncertainty_note
    if uncertainty_note:
        model_dict["uncertainty_note"] = uncertainty_note
    return requires_uncertainty_note, uncertainty_note


def prepare_editorial_draft(
    data: PublicationArtifactInput,
    hooks: PublicationArtifactHooks,
    *,
    critic_verdict: dict[str, Any] | None = None,
    grounding_notes: str = "",
) -> EditorialDraft:
    """Run editorial gates and seal their result without requiring media."""
    final_title = _sanitize_headline(
        data.headlines.get("direct", data.title), list_fallback="Untitled"
    )
    final_excerpt = _sanitize_headline(
        data.headlines.get("excerpt", ""), list_fallback=""
    )
    final_tags = _normalize_tags(data.headlines, data.raw_category)

    model_dict: dict[str, Any] = {}
    # Construct Frontmatter using Strict Contract
    try:
        model_dict = _base_frontmatter(
            data,
            final_title=final_title,
            final_excerpt=final_excerpt,
            final_tags=final_tags,
            parsed_date=_parse_publication_date(data.override_date),
        )
        if data.source_url:
            model_dict["source_url"] = data.source_url
        _apply_identity_frontmatter(
            model_dict, data, hl_variants=_headline_variants(data.headlines)
        )
        _apply_enrichment_fields(model_dict, data.enrichment_fields, data.raw_text)

        requires_uncertainty_note, uncertainty_note = _apply_uncertainty_counterweight(
            model_dict, data.headlines
        )
        # Snapshot fact_check before deterministic Plan 211 downgrade so Stage 7's
        # claims_hash matches the exact pre-downgrade verified list.
        pre_downgrade_claims = (
            list(model_dict["fact_check"])
            if isinstance(model_dict.get("fact_check"), list)
            else None
        )

        body, integrity_notes = _apply_source_integrity(
            model_dict,
            data,
            requires_uncertainty_note=requires_uncertainty_note
            or bool(uncertainty_note),
        )
        if integrity_notes:
            grounding_notes = (
                f"{grounding_notes}\n{integrity_notes}".strip()
                if grounding_notes
                else integrity_notes
            )
        _enforce_overclaim_gate(
            model_dict,
            data,
            final_title=final_title,
            requires_uncertainty_note=requires_uncertainty_note,
            uncertainty_note=uncertainty_note,
        )
        _enforce_v2_completeness_gate(model_dict, data.required_enrichment_fields)
        verified_attestation = _enforce_fact_check_gate(
            data.verified_fact_check,
            model_dict=(
                {**model_dict, "fact_check": pre_downgrade_claims}
                if pre_downgrade_claims is not None
                else model_dict
            ),
            data=data,
        )
        scientific_fields = _format_scientific_fields(model_dict)
        if scientific_fields:
            note = "Se normalizó notación científica en: " + ", ".join(
                scientific_fields
            )
            grounding_notes = (
                f"{grounding_notes}\n{note}".strip() if grounding_notes else note
            )

        model_dict = hooks.normalize_frontmatter(model_dict)
        content = normalize_text_hygiene(
            hooks.strip_emojis(
                hooks.upsert_source_identity(body, data.source_id, data.source_name)
            )
        )
        sealed_attestation = rebind_attestation_after_seal(
            verified_attestation,
            final_claims=model_dict.get("fact_check") or [],
            sealed_body=content,
        )
        return EditorialDraft(
            article_id=data.article_id,
            content=content,
            frontmatter=model_dict,
            source_id=data.source_id,
            source_name=data.source_name,
            source_url=data.source_url,
            critic_verdict=critic_verdict,
            fact_check_attestation=sealed_attestation,
            grounding_notes=grounding_notes,
        )
    except ValidationError as ve:
        logger.error(f"AstroPost Contract Validation Failed: {ve}")
        # Fallback to manual construction or raise?
        # FAIL CLOSED: Raise error to prevent invalid content
        raise ValueError(f"Content Contract Violation: {ve}") from ve
    except Exception as e:
        logger.error(f"Error generating frontmatter: {e}")
        raise


def assemble_editorial_draft(
    draft: EditorialDraft,
    *,
    image_url: str,
    image_alt: str | None,
    image_origin: str | None,
    hooks: PublicationArtifactHooks,
) -> PublicationArtifact:
    """Apply actual media to sealed work and validate the public contract."""
    if not draft.matches_final_review():
        raise GeneratedArticleValidationError(
            "Borrador sin revisión final vigente.",
            error_code="editorial_fact_check_unverified",
        )
    schema_ver = draft.frontmatter.get("schema_version", 1)
    raw_fact_check = draft.frontmatter.get("fact_check")
    if (isinstance(schema_ver, int) and schema_ver >= 2) or raw_fact_check:
        fc_decision = evaluate_fact_check_attestation(
            draft.fact_check_attestation,
            final_claims=raw_fact_check if isinstance(raw_fact_check, list) else None,
            body_text=draft.content,
        )
        if not fc_decision.ok:
            raise GeneratedArticleValidationError(
                fc_decision.reason,
                error_code=fc_decision.error_code,
            )
    if not isinstance(image_url, str) or not image_url.strip():
        raise GeneratedArticleValidationError(
            "A resolved image is required before publication",
            error_code="image_required",
        )
    resolved_alt = resolve_hero_alt_text(image_alt, str(draft.frontmatter["title"]))
    if resolved_alt:
        resolved_alt = format_scientific_notation(resolved_alt)
    if resolved_alt and resolved_alt != (image_alt or "").strip():
        logger.info("Hero alt recomputed with the Spanish headline.")
    if resolved_alt and image_origin == "ai_generated":
        logger.info(
            "Applying AI image disclosure to the visible caption "
            "(image_origin=ai_generated, article={}).",
            draft.article_id,
        )
    media = {
        "image": image_url,
        "image_alt": apply_ai_image_disclosure(resolved_alt, image_origin),
    }
    # Preserve the existing frontmatter insertion order: core editorial keys,
    # media, then source/identity/enrichment. No editorial generation runs here.
    model_dict = dict(draft.frontmatter)
    core_keys = (
        "title",
        "schema_version",
        "date",
        "author",
        "categories",
        "tags",
        "excerpt",
    )
    model_dict = {
        **{key: model_dict[key] for key in core_keys if key in model_dict},
        **media,
        **{key: val for key, val in model_dict.items() if key not in core_keys},
    }
    _normalized, markdown = _serialize_article(model_dict, hooks, draft.content)
    markdown = hooks.strip_emojis(markdown)
    # Validate the actual emitted metadata: normalization/emoji stripping can
    # change strings after the draft was sealed (for example an emoji title).
    emitted_frontmatter = yaml.safe_load(
        markdown.partition("---\n")[2].partition("\n---\n")[0]
    )
    actual = {k: v for k, v in emitted_frontmatter.items() if k not in media}
    if (
        actual != draft.frontmatter
        or markdown.partition("\n---\n\n")[2] != draft.content
    ):
        raise GeneratedArticleValidationError(
            "La serialización cambió el borrador ya verificado.",
            error_code="editorial_fact_check_unverified",
        )
    try:
        AstroPost.model_validate(emitted_frontmatter)
    except ValidationError as exc:
        raise ValueError(f"Content Contract Violation: {exc}") from exc
    return PublicationArtifact(markdown=markdown, frontmatter=emitted_frontmatter)


def run_publication_artifact_stage(
    data: PublicationArtifactInput,
    hooks: PublicationArtifactHooks,
) -> PublicationArtifact:
    """Compatible final-artifact entry point using prepare then strict assembly."""
    draft = prepare_editorial_draft(data, hooks)
    if hooks.review_final is None or not data.evidence_text.strip():
        raise GeneratedArticleValidationError(
            "Falta la revisión final con evidencia.",
            error_code="editorial_fact_check_unverified",
        )
    draft = hooks.review_final(draft)
    if not draft.matches_final_review(data.evidence_text):
        raise GeneratedArticleValidationError(
            "Revisión de otra evidencia.", error_code="editorial_fact_check_unverified"
        )
    return assemble_editorial_draft(
        draft,
        image_url=data.image_url or "",
        image_alt=data.image_alt,
        image_origin=data.image_origin,
        hooks=hooks,
    )
