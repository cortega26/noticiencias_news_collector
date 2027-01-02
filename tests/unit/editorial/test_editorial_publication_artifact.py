"""Unit tests for the final publication artifact stage (plan 060 Phase 7c-4).

Exercises `run_publication_artifact_stage` without an `EditorAgent`: hooks are
recording/identity callbacks, so the tests pin the frontmatter envelope, the
publication gates and their typed failure codes.
"""

from __future__ import annotations

from datetime import date

import pytest
import yaml

from news_collector.components.editorial.editorial_publication_artifact import (
    GeneratedArticleValidationError,
    PublicationArtifactHooks,
    PublicationArtifactInput,
    run_publication_artifact_stage,
)
from news_collector.editorial.fact_check_policy import build_fact_check_attestation

_REQUIRED_ENRICHMENT_FIELDS = (
    "summary_points",
    "glossary",
    "fact_check",
    "why_it_matters",
    "confidence",
    "sources",
)

# Verbatim Codex P1 case from plan 083: a present-tense capability claim.
_CODEX_WHY_IT_MATTERS = (
    "Al aprovechar sensores CGM cada vez más accesibles, GlucoFM permite una "
    "detección temprana y un manejo personalizado de la glucosa, lo que podría "
    "disminuir complicaciones asociadas a la diabetes en la población."
)


def _enrichment() -> dict:
    return {
        "summary_points": ["Punto uno", "Punto dos"],
        "glossary": [{"term": "Término", "definition": "Definición"}],
        "fact_check": [{"label": "Afirmación", "status": "confirmed"}],
        "why_it_matters": ["Relevancia regional"],
        "confidence": "Alta — metodología sólida.",
        "sources": [
            {"title": "Fuente", "url": "https://example.com/fuente", "publisher": "Ed"}
        ],
    }


def _normalize_identity(payload: dict) -> dict:
    return payload


def _upsert_identity(
    markdown: str, source_id: str | None, source_name: str | None
) -> str:
    return (
        f"{markdown}\n\n<!-- source_identity: source_id={source_id}; "
        f"source_name={source_name} -->"
    )


def _strip_identity(text: str) -> str:
    return text


def _hooks(
    normalize_frontmatter=_normalize_identity,
    upsert_source_identity=_upsert_identity,
    strip_emojis=_strip_identity,
) -> PublicationArtifactHooks:
    return PublicationArtifactHooks(
        normalize_frontmatter=normalize_frontmatter,
        upsert_source_identity=upsert_source_identity,
        strip_emojis=strip_emojis,
        review_final=lambda draft: draft.bind_final_review(body_audit_status="clean"),
    )


def _input(**overrides) -> PublicationArtifactInput:
    values: dict = {
        "evidence_text": "Fuente https://example.com/fuente",
        "final_content": "## Cuerpo\n\nTexto del artículo.",
        "headlines": {
            "direct": "Título directo",
            "excerpt": "Resumen del artículo listo para SEO.",
            "tags": ["ciencia"],
        },
        "enrichment_fields": _enrichment(),
        "verified_fact_check": [{"label": "Afirmación", "status": "confirmed"}],
        "raw_text": {"id": "article-1"},
        "override_date": "2026-09-26",
        "article_id": "article-1",
        "title": "Título original",
        "final_category": "ciencia",
        "raw_category": "ciencia",
        "metadata_category": None,
        "image_url": "https://example.com/hero.jpg",
        "image_alt": "Descripción",
        "image_origin": None,
        "source_id": "source-1",
        "source_name": "Fuente",
        "source_url": "https://example.com/article",
        "required_enrichment_fields": _REQUIRED_ENRICHMENT_FIELDS,
    }
    values.update(overrides)
    if "fact_check_attestation" not in overrides:
        enr = values.get("enrichment_fields") or {}
        claims = (
            enr.get("fact_check")
            if isinstance(enr, dict) and enr.get("fact_check")
            else values.get("verified_fact_check") or []
        )
        values["fact_check_attestation"] = build_fact_check_attestation(
            verification_status="reviewed",
            claims=claims,
            claims_checked=len(claims) if isinstance(claims, list) else 0,
            body_text=str(values.get("final_content") or ""),
            source_text=str(values.get("evidence_text") or ""),
            provider="groq",
            model="openai/gpt-oss-120b",
            independent_from_drafter=True,
        ).as_dict()
    return PublicationArtifactInput(**values)


