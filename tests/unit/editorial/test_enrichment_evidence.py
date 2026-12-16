"""Tests for Plan 262 Wave 2/3 editorial evidence enrichment normalization & wiring."""

from __future__ import annotations

import json
import re
from unittest.mock import MagicMock

import pytest
import yaml

from news_collector.components.editorial.ai_editor import (
    EditorAgent,
    sanitize_enrichment_payload,
)
from news_collector.components.editorial.editorial_critic_gate import CriticVerdict
from news_collector.editorial.enrichment_evidence import (
    EVIDENCE_DETAIL_MAX_LENGTH,
    INSTITUTION_MAX_LENGTH,
    normalize_bounded_text,
    normalize_evidence_points,
    normalize_evidence_subject_type,
    normalize_publication_status,
    sanitize_evidence_enrichment,
)
from news_collector.editorial.evidence_gate import evaluate_evidence_gate, gate_markdown
from news_collector.editorial.grounding import check_grounding


def _parse_frontmatter(markdown: str) -> dict:
    match = re.search(r"---\n(.*?)\n---", markdown, re.DOTALL)
    assert match is not None
    return yaml.safe_load(match.group(1))


class TestEnrichmentEvidenceNormalization:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("humans", "humans"),
            ("  Personas ", "humans"),
            ("ratones", "animals"),
            ("in vitro", "in_vitro"),
            ("Cultivo celular", "in_vitro"),
            ("simulación computacional", "computational"),
            ("estudio observacional", "observational"),
            ("experimento de laboratorio", "experimental"),
            ("fases mixtas", "mixed"),
            ("desconocido", "unknown"),
            ("", None),
            ("   ", None),
            ("magical_guess", None),
            (None, None),
            (42, None),
        ],
    )
    def test_normalize_evidence_subject_type(self, raw, expected) -> None:
        assert normalize_evidence_subject_type(raw) == expected

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("peer_reviewed", "peer_reviewed"),
            ("Revisada por pares", "peer_reviewed"),
            ("preprint", "preprint"),
            ("preimpresión", "preprint"),
            ("congreso", "conference"),
            ("otra", "other"),
            ("", None),
            ("rumor", None),
            (None, None),
            (123, None),
        ],
    )
    def test_normalize_publication_status(self, raw, expected) -> None:
        assert normalize_publication_status(raw) == expected

    def test_normalize_bounded_text_trims_and_caps_on_word_boundary(self) -> None:
        assert normalize_bounded_text("  MIT\n\tLab  ", max_length=20) == "MIT Lab"
        assert normalize_bounded_text("   ", max_length=20) is None
        assert normalize_bounded_text(123, max_length=20) is None
        assert normalize_bounded_text("abc", max_length=1) == "a"
        assert normalize_bounded_text("superlongwordwithoutspaces", max_length=10) == (
            "superlong…"
        )
        long_text = "Estudio experimental con " + ("detalles " * 40)
        capped = normalize_bounded_text(
            long_text, max_length=EVIDENCE_DETAIL_MAX_LENGTH
        )
        assert capped is not None
        assert len(capped) <= EVIDENCE_DETAIL_MAX_LENGTH
        assert capped.endswith("…")

    def test_normalize_evidence_points_dedupes_and_caps_at_three(self) -> None:
        assert normalize_evidence_points("not a list") == []
        points = normalize_evidence_points(
            [
                "  Primer hallazgo. ",
                "primer hallazgo.",
                "",
                123,
                "Segundo hallazgo.",
                "Tercer hallazgo.",
                "Cuarto hallazgo que sobra.",
            ]
        )
        assert points == [
            "Primer hallazgo.",
            "Segundo hallazgo.",
            "Tercer hallazgo.",
        ]

    def test_sanitize_evidence_enrichment_omits_invalid_and_keeps_valid(self) -> None:
        raw = {
            "evidence_subject_type": "Ratones",
            "evidence_detail": "  Ensayo en 24 ratones C57BL/6.  ",
            "publication_status": "preimpresión",
            "institution": "Universidad de " + ("Ejemplo " * 30),
            "known_points": ["Se redujo el marcador en ratones.", ""],
            "open_questions": ["Falta comprobar seguridad en personas."],
        }
        cleaned = sanitize_evidence_enrichment(raw)
        assert cleaned["evidence_subject_type"] == "animals"
        assert cleaned["evidence_detail"] == "Ensayo en 24 ratones C57BL/6."
        assert cleaned["publication_status"] == "preprint"
        assert len(cleaned["institution"]) <= INSTITUTION_MAX_LENGTH
        assert cleaned["known_points"] == ["Se redujo el marcador en ratones."]
        assert cleaned["open_questions"] == ["Falta comprobar seguridad en personas."]

    def test_sanitize_enrichment_payload_drops_bad_optional_without_breaking_required(
        self,
    ) -> None:
        payload = {
            "summary_points": ["Punto 1.", "Punto 2."],
            "glossary": [{"term": "PCR", "definition": "Técnica de laboratorio."}],
            "fact_check": [{"label": "Dato confirmado", "status": "confirmed"}],
            "why_it_matters": [],
            "confidence": "Moderada — preprint.",
            "sources": [
                {"title": "Preprint", "url": "https://arxiv.org/abs/2601.00001"}
            ],
            "evidence_subject_type": "invalid_enum",
            "publication_status": "not_a_status",
            "institution": "   ",
            "known_points": [],
            "open_questions": ["Falta revisión por pares."],
        }
        cleaned = sanitize_enrichment_payload(payload)
        assert "evidence_subject_type" not in cleaned
        assert "publication_status" not in cleaned
        assert "institution" not in cleaned
        assert "known_points" not in cleaned
        assert cleaned["open_questions"] == ["Falta revisión por pares."]