def test_happy_path_builds_frontmatter_and_markdown() -> None:
    result = run_publication_artifact_stage(_input(), _hooks())

    assert result.frontmatter["title"] == "Título directo"
    assert result.frontmatter["schema_version"] == 2
    assert result.frontmatter["date"] == date(2026, 9, 26)
    assert result.frontmatter["categories"] == ["ciencia"]
    assert result.frontmatter["tags"]
    assert result.frontmatter["summary_points"] == ["Punto uno", "Punto dos"]
    assert result.frontmatter["requires_uncertainty_note"] is False

    assert result.markdown.startswith("---\n")
    assert "## Cuerpo" in result.markdown
    assert "source_id=source-1" in result.markdown


def test_missing_override_date_refuses_runtime_clock() -> None:
    with pytest.raises(ValueError, match="process_article requires override_date"):
        run_publication_artifact_stage(_input(override_date=None), _hooks())


def test_markdown_goes_through_strip_emojis_hook() -> None:
    result = run_publication_artifact_stage(
        _input(), _hooks(strip_emojis=lambda text: "X" + text)
    )

    assert result.markdown.startswith("X---")


def test_frontmatter_goes_through_normalize_hook() -> None:
    result = run_publication_artifact_stage(
        _input(),
        _hooks(normalize_frontmatter=lambda payload: {**payload, "hooked": True}),
    )

    assert result.frontmatter["hooked"] is True
    assert "hooked: true" in result.markdown


def test_v2_incomplete_blocks_publication() -> None:
    broken = _enrichment()
    broken.pop("sources")

    with pytest.raises(GeneratedArticleValidationError) as excinfo:
        run_publication_artifact_stage(_input(enrichment_fields=broken), _hooks())

    assert excinfo.value.error_code == "editorial_v2_incomplete"


def test_disputed_fact_check_blocks_even_with_upstream_override() -> None:
    data = _input(
        verified_fact_check=[{"label": "Afirmación disputada", "status": "disputed"}],
        raw_text={
            "id": "article-1",
            "fact_check": [{"label": "x", "status": "confirmed"}],
        },
    )

    with pytest.raises(GeneratedArticleValidationError) as excinfo:
        run_publication_artifact_stage(data, _hooks())

    assert excinfo.value.error_code == "editorial_fact_check_disputed"


def test_health_scope_overclaim_blocks_publication() -> None:
    data = _input(
        headlines={
            "direct": "Título",
            "excerpt": "Resumen",
            "tags": [],
            "requires_uncertainty_note": True,
            "uncertainty_note": "El resultado aún es preliminar.",
        },
        enrichment_fields={
            **_enrichment(),
            "why_it_matters": [_CODEX_WHY_IT_MATTERS],
        },
        final_category="Salud",
        raw_category="salud",
    )

    with pytest.raises(GeneratedArticleValidationError) as excinfo:
        run_publication_artifact_stage(data, _hooks())

    assert excinfo.value.error_code == "editorial_capability_overclaim"


def test_image_free_draft_is_not_a_publication_artifact() -> None:
    content = "## Cuerpo\n\n**TL;DR Visual** un plano del laboratorio\n\n**Sección**\n\ntexto final."
    with pytest.raises(GeneratedArticleValidationError) as excinfo:
        run_publication_artifact_stage(
            _input(final_content=content, image_url=None), _hooks()
        )
    assert excinfo.value.error_code == "image_required"
    with_image = run_publication_artifact_stage(_input(final_content=content), _hooks())
    assert "TL;DR Visual" in with_image.markdown


def test_upstream_enrichment_overrides_win() -> None:
    data = _input(
        raw_text={"id": "article-1", "why_it_matters": ["Override editorial"]}
    )

    result = run_publication_artifact_stage(data, _hooks())

    assert result.frontmatter["why_it_matters"] == ["Override editorial"]


def test_ai_generated_alt_gets_the_visible_caption_prefix() -> None:
    """Plan 169: the frontend renders image_alt as the <figcaption>."""
    result = run_publication_artifact_stage(
        _input(image_origin="ai_generated"), _hooks()
    )

    assert result.frontmatter["image_alt"] == (
        "Ilustración generada con IA: Descripción"
    )
    # Disclosure lives in the caption only — never repeated in the prose.
    assert "Ilustración generada con IA" not in result.markdown.split("---", 2)[2]


def test_ai_generated_alt_prefix_is_idempotent() -> None:
    result = run_publication_artifact_stage(
        _input(
            image_alt="Ilustración generada con IA: Descripción",
            image_origin="ai_generated",
        ),
        _hooks(),
    )

    assert result.frontmatter["image_alt"] == (
        "Ilustración generada con IA: Descripción"
    )
    assert result.markdown.count("Ilustración generada con IA:") == 1


def test_ai_generated_alt_prefix_detection_is_case_insensitive() -> None:
    result = run_publication_artifact_stage(
        _input(
            image_alt="ilustración generada con IA: Descripción",
            image_origin="ai_generated",
        ),
        _hooks(),
    )

    assert (
        result.frontmatter["image_alt"].casefold().count("ilustración generada con ia:")
        == 1
    )


@pytest.mark.parametrize("origin", ["licensed", "original", "unknown", None])
def test_non_ai_origins_leave_the_alt_untouched(origin: str | None) -> None:
    result = run_publication_artifact_stage(_input(image_origin=origin), _hooks())

    assert result.frontmatter["image_alt"] == "Descripción"
    assert "Ilustración generada con IA" not in result.markdown


def test_ai_alt_with_colons_serializes_as_valid_quoted_yaml() -> None:
    """Regression for #312: an unquoted ``: `` breaks the frontmatter."""
    result = run_publication_artifact_stage(
        _input(image_origin="ai_generated"), _hooks()
    )

    frontmatter_block = result.markdown.split("---", 2)[1]
    parsed = yaml.safe_load(frontmatter_block)

    assert parsed["image_alt"] == "Ilustración generada con IA: Descripción"
    assert "image_alt: 'Ilustración generada con IA: Descripción'" in result.markdown


def test_preparation_without_media_preserves_editorial_work_and_identity() -> None:
    from news_collector.components.editorial.editorial_publication_artifact import (
        prepare_editorial_draft,
    )

    draft = prepare_editorial_draft(
        _input(image_url=None, image_alt=None),
        _hooks(),
        critic_verdict={"approved": True, "average": 87},
        grounding_notes="Verified against source text.",
    )

    assert draft.frontmatter["title"] == "Título directo"
    assert "image" not in draft.frontmatter
    assert "image_alt" not in draft.frontmatter
    assert draft.article_id == "article-1"
    assert draft.source_id == "source-1"
    assert draft.critic_verdict == {"approved": True, "average": 87}
    assert draft.grounding_notes == "Verified against source text."
    assert "source_id=source-1" in draft.preview_markdown


def test_image_free_preparation_rejects_disputed_fact_check() -> None:
    from news_collector.components.editorial.editorial_publication_artifact import (
        prepare_editorial_draft,
    )

    with pytest.raises(GeneratedArticleValidationError) as excinfo:
        prepare_editorial_draft(
            _input(
                image_url=None,
                verified_fact_check=[{"label": "Dato falso", "status": "disputed"}],
            ),
            _hooks(),
        )
    assert excinfo.value.error_code == "editorial_fact_check_disputed"


def test_preparation_rejects_invalid_editorial_schema_without_placeholder_media() -> (
    None
):
    from news_collector.components.editorial.editorial_publication_artifact import (
        prepare_editorial_draft,
    )

    with pytest.raises(ValueError, match="summary_points must have 2-5"):
        prepare_editorial_draft(
            _input(
                image_url=None,
                enrichment_fields={**_enrichment(), "summary_points": ["Solo uno"]},
            ),
            _hooks(),
        )