class TestEnrichmentEvidencePipelineWiring:
    def test_generate_enrichment_and_process_article_emit_wave3_frontmatter(
        self, tmp_path
    ) -> None:
        enrichment_json = json.dumps(
            {
                "summary_points": [
                    "El ensayo midió un biomarcador en 40 ratones durante 8 semanas.",
                    "El trabajo se difundió como preprint sin revisión por pares.",
                ],
                "glossary": [
                    {
                        "term": "Biomarcador",
                        "definition": "Indicador biológico medible de un proceso.",
                    }
                ],
                "fact_check": [
                    {
                        "label": "El ensayo evaluó 40 ratones durante 8 semanas.",
                        "status": "confirmed",
                    }
                ],
                "why_it_matters": [
                    "Aporta datos preclínicos que orientan ensayos futuros."
                ],
                "confidence": "Moderada — preprint en modelo animal.",
                "sources": [
                    {
                        "title": "Preprint study",
                        "url": "https://www.biorxiv.org/content/10.1101/2026.01.01.000001v1",
                        "publisher": "bioRxiv",
                        "date": "2026-03-01",
                    }
                ],
                "evidence_subject_type": "animals",
                "evidence_detail": "40 ratones evaluados durante 8 semanas; sin ensayos en humanos.",
                "publication_status": "preprint",
                "institution": "MIT",
                "known_points": [
                    "El compuesto redujo el biomarcador en 40 ratones durante 8 semanas."
                ],
                "open_questions": [
                    "Falta comprobar si el efecto se replica en ensayos clínicos con personas."
                ],
            }
        )

        agent = EditorAgent("http://example", "model")
        agent.cache_dir = tmp_path / "editor-cache"
        agent.cache_dir.mkdir(parents=True, exist_ok=True)
        agent.category_resolver._classifier = MagicMock(
            try_classify_article=MagicMock(return_value=None)
        )
        agent._send_prompt = MagicMock(return_value=enrichment_json)
        enrichment = agent._generate_enrichment_fields(
            "Body",
            "Title",
            source_url="https://www.biorxiv.org/content/10.1101/2026.01.01.000001v1",
        )
        assert enrichment["evidence_subject_type"] == "animals"
        assert enrichment["publication_status"] == "preprint"
        assert enrichment["institution"] == "MIT"
        assert len(enrichment["known_points"]) == 1
        assert len(enrichment["open_questions"]) == 1

        # Now run through process_article and verify YAML frontmatter output
        body = (
            "Un equipo del MIT analizó un compuesto experimental en 40 ratones durante "
            "8 semanas y difundió el estudio como preprint en bioRxiv sin revisión por pares.\n\n"
            "## Qué midió el experimento\n\n"
            "Los autores observaron una reducción del biomarcador en el grupo tratado frente "
            "al grupo control en condiciones de laboratorio durante ocho semanas de seguimiento. "
            "Las mediciones se obtuvieron exclusivamente en modelos animales controlados y "
            "registraron la evolución del marcador a lo largo de todo el protocolo experimental.\n\n"
            "## Límites del hallazgo\n\n"
            "El trabajo se limita a 40 ratones y todavía no incluye pruebas de seguridad ni "
            "eficacia en personas, por lo que sus conclusiones requieren validación clínica independiente.\n"
        )
        agent._send_prompt = MagicMock(return_value=body)
        agent._critic_pass = lambda *args: (True, None)  # type: ignore[method-assign]
        agent._critic_editorial_pass = lambda *args, **kwargs: CriticVerdict(True)  # type: ignore[method-assign]
        agent._generate_headlines = lambda *args, **kwargs: {  # type: ignore[method-assign]
            "direct": "Un compuesto reduce un biomarcador en 40 ratones según un preprint del MIT",
            "question": "¿Qué mostró el preprint del MIT sobre el biomarcador en ratones?",
            "benefit": "Datos preclínicos en 40 ratones que aún requieren validación en personas",
            "excerpt": "Un preprint del MIT evaluó un compuesto en 40 ratones durante 8 semanas sin ensayos clínicos.",
        }
        agent._generate_enrichment_fields = MagicMock(return_value=enrichment)
        agent._send_fact_check_prompt = MagicMock(
            side_effect=lambda prompt, *a, **k: (
                {"overall_status": "clean", "material_findings": []}
                if "## Borrador completo a auditar" in prompt
                else {"status": "confirmed"}
            )
        )

        source_content = (
            "Researchers at MIT evaluated an experimental compound in 40 mice over 8 weeks "
            "and posted the preprint on bioRxiv without peer review. "
            "No human clinical trials have been conducted yet. "
        ) * 20

        article_md = agent.process_article(
            {
                "title": "MIT preprint in mice",
                "summary": "Preprint in 40 mice over 8 weeks.",
                "content": source_content,
                "url": "https://www.biorxiv.org/content/10.1101/2026.01.01.000001v1",
                "image_url": "https://example.com/hero.webp",
                "image_alt": "Ilustración conceptual de laboratorio.",
            },
            override_date="2026-03-02",
        )
        fm = _parse_frontmatter(article_md)
        assert fm["evidence_subject_type"] == "animals"
        assert fm["evidence_detail"] == (
            "40 ratones evaluados durante 8 semanas; sin ensayos en humanos."
        )
        assert fm["publication_status"] == "preprint"
        assert fm["institution"] == "MIT"
        assert fm["known_points"] == [
            "El compuesto redujo el biomarcador en 40 ratones durante 8 semanas."
        ]
        assert fm["open_questions"] == [
            "Falta comprobar si el efecto se replica en ensayos clínicos con personas."
        ]

    def test_grounding_and_evidence_gate_inspect_new_wave3_fields(self) -> None:
        source_text = (
            "Researchers at MIT studied 40 mice for 8 weeks in a laboratory experiment. "
            "No clinical trial in humans has been performed yet. "
        ) * 20
        draft_md = gate_markdown(
            "Un equipo del MIT estudió 40 ratones durante 8 semanas.",
            {
                "direct": "Estudio del MIT en 40 ratones",
                "excerpt": "Ensayo en 40 ratones.",
            },
            {
                "summary_points": ["Evaluó 40 ratones.", "Duró 8 semanas."],
                "known_points": ["El ensayo evaluó 9999 pacientes en 14 hospitales."],
                "open_questions": ["Faltan pruebas en personas."],
                "evidence_detail": "Muestra de 40 ratones durante 8 semanas.",
            },
        )
        grounding_report = check_grounding(draft_md, source_text)
        assert any(
            f.field == "known_points" and "9999" in f.detail
            for f in grounding_report.findings
        )
        decision = evaluate_evidence_gate(draft_md, source_text, threshold=1)
        assert decision.blocked is True
        assert any(
            item.value == "9999" and item.field == "known_points"
            for item in decision.unsupported
        )