def test_saved_draft_assembles_with_ai_disclosure_once_without_editorial_work() -> None:
    from news_collector.components.editorial.editorial_publication_artifact import (
        assemble_editorial_draft,
        prepare_editorial_draft,
    )
    from news_collector.contracts.editorial_draft import EditorialDraft
    from news_collector.contracts.frontend_schema import AstroPost

    draft = prepare_editorial_draft(_input(image_url=None), _hooks())
    replayed = EditorialDraft.model_validate_json(
        draft.model_dump_json()
    ).bind_final_review(body_audit_status="clean")
    artifact = assemble_editorial_draft(
        replayed,
        image_url="/images/generated-roots.webp",
        image_alt="Raíces e hifas en el suelo",
        image_origin="ai_generated",
        hooks=_hooks(),
    )

    parsed = yaml.safe_load(artifact.markdown.split("---", 2)[1])
    post = AstroPost.model_validate(parsed)
    assert post.image == "/images/generated-roots.webp"
    assert post.image_alt == "Ilustración generada con IA: Raíces e hifas en el suelo"
    assert artifact.markdown.count("Ilustración generada con IA:") == 1
    assert artifact.markdown.count("source_id=source-1") == 1
    assert "image" not in replayed.frontmatter


def test_assembly_rejects_missing_image_but_preserves_saved_draft() -> None:
    from news_collector.components.editorial.editorial_publication_artifact import (
        assemble_editorial_draft,
        prepare_editorial_draft,
    )

    draft = prepare_editorial_draft(_input(image_url=None), _hooks())
    with pytest.raises(GeneratedArticleValidationError) as excinfo:
        assemble_editorial_draft(
            draft.bind_final_review(body_audit_status="clean"),
            image_url="",
            image_alt="Raíces",
            image_origin="ai_generated",
            hooks=_hooks(),
        )
    assert excinfo.value.error_code == "image_required"
    assert draft.frontmatter["title"] == "Título directo"


def test_assembly_validates_metadata_after_emoji_stripping() -> None:
    from news_collector.components.editorial.editorial_publication_artifact import (
        assemble_editorial_draft,
        prepare_editorial_draft,
    )

    draft = prepare_editorial_draft(
        _input(
            headlines={
                "direct": "🌱🌱🌱🌱🌱",
                "excerpt": "Descripción suficientemente larga",
            }
        ),
        _hooks(),
    )
    with pytest.raises(GeneratedArticleValidationError, match="serialización"):
        assemble_editorial_draft(
            draft.bind_final_review(body_audit_status="clean"),
            image_url="/images/roots.webp",
            image_alt="Raíces e hifas",
            image_origin="ai_generated",
            hooks=_hooks(strip_emojis=lambda text: text.replace("🌱", "")),
        )


# --- Plan 211: source and claim integrity wiring ---------------------------

_EVIDENCE = "Texto ingerido de la fuente. Ver https://example.com/article para más."


def test_ungrounded_sources_are_dropped_and_primary_source_replaces_them() -> None:
    enrichment = _enrichment()
    enrichment["sources"] = [
        {"title": "Inventada", "url": "https://doi.org/10.1073/pnas.0000000000"},
        {"title": "Portada", "url": "https://www.curtin.edu.au"},
    ]

    result = run_publication_artifact_stage(
        _input(enrichment_fields=enrichment, evidence_text=_EVIDENCE), _hooks()
    )

    assert [s["url"] for s in result.frontmatter["sources"]] == [
        "https://example.com/article"
    ]


def test_empty_evidence_blocks_assembly_and_manual_sources_are_preserved() -> None:
    with pytest.raises(
        GeneratedArticleValidationError, match="revisión final con evidencia"
    ):
        run_publication_artifact_stage(_input(evidence_text=""), _hooks())

    manual = run_publication_artifact_stage(
        _input(
            raw_text={
                "id": "article-1",
                "sources": [{"title": "Manual", "url": "https://example.org/m"}],
            },
            evidence_text=_EVIDENCE,
        ),
        _hooks(),
    )
    assert manual.frontmatter["sources"] == [
        {"title": "Manual", "url": "https://example.org/m"}
    ]


def test_categorical_confirmed_claim_is_downgraded_under_an_uncertainty_note() -> None:
    enrichment = _enrichment()
    enrichment["confidence"] = "Limitada — preprint sin revisión por pares"
    enrichment["fact_check"] = [
        {"label": "El mecanismo explica el sesgo sexual", "status": "confirmed"}
    ]

    result = run_publication_artifact_stage(
        _input(
            enrichment_fields=enrichment,
            verified_fact_check=enrichment["fact_check"],
            headlines={
                "direct": "Título directo",
                "excerpt": "Resumen del artículo listo para SEO.",
                "tags": ["ciencia"],
                "requires_uncertainty_note": True,
                "uncertainty_note": "Es un preprint sin revisión por pares.",
            },
        ),
        _hooks(),
    )

    assert result.frontmatter["requires_uncertainty_note"] is True
    assert result.frontmatter["fact_check"][0]["status"] == "uncertain"


def test_disputed_verdict_still_blocks_after_integrity_rules() -> None:
    with pytest.raises(GeneratedArticleValidationError) as excinfo:
        run_publication_artifact_stage(
            _input(
                verified_fact_check=[{"label": "Explica X", "status": "disputed"}],
                evidence_text=_EVIDENCE,
            ),
            _hooks(),
        )

    assert excinfo.value.error_code == "editorial_fact_check_disputed"


def test_body_is_sanitized_before_it_is_sealed() -> None:
    body = (
        "**Titular suelto sin punto**\n\nPrimer párrafo con #etiqueta suelta.\n\n"
        "## Sección\n\nTexto.\n"
    )

    result = run_publication_artifact_stage(_input(final_content=body), _hooks())

    assert "Titular suelto" not in result.markdown
    assert "#etiqueta" not in result.markdown
    assert "Primer párrafo con etiqueta suelta." in result.markdown
    assert "## Sección" in result.markdown


def test_missing_or_unverified_attestation_fails_closed() -> None:
    with pytest.raises(GeneratedArticleValidationError) as excinfo:
        run_publication_artifact_stage(_input(fact_check_attestation=None), _hooks())
    assert excinfo.value.error_code == "editorial_fact_check_unverified"

    partial = build_fact_check_attestation(
        verification_status="unverified",
        claims=[{"label": "Afirmación", "status": "uncertain"}],
        claims_checked=0,
        body_text="## Cuerpo\n\nTexto del artículo.",
        source_text="",
        issues=("TimeoutError",),
    ).as_dict()
    with pytest.raises(GeneratedArticleValidationError) as excinfo2:
        run_publication_artifact_stage(_input(fact_check_attestation=partial), _hooks())
    assert excinfo2.value.error_code == "editorial_fact_check_unverified"


def test_assemble_editorial_draft_rejects_draft_without_attestation() -> None:
    from news_collector.components.editorial.editorial_publication_artifact import (
        assemble_editorial_draft,
        prepare_editorial_draft,
    )
    from news_collector.contracts.editorial_draft import EditorialDraft

    draft = prepare_editorial_draft(_input(image_url=None), _hooks())
    assert draft.fact_check_attestation is not None
    unattested = EditorialDraft.model_validate(
        {**draft.model_dump(), "fact_check_attestation": None, "seal": ""}
    )
    with pytest.raises(GeneratedArticleValidationError) as excinfo:
        assemble_editorial_draft(
            unattested,
            image_url="https://example.com/hero.jpg",
            image_alt="Descripción",
            image_origin=None,
            hooks=_hooks(),
        )
    assert excinfo.value.error_code == "editorial_fact_check_unverified"


def test_manual_fact_check_override_valid_passes_and_empty_blocks() -> None:
    override_claims = [{"label": "Verificado por editor", "status": "confirmed"}]
    result = run_publication_artifact_stage(
        _input(
            raw_text={"id": "article-1", "fact_check": override_claims},
            fact_check_attestation=None,
        ),
        _hooks(),
    )
    assert result.frontmatter["fact_check"] == override_claims

    with pytest.raises(GeneratedArticleValidationError) as excinfo:
        run_publication_artifact_stage(
            _input(
                raw_text={"id": "article-1", "fact_check": []},
                fact_check_attestation=None,
            ),
            _hooks(),
        )
    assert excinfo.value.error_code == "editorial_fact_check_unverified"


def test_publication_artifact_sanitizes_inline_latex_in_title_and_excerpt() -> None:
    result = run_publication_artifact_stage(
        _input(
            headlines={
                "direct": r"El modelo $\Lambda$CDM y el parámetro $τ$ en cosmología",
                "excerpt": "Un análisis de $CO_2$ y un coste de $10 millones en observatorios.",
            }
        ),
        _hooks(),
    )

    assert (
        result.frontmatter["title"] == "El modelo ΛCDM y el parámetro τ en cosmología"
    )
    assert (
        result.frontmatter["excerpt"]
        == "Un análisis de CO₂ y un coste de $10 millones en observatorios."
    )


def test_publication_artifact_normalizes_scientific_notation_across_fields() -> None:
    claims = [
        {
            "label": "El CO2 y el N2O impulsan el efecto invernadero",
            "status": "confirmed",
        }
    ]
    enrichment = {
        "summary_points": [
            "El H2O y el CO2 regulan el clima",
            "Los flujos se midieron en 10 m3 y 5 m2",
        ],
        "glossary": [
            {
                "term": "Óxido nitroso (N2O)",
                "definition": "Gas de efecto invernadero distinto del CO2.",
            }
        ],
        "fact_check": claims,
        "why_it_matters": ["Reducir el CO2 y el N2O es urgente."],
        "confidence": "Alta — metodología sólida.",
        "sources": [
            {
                "title": "N2O and CO2 fluxes in coastal sediments",
                "url": "https://example.com/N2O-CO2",
                "publisher": "Revista",
            }
        ],
    }
    result = run_publication_artifact_stage(
        _input(
            headlines={
                "direct": "El N2O y el CO2 calientan el planeta",
                "excerpt": "Un estudio mide H2O, N2O y CO2 a 10^-5 de precisión.",
                "question": "¿Cuánto pesa el N2O frente al CO2?",
                "benefit": "Entender el N2O y el CO2",
                "tags": ["ciencia"],
            },
            enrichment_fields=enrichment,
            evidence_text="Fuente https://example.com/N2O-CO2",
            verified_fact_check=claims,
            final_content=(
                "## Cuerpo\n\nEl N2O y el CO2 suben; el límite es 10^-5.\n\n"
                "Ver [detalle](https://example.com/CO2) y https://example.com/N2O.\n\n"
                "```\nN2O\n```\n\n<!-- CO2 -->"
            ),
            image_alt="Gráfico de N2O y CO2",
        ),
        _hooks(),
    )

    fm = result.frontmatter
    assert fm["title"] == "El N₂O y el CO₂ calientan el planeta"
    assert fm["excerpt"] == ("Un estudio mide H₂O, N₂O y CO₂ a 10⁻⁵ de precisión.")
    assert fm["headlines_variants"] == {
        "question": "¿Cuánto pesa el N₂O frente al CO₂?",
        "benefit": "Entender el N₂O y el CO₂",
    }
    assert fm["summary_points"][0] == "El H₂O y el CO₂ regulan el clima"
    assert fm["summary_points"][1] == "Los flujos se midieron en 10 m³ y 5 m²"
    assert fm["glossary"][0]["term"] == "Óxido nitroso (N₂O)"
    assert fm["glossary"][0]["definition"] == (
        "Gas de efecto invernadero distinto del CO₂."
    )
    assert fm["fact_check"][0]["label"] == (
        "El CO₂ y el N₂O impulsan el efecto invernadero"
    )
    assert fm["why_it_matters"] == ["Reducir el CO₂ y el N₂O es urgente."]
    assert fm["sources"][0]["title"] == "N₂O and CO₂ fluxes in coastal sediments"
    assert fm["sources"][0]["url"] == "https://example.com/N2O-CO2"
    assert fm["image_alt"] == "Gráfico de N₂O y CO₂"
    assert "El N₂O y el CO₂ suben; el límite es 10⁻⁵." in result.markdown
    assert "[detalle](https://example.com/CO2)" in result.markdown
    assert "https://example.com/N2O" in result.markdown
    assert "```\nN2O\n```" in result.markdown
    assert "<!-- CO2 -->" in result.markdown
