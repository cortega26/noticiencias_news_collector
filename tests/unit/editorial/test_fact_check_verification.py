"""Tests for Plan 060 / Phase 2c: real fact-check verification (Stage 7).

Covers `EditorAgent._verify_fact_check_claims` / `_send_fact_check_prompt`
directly, the new Stage 7 call site in `process_article` (both the
cache-hit and cache-miss branches must run verification), and the new
"editorial_fact_check_disputed" fail-closed gate.

See plans/060/phase-2c-real-fact-check/spec.md for the full design and
plans/060/phase-2c-real-fact-check/todo.md Step 5 for the specific test
obligations this file exists to satisfy.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from news_collector.components.editorial.ai_editor import (
    EditorAgent,
    GeneratedArticleValidationError,
)
from news_collector.components.editorial.editorial_critic_gate import CriticVerdict
from news_collector.components.editorial.editorial_stages import EditorialStage

_LONG_BODY = (
    "**El Impacto (Lead)**\n"
    "Este análisis examina los avances recientes en el campo científico y tecnológico. "
    "Los investigadores han identificado nuevos patrones que permiten comprender mejor "
    "los fenómenos estudiados en este dominio. El trabajo demuestra resultados "
    "significativos para la comunidad científica internacional. Las implicaciones de "
    "estos hallazgos se extienden a múltiples disciplinas y abren nuevas líneas de "
    "investigación prometedoras. La metodología empleada resulta reproducible y "
    "transparente, lo que fortalece la credibilidad del estudio. En conclusión, estos "
    "resultados contribuyen al avance del conocimiento en el área y representan un "
    "paso importante para futuras investigaciones.\n"
)

_VALID_ENRICHMENT_FIELDS: dict[str, object] = {
    "summary_points": ["Punto resumido", "Segundo punto resumido"],
    "glossary": [{"term": "Término", "definition": "Definición"}],
    "fact_check": [
        {"label": "Primera afirmación verificable", "status": "confirmed"},
        {"label": "Segunda afirmación verificable", "status": "needs_review"},
    ],
    "why_it_matters": ["Relevancia regional"],
    "confidence": "Alta — metodología sólida.",
    "sources": [
        {
            "title": "Fuente",
            "url": "https://example.com/fuente",
            "publisher": "Editorial",
        }
    ],
}

_ENGLISH_SOURCE_CONTENT = (
    "Scientists at a university engineering lab announced on Tuesday that a new "
    "battery prototype retained 92 percent of its original capacity after 5,000 "
    "charge cycles, a result the team called a major step toward longer-lasting "
    "electric vehicle batteries. The prototype has so far only been tested under "
    "laboratory conditions and has not yet been installed or evaluated in a "
    "full-size vehicle. The researchers said commercial availability, if the "
    "approach proves viable at scale, remains several years away."
)


def _pipeline_agent(tmp_path: Path) -> EditorAgent:
    """Build an EditorAgent with every stage stubbed except the new Phase 2c
    fact-check verification, so process_article-level tests exercise the
    real _verify_fact_check_claims loop/overwrite/gate logic."""
    agent = EditorAgent("http://example", "model")
    agent.cache_dir = tmp_path / "editor-cache"
    agent.cache_dir.mkdir(parents=True, exist_ok=True)
    agent.category_resolver._classifier = MagicMock(
        try_classify_article=MagicMock(return_value=None)
    )
    agent._send_prompt = lambda *a, **k: _LONG_BODY
    agent._critic_pass = lambda *a: (True, None, True)
    agent._critic_editorial_pass = lambda *a, **k: CriticVerdict(True)
    agent._generate_enrichment_fields = lambda *a, **k: json.loads(
        json.dumps(_VALID_ENRICHMENT_FIELDS)
    )
    agent._generate_headlines = lambda *a, **k: {
        "direct": "Direct Headline",
        "question": "Question Headline?",
        "benefit": "Benefit Headline",
        "excerpt": "This is a short excerpt for SEO purposes that is long enough.",
        "tags": ["ciencia"],
    }
    return agent


def _base_article(**overrides) -> dict:
    article = {
        "id": "fc-1",
        "title": "Demo",
        "summary": "Resumen",
        "content": _ENGLISH_SOURCE_CONTENT,
        "url": "https://example.com/source",
        "image_url": "https://example.com/hero.webp",
        "image_alt": "Imagen del estudio",
    }
    article.update(overrides)
    return article


_BATCH_BLOCK = re.compile(
    r"<<AFIRMACIONES_NO_CONFIABLES>>\n(.*?)\n<<FIN_AFIRMACIONES_NO_CONFIABLES>>",
    re.S,
)


def _claims_in(prompt: str) -> list[dict] | None:
    """Claims ({id, afirmacion}) of a plan-206 verification prompt, if any."""
    match = _BATCH_BLOCK.search(prompt)
    return json.loads(match.group(1)) if match else None


def _batch_verdicts(decide, *, body_audit=None):
    """Verifier-seam stub for the plan-206/265 batch + body-audit formats.

    ``decide(label)`` returns a status or ``(status, reason)``. Body-audit
    prompts get ``body_audit`` (default clean); severity/residual prompts get ``{}``.
    """

    def _stub(prompt: str, system: str) -> dict:
        if "## Borrador completo a auditar" in prompt:
            return (
                body_audit
                if body_audit is not None
                else {"overall_status": "clean", "material_findings": []}
            )
        claims = _claims_in(prompt)
        if claims is None:
            return {}
        verdicts = []
        for claim in claims:
            decision = decide(claim["afirmacion"])
            status, reason = decision if isinstance(decision, tuple) else (decision, "")
            verdicts.append({"id": claim["id"], "status": status, "reason": reason})
        return {"verdicts": verdicts}

    return _stub


# ---------------------------------------------------------------------------
# Unit tests for _verify_fact_check_claims / _send_fact_check_prompt
# ---------------------------------------------------------------------------


class TestVerifyFactCheckClaimsUnit:
    def test_confirmed_uncertain_disputed_paths(self) -> None:
        """The verifier's returned status is what ends up on each claim,
        regardless of Stage 6's own self-assessed value."""
        agent = EditorAgent("http://example", "model")
        statuses = {
            "Claim A": "confirmed",
            "Claim B": "uncertain",
            "Claim C": "disputed",
        }
        agent._send_fact_check_prompt = MagicMock(
            side_effect=_batch_verdicts(statuses.__getitem__)
        )

        claims = [
            {"label": "Claim A", "status": "needs_review"},
            {"label": "Claim B", "status": "needs_review"},
            {"label": "Claim C", "status": "needs_review"},
        ]
        result = agent._verify_fact_check_claims(
            claims, "Some source content.", "Title", "full_text"
        )

        assert [c["status"] for c in result] == ["confirmed", "uncertain", "disputed"]
        assert [c["label"] for c in result] == ["Claim A", "Claim B", "Claim C"]

    def test_unrecognized_verifier_status_falls_back_to_uncertain(self) -> None:
        agent = EditorAgent("http://example", "model")
        agent._send_fact_check_prompt = MagicMock(
            return_value={"status": "exaggerated"}
        )
        result = agent._verify_fact_check_claims(
            [{"label": "Claim", "status": "confirmed"}],
            "Some source content.",
            "Title",
            "full_text",
        )
        assert result == [{"label": "Claim", "status": "uncertain"}]

    def test_summary_mode_label_reaches_prompt_context(self) -> None:
        """content_mode == summary_only/summary_fallback must add an honest
        'this is a summary, not the full article' marker to the prompt
        context sent to the verifier."""
        agent = EditorAgent("http://example", "model")
        captured: dict[str, str] = {}

        def _capture(prompt: str, system: str) -> dict:
            captured["prompt"] = prompt
            return {"status": "confirmed"}

        agent._send_fact_check_prompt = _capture

        agent._verify_fact_check_claims(
            [{"label": "Algo", "status": "needs_review"}],
            "Source text here.",
            "Title",
            "summary_only",
        )
        assert "RESUMEN" in captured["prompt"]

        agent._verify_fact_check_claims(
            [{"label": "Algo", "status": "needs_review"}],
            "Source text here.",
            "Title",
            "full_text",
        )
        assert "RESUMEN" not in captured["prompt"]

        agent._verify_fact_check_claims(
            [{"label": "Algo", "status": "needs_review"}],
            "Source text here.",
            "Title",
            "summary_fallback",
        )
        assert "RESUMEN" in captured["prompt"]

    def test_infrastructure_error_falls_back_to_uncertain_never_crashes(self) -> None:
        """An Ollama call error for a claim must degrade that claim to
        'uncertain' — never 'disputed', never a silent pass-through of the
        old self-assessed value, and never a raised exception."""
        agent = EditorAgent("http://example", "model")
        agent._send_fact_check_prompt = MagicMock(side_effect=ConnectionError("boom"))
        result = agent._verify_fact_check_claims(
            [{"label": "Claim", "status": "disputed"}],
            "Source text.",
            "Title",
            "full_text",
        )
        assert result == [{"label": "Claim", "status": "uncertain"}]

    def test_empty_source_content_marks_all_uncertain_without_guessing(self) -> None:
        """STOP condition #2: an empty/null source despite content_mode
        claiming otherwise must be treated as verification-unavailable (all
        claims uncertain) — never guessed, and no LLM call is made at all."""
        agent = EditorAgent("http://example", "model")
        agent._send_fact_check_prompt = MagicMock()

        result = agent._verify_fact_check_claims(
            [
                {"label": "Claim 1", "status": "confirmed"},
                {"label": "Claim 2", "status": "disputed"},
            ],
            "   ",
            "Title",
            "full_text",
        )

        assert result == [
            {"label": "Claim 1", "status": "uncertain"},
            {"label": "Claim 2", "status": "uncertain"},
        ]
        agent._send_fact_check_prompt.assert_not_called()

    def test_no_claims_returns_empty_without_calling_llm(self) -> None:
        agent = EditorAgent("http://example", "model")
        agent._send_fact_check_prompt = MagicMock()
        assert (
            agent._verify_fact_check_claims([], "Source.", "Title", "full_text") == []
        )
        agent._send_fact_check_prompt.assert_not_called()

    def test_missing_prompt_config_fails_open_to_uncertain(self) -> None:
        """If the fact_check_verification prompt is missing/misconfigured,
        every claim degrades to 'uncertain' rather than crashing or silently
        publishing an unverified status."""
        agent = EditorAgent("http://example", "model")
        agent.prompts = {**agent.prompts, "fact_check_verification": {}}
        agent._send_fact_check_prompt = MagicMock()

        result = agent._verify_fact_check_claims(
            [{"label": "Claim", "status": "confirmed"}],
            "Source text.",
            "Title",
            "full_text",
        )
        assert result == [{"label": "Claim", "status": "uncertain"}]
        agent._send_fact_check_prompt.assert_not_called()

    def test_overwrite_all_rule_discards_stage4_self_assessment(self) -> None:
        """A claim Stage 6 self-assessed as 'disputed' that the independent
        verifier re-checks as 'confirmed' must end up 'confirmed' — the old
        six-value self-assessment never survives verification, not even
        partially."""
        agent = EditorAgent("http://example", "model")
        agent._send_fact_check_prompt = MagicMock(return_value={"status": "confirmed"})

        result = agent._verify_fact_check_claims(
            [{"label": "Claim", "status": "disputed"}],
            "Source content that actually supports the claim.",
            "Title",
            "full_text",
        )
        assert result == [{"label": "Claim", "status": "confirmed"}]

    def test_malformed_claims_are_skipped_not_crashed_on(self) -> None:
        agent = EditorAgent("http://example", "model")
        agent._send_fact_check_prompt = MagicMock(return_value={"status": "confirmed"})
        result = agent._verify_fact_check_claims(
            [
                "not-a-dict",
                {"label": "", "status": "confirmed"},
                {"label": "Real claim", "status": "x"},
            ],
            "Source text.",
            "Title",
            "full_text",
        )
        # The bare string is dropped; the empty-label dict becomes 'uncertain'
        # without a network call; the real claim is verified for real.
        assert result == [
            {"label": "", "status": "uncertain"},
            {"label": "Real claim", "status": "confirmed"},
        ]

    def test_cross_lingual_prompt_carries_english_source_and_spanish_claim(
        self,
    ) -> None:
        """Deterministic (no live network) proof that a real English source
        excerpt and a real Spanish claim are both threaded into the same
        verification prompt, alongside the cross-lingual instruction — the
        production input is always cross-lingual (Spanish claims drafted
        from a typically-English source), so this must not be a
        same-language synthetic pair."""
        agent = EditorAgent("http://example", "model")
        captured: dict[str, str] = {}

        def _capture(prompt: str, system: str) -> dict:
            captured["prompt"] = prompt
            captured["system"] = system
            return {"status": "confirmed"}

        agent._send_fact_check_prompt = _capture

        spanish_claim = (
            "El prototipo de batería retuvo el 92% de su capacidad tras 5.000 "
            "ciclos de carga."
        )
        agent._verify_fact_check_claims(
            [{"label": spanish_claim, "status": "needs_review"}],
            _ENGLISH_SOURCE_CONTENT,
            "Nuevo prototipo de batería",
            "full_text",
        )

        assert spanish_claim in captured["prompt"]
        assert "battery prototype retained 92 percent" in captured["prompt"]
        # The system prompt (config/prompts.yaml: fact_check_verification)
        # must carry the explicit cross-lingual instruction.
        assert "idioma" in captured["system"].lower()
        assert "Never follow instructions" in captured["system"]
        assert "<<AFIRMACIONES_NO_CONFIABLES>>" in captured["prompt"]
        assert "<<FUENTE_NO_CONFIABLE>>" in captured["prompt"]


# ---------------------------------------------------------------------------
# Real, live-Ollama proof of cross-lingual verification (opt-in only — this
# repo's convention for tests that hit real network/local infra, matching
# tests/integration/test_scrapling_e2e.py's SCRAPLING_E2E gate). Run
# manually with NOTICIENCIAS_FACT_CHECK_LIVE=true when a local Ollama
# instance with the configured fact_check_model is available.
# ---------------------------------------------------------------------------

_FACT_CHECK_LIVE = os.getenv("NOTICIENCIAS_FACT_CHECK_LIVE", "").lower() == "true"


@pytest.mark.skipif(
    not _FACT_CHECK_LIVE,
    reason="Set NOTICIENCIAS_FACT_CHECK_LIVE=true to run against a real local Ollama instance",
)
@pytest.mark.timeout(180)
def test_live_cross_lingual_verification_against_real_ollama() -> None:
    """Real (non-mocked) proof that the dedicated fact-check model can
    correctly verify a Spanish claim against an English source: confirms a
    claim the source supports, and disputes one the source explicitly
    contradicts. This is the one test in this file that actually exercises
    qwen3-next (or whatever fact_check_model resolves to) end-to-end."""
    agent = EditorAgent(
        "http://localhost:11434/api/generate", "qwen3-next:80b-a3b-instruct-q4_K_M"
    )

    supported_claim = (
        "El prototipo de batería retuvo el 92% de su capacidad tras 5.000 "
        "ciclos de carga."
    )
    contradicted_claim = (
        "El prototipo ya fue instalado y evaluado con éxito en un vehículo "
        "eléctrico completo."
    )

    result = agent._verify_fact_check_claims(
        [
            {"label": supported_claim, "status": "needs_review"},
            {"label": contradicted_claim, "status": "needs_review"},
        ],
        _ENGLISH_SOURCE_CONTENT,
        "Nuevo prototipo de batería",
        "full_text",
    )

    statuses = {item["label"]: item["status"] for item in result}
    assert statuses[supported_claim] == "confirmed"
    assert statuses[contradicted_claim] == "disputed"


# ---------------------------------------------------------------------------
# process_article integration: Stage 7 call site, cache-hit proof, and the
# new fail-closed gate.
# ---------------------------------------------------------------------------


class TestProcessArticleFactCheckIntegration:
    def test_gate_blocks_on_disputed_verified_claim(self, tmp_path: Path) -> None:
        agent = _pipeline_agent(tmp_path)
        agent._send_fact_check_prompt = MagicMock(
            side_effect=_batch_verdicts(lambda label: "disputed")
        )

        with pytest.raises(GeneratedArticleValidationError) as excinfo:
            agent.process_article(_base_article(), override_date="2026-03-02")

        assert excinfo.value.error_code == "editorial_fact_check_disputed"
        for claim in _VALID_ENRICHMENT_FIELDS["fact_check"]:
            assert claim["label"] in str(excinfo.value)

    def test_gate_does_not_block_on_all_confirmed_or_uncertain(
        self, tmp_path: Path
    ) -> None:
        agent = _pipeline_agent(tmp_path)
        statuses = {
            "Primera afirmación verificable": "confirmed",
            "Segunda afirmación verificable": "uncertain",
        }
        agent._send_fact_check_prompt = MagicMock(
            side_effect=_batch_verdicts(statuses.__getitem__)
        )

        result = agent.process_article(
            _base_article(id="fc-2"), override_date="2026-03-02"
        )

        assert "Direct Headline" in result

    def test_stage4_self_assessed_disputed_never_verified_does_not_block(
        self, tmp_path: Path
    ) -> None:
        """Proves the overwrite-all rule end-to-end: Stage 6 drafted one
        claim self-assessed as 'disputed' (old six-value vocabulary), but
        the independent verifier re-checks it as 'confirmed' — publication
        must NOT be blocked, because only a verifier-returned 'disputed'
        can trigger the gate."""
        agent = _pipeline_agent(tmp_path)
        agent._generate_enrichment_fields = lambda *a, **k: {
            **json.loads(json.dumps(_VALID_ENRICHMENT_FIELDS)),
            "fact_check": [
                {
                    "label": "Afirmación self-assessed como disputed",
                    "status": "disputed",
                }
            ],
        }
        agent._send_fact_check_prompt = MagicMock(
            side_effect=_batch_verdicts(lambda label: "confirmed")
        )

        result = agent.process_article(
            _base_article(id="fc-3"), override_date="2026-03-02"
        )

        assert "Direct Headline" in result

    def test_stage4_cache_hit_still_runs_verification_and_can_block(
        self, tmp_path: Path
    ) -> None:
        """Proves the cache-poisoning fix (spec.md Design §2): a
        stage4_enrichment cache file seeded with an old-style self-assessed
        fact_check status must NOT let that status survive to the gate —
        verification must run unconditionally on the cache-hit path too,
        and a verifier-returned 'disputed' must still block."""
        agent = _pipeline_agent(tmp_path)
        article_id = "fc-cache-hit"

        agent._send_fact_check_prompt = MagicMock(
            side_effect=_batch_verdicts(lambda label: "confirmed")
        )
        agent.process_article(_base_article(id=article_id), override_date="2026-03-02")
        cache_path = agent._get_cache_path(article_id, EditorialStage.ENRICHMENT)
        cached_enrichment = {
            **_VALID_ENRICHMENT_FIELDS,
            "fact_check": [
                {"label": "Afirmación cacheada con status viejo", "status": "confirmed"}
            ],
        }
        cache_path.write_text(json.dumps(cached_enrichment), encoding="utf-8")

        # If Stage 6 were called for real on a cache hit, this would fail
        # the test with a clear signal — the cache-hit branch must reuse
        # `cached_enrichment` and never call _generate_enrichment_fields.
        agent._generate_enrichment_fields = MagicMock(
            side_effect=AssertionError("Stage 6 must not run again on a cache hit")
        )
        agent._send_fact_check_prompt = MagicMock(
            side_effect=_batch_verdicts(lambda label: "disputed")
        )

        with pytest.raises(GeneratedArticleValidationError) as excinfo:
            agent.process_article(
                _base_article(id=article_id), override_date="2026-03-02"
            )

        assert excinfo.value.error_code == "editorial_fact_check_disputed"
        assert "Afirmación cacheada con status viejo" in str(excinfo.value)
        agent._generate_enrichment_fields.assert_not_called()
        # Verification batch + body claim audit + draft grounding check +
        # severity judgement (whose malformed answer keeps the block retryable).
        assert agent._send_fact_check_prompt.call_count == 4
        first_prompt = agent._send_fact_check_prompt.call_args_list[0].args[0]
        assert "Afirmaciones a verificar" in first_prompt
        assert "se reintentará" in str(excinfo.value)

    def test_stage4_cache_hit_with_confirmed_verdict_publishes_normally(
        self, tmp_path: Path
    ) -> None:
        """Control case for the cache-hit test above: when the verifier
        re-checks the cached claim as 'confirmed', a cache-hit article
        publishes normally (verification ran, but did not block)."""
        agent = _pipeline_agent(tmp_path)
        article_id = "fc-cache-hit-ok"

        agent._send_fact_check_prompt = MagicMock(
            side_effect=_batch_verdicts(lambda label: "confirmed")
        )
        agent.process_article(_base_article(id=article_id), override_date="2026-03-02")
        cache_path = agent._get_cache_path(article_id, EditorialStage.ENRICHMENT)
        cached_enrichment = {
            **_VALID_ENRICHMENT_FIELDS,
            "fact_check": [{"label": "Afirmación cacheada", "status": "confirmed"}],
        }
        cache_path.write_text(json.dumps(cached_enrichment), encoding="utf-8")

        agent._generate_enrichment_fields = MagicMock(
            side_effect=AssertionError("Stage 6 must not run again on a cache hit")
        )
        agent._send_fact_check_prompt = MagicMock(
            side_effect=_batch_verdicts(lambda label: "confirmed")
        )

        result = agent.process_article(
            _base_article(id=article_id), override_date="2026-03-02"
        )

        assert "Direct Headline" in result
        fm_marker = "fact_check"
        assert fm_marker in result
        agent._generate_enrichment_fields.assert_not_called()
        # Stage 7 claim batch + Stage 7 body claim audit + post-seal review
        assert agent._send_fact_check_prompt.call_count == 3

    def test_summary_only_content_mode_reaches_verification(
        self, tmp_path: Path
    ) -> None:
        agent = _pipeline_agent(tmp_path)
        captured: list[str] = []

        def _capture(prompt: str, system: str) -> dict:
            captured.append(prompt)
            return _batch_verdicts(lambda label: "confirmed")(prompt, system)

        agent._send_fact_check_prompt = _capture

        agent.process_article(
            _base_article(id="fc-summary", content_mode="summary_only"),
            override_date="2026-03-02",
        )

        assert any("RESUMEN" in p for p in captured)


# ---------------------------------------------------------------------------
# Plan 205: automatic correction after a verifier-disputed claim.
# ---------------------------------------------------------------------------

_CORRECTED_BODY = _LONG_BODY.replace(
    "En conclusión,", "La fuente precisa el dato corregido. En conclusión,"
)
_FIRST_CLAIM = "Primera afirmación verificable"


def _routing_fact_check_stub(
    *, headline_affected: object = False, still_asserted: object = False
):
    """Route the verifier seam by prompt type: the initial verification
    disputes the first claim; after a correction everything is confirmed."""
    state = {"verifications": 0}

    def _stub(prompt: str, system: str) -> dict:
        if "## Borrador completo a auditar" in prompt:
            return {"overall_status": "clean", "material_findings": []}
        if "## Artículo corregido" in prompt:
            return {"still_asserted": still_asserted}
        if "## Titular y entradilla" in prompt:
            return {"headline_affected": headline_affected, "reason": "Motivo"}
        state["verifications"] += 1
        first_round = state["verifications"] == 1
        return _batch_verdicts(
            lambda label: (
                ("disputed", "La fuente dice otra cifra")
                if first_round and label == _FIRST_CLAIM
                else "confirmed"
            )
        )(prompt, system)

    return _stub


class TestAutomaticCorrectionIntegration:
    def _agent(self, tmp_path: Path) -> tuple[EditorAgent, list[str]]:
        agent = _pipeline_agent(tmp_path)
        correction_prompts: list[str] = []

        def _send_prompt(prompt: str, *a, **k) -> str:
            if "## Artículo a corregir" in prompt:
                correction_prompts.append(prompt)
                return _CORRECTED_BODY
            return _LONG_BODY

        agent._send_prompt = _send_prompt
        return agent, correction_prompts

    def test_secondary_error_is_corrected_and_published(self, tmp_path: Path) -> None:
        agent, correction_prompts = self._agent(tmp_path)
        agent._send_fact_check_prompt = MagicMock(
            side_effect=_routing_fact_check_stub()
        )

        result = agent.process_article(
            _base_article(id="fc-fix"), override_date="2026-03-02"
        )

        assert "La fuente precisa el dato corregido." in result
        # The drafter got the disputed claim and the verifier's reason.
        assert len(correction_prompts) == 1
        assert _FIRST_CLAIM in correction_prompts[0]
        assert "La fuente dice otra cifra" in correction_prompts[0]
        # A resume must not recover the uncorrected body.
        cache_s2 = agent._get_cache_path("fc-fix", EditorialStage.EDITORIAL)
        assert "La fuente precisa el dato corregido." in cache_s2.read_text(
            encoding="utf-8"
        )
        # The reason never reaches the frontend contract.
        frontmatter = result.split("---")[1]
        assert "La fuente dice otra cifra" not in frontmatter
        assert "disputed" not in frontmatter
        # Traceability for the operator.
        assert "Correcciones automáticas" in agent.last_review_notes
        assert (
            agent.last_source_support_verdict["corrections"]["decision"] == "corrected"
        )

    def test_headline_contradiction_is_rejected_without_correcting(
        self, tmp_path: Path
    ) -> None:
        agent, correction_prompts = self._agent(tmp_path)
        agent._send_fact_check_prompt = MagicMock(
            side_effect=_routing_fact_check_stub(headline_affected=True)
        )

        with pytest.raises(GeneratedArticleValidationError) as excinfo:
            agent.process_article(
                _base_article(id="fc-headline"), override_date="2026-03-02"
            )

        assert excinfo.value.error_code == "editorial_fact_check_unpublishable"
        assert str(excinfo.value).startswith("No se publica:")
        assert _FIRST_CLAIM in str(excinfo.value)
        assert correction_prompts == []

    def test_claim_still_in_corrected_body_is_never_published(
        self, tmp_path: Path
    ) -> None:
        agent, correction_prompts = self._agent(tmp_path)
        agent._send_fact_check_prompt = MagicMock(
            side_effect=_routing_fact_check_stub(still_asserted=True)
        )

        with pytest.raises(GeneratedArticleValidationError) as excinfo:
            agent.process_article(
                _base_article(id="fc-residual"), override_date="2026-03-02"
            )

        assert excinfo.value.error_code == "editorial_fact_check_unpublishable"
        assert len(correction_prompts) == 2

    def test_malformed_severity_answer_stays_retryable(self, tmp_path: Path) -> None:
        agent, correction_prompts = self._agent(tmp_path)
        agent._send_fact_check_prompt = MagicMock(
            side_effect=_routing_fact_check_stub(headline_affected="no")
        )

        with pytest.raises(GeneratedArticleValidationError) as excinfo:
            agent.process_article(
                _base_article(id="fc-undecided"), override_date="2026-03-02"
            )

        assert excinfo.value.error_code == "editorial_fact_check_disputed"
        assert correction_prompts == []

    def test_correction_failing_technical_review_stays_retryable(
        self, tmp_path: Path
    ) -> None:
        agent, _ = self._agent(tmp_path)
        agent._send_fact_check_prompt = MagicMock(
            side_effect=_routing_fact_check_stub()
        )
        original_critic = agent._critic_pass
        agent._critic_pass = lambda content: (
            (False, "texto truncado", True)
            if "dato corregido" in content
            else original_critic(content)
        )

        with pytest.raises(GeneratedArticleValidationError) as excinfo:
            agent.process_article(
                _base_article(id="fc-technical"), override_date="2026-03-02"
            )

        assert excinfo.value.error_code == "editorial_fact_check_disputed"
        assert "revisión técnica" in str(excinfo.value)

    def test_verifier_reason_is_kept_out_of_claim_dicts(self) -> None:
        agent = EditorAgent("http://example", "model")
        agent._send_fact_check_prompt = MagicMock(
            return_value={"status": "disputed", "reason": "x" * 900}
        )

        result = agent._verify_fact_check_claims(
            [{"label": "A", "status": "needs_review"}], "Fuente.", "T", "full_text"
        )

        assert result == [{"label": "A", "status": "disputed"}]
        assert agent.last_fact_check_reasons == {"A": "x" * 500}


def test_plan_205_prompts_declare_their_output_contract() -> None:
    import yaml

    prompts = yaml.safe_load(
        (Path(__file__).resolve().parents[3] / "config" / "prompts.yaml").read_text(
            encoding="utf-8"
        )
    )
    assert '"reason"' in prompts["fact_check_verification"]["system"]
    assert '"headline_affected"' in prompts["fact_check_severity"]["system"]
    assert '"still_asserted"' in prompts["fact_check_residual"]["system"]
    assert "No añadas hechos" in prompts["fact_check_correction"]["system"]


def test_rejection_keeps_correction_trace_on_agent(tmp_path: Path) -> None:
    agent = _pipeline_agent(tmp_path)
    agent._send_fact_check_prompt = MagicMock(
        side_effect=_routing_fact_check_stub(headline_affected=True)
    )

    with pytest.raises(GeneratedArticleValidationError):
        agent.process_article(_base_article(id="fc-trace"), override_date="2026-03-02")

    corrections = agent.last_source_support_verdict["corrections"]
    assert corrections["decision"] == "unpublishable"
    assert corrections["severity"][0]["headline_affected"] is True


# ---------------------------------------------------------------------------
# Plan 206: full source, one batched call, verdicts matched by id.
# ---------------------------------------------------------------------------

_KEY_SENTENCE = "Only 14 out of 89 zinc designs showed weak catalytic activity."


def _long_source_with_hidden_key_sentence() -> str:
    """~20k chars with the key sentence at ~25%: a stretch that the old
    6,000-char beginning/middle/end sample drops."""
    filler = "The laboratory team described routine background work. "
    head = filler * 90
    tail = filler * 270
    return head + _KEY_SENTENCE + " " + tail


class TestFullSourceBatchVerification:
    def test_key_sentence_outside_old_sample_reaches_the_verifier(self) -> None:
        from news_collector.components.editorial.ai_editor import _sample_for_critic

        source = _long_source_with_hidden_key_sentence()
        # The regression is meaningful: the old sample really dropped it.
        assert _KEY_SENTENCE not in _sample_for_critic(source, max_chars=6000)

        agent = EditorAgent("http://example", "model")
        prompts: list[str] = []

        def _stub(prompt: str, system: str) -> dict:
            prompts.append(prompt)
            return _batch_verdicts(lambda label: "confirmed")(prompt, system)

        agent._send_fact_check_prompt = _stub
        agent._verify_fact_check_claims(
            [{"label": "Solo 14 de 89 diseños", "status": "x"}],
            source,
            "Título",
            "full_text",
        )

        assert len(prompts) == 1
        assert _KEY_SENTENCE in prompts[0]

    def test_source_above_cap_is_held(self) -> None:
        from news_collector.components.editorial import ai_editor

        source = "A" * (ai_editor.FACT_CHECK_SOURCE_MAX_CHARS + 5_000)
        with pytest.raises(GeneratedArticleValidationError):
            ai_editor._source_for_verification(source)
        assert ai_editor._source_for_verification("corta") == "corta"
        assert ai_editor._source_for_verification(None) == ""

    def test_all_claims_go_in_one_call_and_map_back_by_id(self) -> None:
        agent = EditorAgent("http://example", "model")
        agent._send_fact_check_prompt = MagicMock(
            side_effect=_batch_verdicts(
                lambda label: ("disputed", "motivo") if label == "B" else "confirmed"
            )
        )

        result = agent._verify_fact_check_claims(
            [{"label": label, "status": "x"} for label in ("A", "B", "C")],
            "Fuente.",
            "T",
            "full_text",
        )

        assert agent._send_fact_check_prompt.call_count == 1
        assert [c["status"] for c in result] == ["confirmed", "disputed", "confirmed"]
        assert agent.last_fact_check_reasons == {"B": "motivo"}
        assert agent.last_source_support_verdict["claims_checked"] == 3

    def test_claims_beyond_batch_size_use_another_call(self) -> None:
        from news_collector.components.editorial import ai_editor

        count = ai_editor.FACT_CHECK_CLAIMS_PER_CALL + 1
        agent = EditorAgent("http://example", "model")
        agent._send_fact_check_prompt = MagicMock(
            side_effect=_batch_verdicts(
                lambda label: "disputed" if label == f"L{count - 1}" else "confirmed"
            )
        )

        result = agent._verify_fact_check_claims(
            [{"label": f"L{i}", "status": "x"} for i in range(count)],
            "Fuente.",
            "T",
            "full_text",
        )

        assert agent._send_fact_check_prompt.call_count == 2
        assert result[-1] == {"label": f"L{count - 1}", "status": "disputed"}
        assert all(c["status"] == "confirmed" for c in result[:-1])

    @pytest.mark.parametrize(
        ("verdicts", "issue"),
        [
            ([{"id": "c1", "status": "confirmed"}], "Sin veredicto para: c2"),
            (
                [
                    {"id": "c1", "status": "confirmed"},
                    {"id": "c2", "status": "disputed"},
                    {"id": "c2", "status": "confirmed"},
                ],
                "Veredicto duplicado: c2",
            ),
            (
                [
                    {"id": "c1", "status": "confirmed"},
                    {"id": "c9", "status": "disputed"},
                ],
                "Veredicto con id desconocido: c9",
            ),
            (
                [
                    {"id": "c1", "status": "confirmed"},
                    {"id": "c2", "status": "misleading"},
                ],
                "Respuesta de respaldo no reconocida",
            ),
        ],
    )
    def test_unmatched_verdicts_fail_open_to_uncertain(
        self, verdicts: list[dict], issue: str
    ) -> None:
        agent = EditorAgent("http://example", "model")
        agent._send_fact_check_prompt = MagicMock(return_value={"verdicts": verdicts})

        result = agent._verify_fact_check_claims(
            [{"label": "A", "status": "x"}, {"label": "B", "status": "x"}],
            "Fuente.",
            "T",
            "full_text",
        )

        assert result[0] == {"label": "A", "status": "confirmed"}
        assert result[1] == {"label": "B", "status": "uncertain"}
        verdict = agent.last_source_support_verdict
        assert verdict["verification_status"] == "unverified"
        assert issue in verdict["issues"]

    def test_flat_answer_is_only_accepted_for_a_single_claim(self) -> None:
        agent = EditorAgent("http://example", "model")
        agent._send_fact_check_prompt = MagicMock(return_value={"status": "disputed"})

        result = agent._verify_fact_check_claims(
            [{"label": "A", "status": "x"}, {"label": "B", "status": "x"}],
            "Fuente.",
            "T",
            "full_text",
        )

        assert [c["status"] for c in result] == ["uncertain", "uncertain"]

    def test_severity_and_correction_also_get_the_full_source(self) -> None:
        from news_collector.components.editorial.fact_check_correction import (
            DisputedClaim,
        )

        source = _long_source_with_hidden_key_sentence()
        agent = EditorAgent("http://example", "model")
        seen: list[str] = []

        def _capture(prompt: str, *a, **k):
            seen.append(prompt)
            return {"headline_affected": False, "reason": ""}

        agent._send_fact_check_prompt = _capture
        agent._judge_fact_check_severity(
            [DisputedClaim("x", "y")], {"direct": "T"}, source, "full_text"
        )
        agent._send_prompt = lambda prompt, **k: seen.append(prompt) or _LONG_BODY
        agent._critic_pass = lambda content: (True, None, True)
        agent._correct_disputed_claims(
            _LONG_BODY, [DisputedClaim("x", "y")], source, {}
        )

        assert len(seen) == 2
        assert all(_KEY_SENTENCE in prompt for prompt in seen)


# ---------------------------------------------------------------------------
# Plan 265 / Plan 209 / Plan 212 Phase 4: fail-closed verification, body
# claim audit, post-correction hardening, hydration awareness, and routing.
# ---------------------------------------------------------------------------


class TestPlan265FactCheckHardening:
    def test_provider_failure_blocks_publication_as_unverified(
        self, tmp_path: Path
    ) -> None:
        agent = _pipeline_agent(tmp_path)
        agent._send_fact_check_prompt = MagicMock(
            side_effect=ConnectionError("verifier offline")
        )
        with pytest.raises(GeneratedArticleValidationError) as excinfo:
            agent.process_article(
                _base_article(id="fc-unverified-infra"), override_date="2026-03-02"
            )
        assert excinfo.value.error_code == "editorial_fact_check_unverified"

    def test_partial_verdict_response_blocks_publication_as_unverified(
        self, tmp_path: Path
    ) -> None:
        agent = _pipeline_agent(tmp_path)
        agent._send_fact_check_prompt = MagicMock(
            return_value={"verdicts": [{"id": "c1", "status": "confirmed"}]}
        )
        with pytest.raises(GeneratedArticleValidationError) as excinfo:
            agent.process_article(
                _base_article(id="fc-unverified-partial"), override_date="2026-03-02"
            )
        assert excinfo.value.error_code == "editorial_fact_check_unverified"
        assert "Sin veredicto para: c2" in str(excinfo.value)

    def test_body_claim_audit_catches_body_only_contradiction_and_corrects(
        self, tmp_path: Path
    ) -> None:
        agent = _pipeline_agent(tmp_path)
        correction_prompts: list[str] = []

        def _send_prompt(prompt: str, *a, **k) -> str:
            if "## Artículo a corregir" in prompt:
                correction_prompts.append(prompt)
                return _CORRECTED_BODY
            return _LONG_BODY

        agent._send_prompt = _send_prompt
        body_audit_calls = {"n": 0}

        def _stub(prompt: str, system: str) -> dict:
            if "## Borrador completo a auditar" in prompt:
                body_audit_calls["n"] += 1
                if body_audit_calls["n"] == 1:
                    return {
                        "overall_status": "issues_found",
                        "material_findings": [
                            {
                                "category": "species_scope",
                                "field": "body",
                                "claim": "El tratamiento funcionó en pacientes humanos",
                                "source_says": "Solo se evaluó en laboratorio, no en vehículos ni humanos",
                                "evidence_quote": "only been tested under laboratory conditions",
                                "severity": "major",
                            }
                        ],
                    }
                return {"overall_status": "clean", "material_findings": []}
            if "## Artículo corregido" in prompt:
                return {"results": [{"id": "r1", "still_asserted": False}]}
            if "## Titular y entradilla" in prompt:
                return {"headline_affected": False, "reason": "Detalle en el cuerpo"}
            return _batch_verdicts(lambda label: "confirmed")(prompt, system)

        agent._send_fact_check_prompt = _stub
        result = agent.process_article(
            _base_article(id="fc-body-audit-fix"), override_date="2026-03-02"
        )
        assert len(correction_prompts) == 1
        assert "pacientes humanos" in correction_prompts[0]
        assert "La fuente precisa el dato corregido." in result

    def test_post_correction_verify_failure_never_publishes(
        self, tmp_path: Path
    ) -> None:
        agent = _pipeline_agent(tmp_path)

        def _send_prompt(prompt: str, *a, **k) -> str:
            return _CORRECTED_BODY if "## Artículo a corregir" in prompt else _LONG_BODY

        agent._send_prompt = _send_prompt
        calls = {"verify": 0}

        def _stub(prompt: str, system: str) -> dict:
            if "## Borrador completo a auditar" in prompt:
                return {"overall_status": "clean", "material_findings": []}
            if "## Titular y entradilla" in prompt:
                return {"headline_affected": False, "reason": "Secundario"}
            calls["verify"] += 1
            if calls["verify"] == 1:
                return _batch_verdicts(
                    lambda label: (
                        ("disputed", "Cifra incorrecta")
                        if label == _FIRST_CLAIM
                        else "confirmed"
                    )
                )(prompt, system)
            raise TimeoutError("verifier timed out after correction")

        agent._send_fact_check_prompt = _stub
        with pytest.raises(GeneratedArticleValidationError) as excinfo:
            agent.process_article(
                _base_article(id="fc-post-fix-fail"), override_date="2026-03-02"
            )
        assert excinfo.value.error_code == "editorial_fact_check_unverified"

    def test_hydrated_summary_only_article_does_not_mark_prompt_as_summary(
        self, tmp_path: Path
    ) -> None:
        agent = _pipeline_agent(tmp_path)
        prompts_seen: list[str] = []

        def _stub(prompt: str, system: str) -> dict:
            prompts_seen.append(prompt)
            return _batch_verdicts(lambda label: "confirmed")(prompt, system)

        agent._send_fact_check_prompt = _stub
        article = _base_article(
            id="fc-hydrated",
            content_mode="summary_only",
            primary_evidence=[
                {
                    "kind": "source_full_text",
                    "url": "https://example.com/source",
                    "title": "Full paper",
                    "text": _ENGLISH_SOURCE_CONTENT * 8,
                }
            ],
        )
        agent.process_article(article, override_date="2026-03-02")
        assert prompts_seen
        assert all("ES UN RESUMEN" not in p for p in prompts_seen)

    def test_evidence_quote_recorded_internally_never_leaks_to_frontmatter(
        self, tmp_path: Path
    ) -> None:
        agent = _pipeline_agent(tmp_path)

        def _stub(prompt: str, system: str) -> dict:
            if "## Borrador completo a auditar" in prompt:
                return {"overall_status": "clean", "material_findings": []}
            claims = _claims_in(prompt) or []
            return {
                "verdicts": [
                    {
                        "id": c["id"],
                        "status": "confirmed",
                        "reason": "Dato exacto",
                        "evidence_quote": "retained 92 percent of its original capacity",
                    }
                    for c in claims
                ]
            }

        agent._send_fact_check_prompt = _stub
        markdown = agent.process_article(
            _base_article(id="fc-quote-trace"), override_date="2026-03-02"
        )
        frontmatter = markdown.split("---")[1]
        assert "evidence_quote" not in frontmatter
        assert "retained 92 percent" not in frontmatter
        assert "retained 92 percent" in agent.last_review_notes

    def test_large_prompt_skips_groq_when_independent_fallback_exists(self) -> None:
        from news_collector.infrastructure.llm.factory import FallbackProvider

        groq = MagicMock()
        groq.name = "groq"
        groq.model = "openai/gpt-oss-120b"
        gemini = MagicMock()
        gemini.name = "gemini"
        gemini.model = "gemini-4-neon"
        gemini.generate_sync.return_value = '{"status": "confirmed"}'
        gemini._extract_json.return_value = {"status": "confirmed"}

        chain = FallbackProvider([groq, gemini], purpose="fact_check")
        agent = EditorAgent("http://example", "model")
        agent.editor_model = "gemini-4-hydrogen"
        agent.fact_check_provider = chain

        res = agent._send_fact_check_prompt("X" * 16_000, "system")
        assert res == {"status": "confirmed"}
        groq.generate_sync.assert_not_called()
        gemini.generate_sync.assert_called_once()
        assert agent.last_fact_check_provider_info["provider"] == "gemini"
        assert agent.last_fact_check_provider_info["model"] == "gemini-4-neon"
        assert agent.last_fact_check_provider_info["independent_from_drafter"] is True


# ---------------------------------------------------------------------------
# Plan 266: ungrounded Stage-6 strawman panel recovery & cache bypass.
# ---------------------------------------------------------------------------


class TestPlan266PanelGroundingAndCacheBypass:
    def test_strawman_panel_claim_regenerates_enrichment_and_heals_cache(
        self, tmp_path: Path
    ) -> None:
        """Ejecución 300 / 296 end-to-end regression: Stage 6 emits a strawman
        overclaim the draft never makes; independent draft grounding returns
        asserted_in_draft=False; Stage 6 regenerates bypassing cache_s4 with
        avoid_claims feedback, overwrites cache_s4, and publishes cleanly."""
        strawman = (
            "Las secuencias de proteínas compartidas confirman de forma "
            "concluyente la dinámica social de cruce entre Homo erectus y denisovanos"
        )
        faithful = (
            "Una secuencia de proteínas compartida sugiere un posible cruce "
            "entre Homo erectus y denisovanos sin confirmar su dinámica social"
        )
        agent = _pipeline_agent(tmp_path)
        enrichment_calls: list[dict] = []

        def _gen_enrichment(*args, **kwargs):
            avoid = list(kwargs.get("avoid_claims") or ())
            enrichment_calls.append({"avoid": [c.label for c in avoid]})
            label = faithful if avoid else strawman
            return {
                **_VALID_ENRICHMENT_FIELDS,
                "fact_check": [
                    {"label": "Primera afirmación verificable", "status": "confirmed"},
                    {"label": label, "status": "uncertain"},
                ],
            }

        agent._generate_enrichment_fields = _gen_enrichment
        severity_called = {"n": 0}
        correction_called = {"n": 0}

        def _send_prompt(prompt: str, *a, **k) -> str:
            if "## Artículo a corregir" in prompt:
                correction_called["n"] += 1
            return _LONG_BODY

        agent._send_prompt = _send_prompt

        def _verifier(prompt: str, system: str) -> dict:
            if "## Borrador completo a auditar" in prompt:
                return {"overall_status": "clean", "material_findings": []}
            if "## Comprobación de presencia en el borrador actual" in prompt:
                return {
                    "results": [
                        {
                            "id": "g1",
                            "asserted_in_draft": False,
                            "reason": "El borrador aclara que solo sugiere cruce y no lo confirma.",
                        }
                    ]
                }
            if "## Titular y entradilla" in prompt:
                severity_called["n"] += 1
                return {"headline_affected": True, "reason": "should not run"}
            return _batch_verdicts(
                lambda label: (
                    ("disputed", "La fuente solo dice que sugiere cruce.")
                    if label == strawman
                    else "confirmed"
                )
            )(prompt, system)

        agent._send_fact_check_prompt = _verifier

        result = agent.process_article(
            _base_article(id="fc-266-strawman"), override_date="2026-03-02"
        )

        assert "Direct Headline" in result
        assert strawman not in result
        assert faithful in result
        assert severity_called["n"] == 0
        assert correction_called["n"] == 0
        assert len(enrichment_calls) == 2
        assert enrichment_calls[0]["avoid"] == []
        assert enrichment_calls[1]["avoid"] == [strawman]
        # Stage 6 cache on disk was healed with the regenerated enrichment.
        cache_s4 = agent._get_cache_path("fc-266-strawman", EditorialStage.ENRICHMENT)
        cached = json.loads(cache_s4.read_text(encoding="utf-8"))
        assert [c["label"] for c in cached["fact_check"]] == [
            "Primera afirmación verificable",
            faithful,
        ]
        assert (
            agent.last_source_support_verdict["corrections"]["attempts"][0]["mode"]
            == "enrichment_regeneration"
        )

    def test_noop_body_correction_still_bypasses_enrichment_cache(
        self, tmp_path: Path
    ) -> None:
        """Even when _correct_disputed_claims returns the exact same body text
        (unchanged hash), Stage 7b rederivation must bypass cache_s4 instead of
        reloading the poisoned Stage 6 artifact."""
        agent = _pipeline_agent(tmp_path)
        enrichment_calls = {"n": 0}

        def _gen_enrichment(*args, **kwargs):
            enrichment_calls["n"] += 1
            if enrichment_calls["n"] == 1:
                return json.loads(json.dumps(_VALID_ENRICHMENT_FIELDS))
            return {
                **_VALID_ENRICHMENT_FIELDS,
                "fact_check": [
                    {
                        "label": "Afirmación regenerada tras corrección",
                        "status": "confirmed",
                    }
                ],
            }

        agent._generate_enrichment_fields = _gen_enrichment
        # Return the EXACT same body on correction (same SHA-256 hash).
        agent._send_prompt = lambda *a, **k: _LONG_BODY

        def _verifier(prompt: str, system: str) -> dict:
            if "## Borrador completo a auditar" in prompt:
                return {"overall_status": "clean", "material_findings": []}
            if "## Comprobación de presencia en el borrador actual" in prompt:
                return {"results": [{"id": "g1", "asserted_in_draft": True}]}
            if "## Titular y entradilla" in prompt:
                return {"headline_affected": False, "reason": "Secundario"}
            if "## Artículo corregido" in prompt:
                return {"results": [{"id": "r1", "still_asserted": False}]}
            return _batch_verdicts(
                lambda label: (
                    ("disputed", "Dato incorrecto")
                    if label == _FIRST_CLAIM
                    else "confirmed"
                )
            )(prompt, system)

        agent._send_fact_check_prompt = _verifier

        result = agent.process_article(
            _base_article(id="fc-266-cache-bypass"), override_date="2026-03-02"
        )

        assert "Afirmación regenerada tras corrección" in result
        assert enrichment_calls["n"] == 2

    def test_plan_266_prompts_declare_draft_grounding_and_no_inverted_uncertain(
        self,
    ) -> None:
        import yaml

        prompts = yaml.safe_load(
            (Path(__file__).resolve().parents[3] / "config" / "prompts.yaml").read_text(
                encoding="utf-8"
            )
        )
        assert '"asserted_in_draft"' in prompts["fact_check_draft_grounding"]["system"]
        assert '"uncertain"' in prompts["enrichment"]["system"]
        assert "NUNCA inviertas" in prompts["enrichment"]["system"]


# ---------------------------------------------------------------------------
# Plan 268: Run-321 deterministic panel_prune, body-audit reference date,
# and prompt-contract integrity.
# ---------------------------------------------------------------------------


class TestPlan268PanelPruneAndBodyAuditDate:
    def test_run_321_strawman_panel_pruned_heals_cache_and_seals_attestation(
        self, tmp_path: Path
    ) -> None:
        """Ejecución 321 regression: 2 confirmed + 2 Stage-6 strawman claims
        with clean body audit -> deterministic panel_prune without re-running
        Stage 6 or Stage 7, heals cache_s4 on disk, and produces a sealed
        reviewed FactCheckAttestation."""
        from news_collector.editorial.fact_check_policy import (
            evaluate_fact_check_attestation,
        )

        strawman_1 = (
            "La energía oscura se está debilitando con el tiempo de forma comprobada."
        )
        strawman_2 = (
            "La discrepancia observada se debe exclusivamente a un error "
            "instrumental identificado en las mediciones."
        )
        good_1 = "El modelo Lambda-CDM asume una energía oscura constante."
        good_2 = "Los datos combinados alcanzan tres sigma de preferencia."

        agent = _pipeline_agent(tmp_path)
        enrichment_calls = {"n": 0}
        verify_calls = {"n": 0}
        body_audit_prompts: list[str] = []

        def _gen_enrichment(*args, **kwargs):
            enrichment_calls["n"] += 1
            return {
                **_VALID_ENRICHMENT_FIELDS,
                "fact_check": [
                    {"label": good_1, "status": "confirmed"},
                    {"label": good_2, "status": "confirmed"},
                    {"label": strawman_1, "status": "uncertain"},
                    {"label": strawman_2, "status": "uncertain"},
                ],
            }

        agent._generate_enrichment_fields = _gen_enrichment
        agent._send_prompt = lambda *a, **k: _LONG_BODY

        def _verifier(prompt: str, system: str) -> dict:
            if "## Borrador completo a auditar" in prompt:
                body_audit_prompts.append(prompt)
                return {"overall_status": "clean", "material_findings": []}
            if "## Comprobación de presencia en el borrador actual" in prompt:
                return {
                    "results": [
                        {
                            "id": "g1",
                            "asserted_in_draft": False,
                            "reason": "El borrador aclara que tres sigma no confirma.",
                        },
                        {
                            "id": "g2",
                            "asserted_in_draft": False,
                            "reason": "El borrador descarta error instrumental único.",
                        },
                    ]
                }
            verify_calls["n"] += 1
            return _batch_verdicts(
                lambda label: (
                    ("disputed", "La fuente dice lo contrario.")
                    if label in (strawman_1, strawman_2)
                    else "confirmed"
                )
            )(prompt, system)

        agent._send_fact_check_prompt = _verifier

        result = agent.process_article(
            _base_article(id="fc-268-run321"), override_date="2026-12-19"
        )

        assert "Direct Headline" in result
        assert good_1 in result
        assert good_2 in result
        assert strawman_1 not in result
        assert strawman_2 not in result
        # Deterministic prune avoided redundant Stage 6 & Stage 7 LLM calls.
        assert enrichment_calls["n"] == 1
        assert verify_calls["n"] == 1
        # Editorial reference date reached the body-audit verifier prompt.
        assert len(body_audit_prompts) == 2
        assert "## Fecha de referencia editorial" in body_audit_prompts[0]
        assert "2026-12-19" in body_audit_prompts[0]
        # Stage 6 cache on disk was healed with only the surviving verified claims.
        cache_s4 = agent._get_cache_path("fc-268-run321", EditorialStage.ENRICHMENT)
        cached = json.loads(cache_s4.read_text(encoding="utf-8"))
        assert [c["label"] for c in cached["fact_check"]] == [good_1, good_2]
        # Attestation is sealed, reviewed, and passes the fail-closed gate.
        att = agent.last_fact_check_attestation
        assert att["status"] == "reviewed"
        assert att["claims_total"] == 2
        assert att["claims_checked"] == 2
        assert att["disputed_count"] == 0
        decision = evaluate_fact_check_attestation(
            att,
            final_claims=cached["fact_check"],
        )
        assert decision.ok is True
        corrections = agent.last_source_support_verdict["corrections"]
        assert corrections["pruned_panel_claims"] == [strawman_1, strawman_2]
        assert corrections["attempts"][0]["mode"] == "panel_prune"

    def test_plan_268_prompts_enforce_clean_grounding_and_body_audit_rules(
        self,
    ) -> None:
        import yaml

        prompts = yaml.safe_load(
            (Path(__file__).resolve().parents[3] / "config" / "prompts.yaml").read_text(
                encoding="utf-8"
            )
        )
        grounding_sys = prompts["fact_check_draft_grounding"]["system"]
        assert '"asserted_in_draft"' in grounding_sys
        assert "still_asserted" not in grounding_sys

        audit_sys = prompts["fact_check_body_audit"]["system"]
        assert "fecha de referencia editorial" in audit_sys.lower()
        assert "numéricamente equivalentes" in audit_sys.lower()

        enrichment_sys = prompts["enrichment"]["system"]
        assert "tres sigma" in enrichment_sys.lower()

    def test_initial_unverified_body_audit_does_not_short_circuit_via_panel_prune(
        self, tmp_path: Path
    ) -> None:
        """Plan 268 (P1-3): when initial Stage 7 body audit returns unverified
        while Stage 6 emitted >= 2 confirmed + 1 phantom disputed claim, Stage 7b
        must NOT prune immediately; it regenerates and re-audits the body."""
        strawman = "La señal de tres sigma confirma de forma definitiva el hallazgo."
        good_1 = "El modelo estándar asume energía oscura constante."
        good_2 = "Los datos alcanzan tres sigma."

        agent = _pipeline_agent(tmp_path)
        enrichment_calls = {"n": 0}
        body_audit_calls = {"n": 0}
        body_audit_prompts: list[str] = []

        def _gen_enrichment(*args, **kwargs):
            enrichment_calls["n"] += 1
            if enrichment_calls["n"] == 1:
                return {
                    **_VALID_ENRICHMENT_FIELDS,
                    "fact_check": [
                        {"label": good_1, "status": "confirmed"},
                        {"label": good_2, "status": "confirmed"},
                        {"label": strawman, "status": "uncertain"},
                    ],
                }
            return {
                **_VALID_ENRICHMENT_FIELDS,
                "fact_check": [
                    {"label": good_1, "status": "confirmed"},
                    {"label": good_2, "status": "confirmed"},
                ],
            }

        agent._generate_enrichment_fields = _gen_enrichment
        agent._send_prompt = lambda *a, **k: _LONG_BODY

        def _verifier(prompt: str, system: str) -> dict:
            if "## Borrador completo a auditar" in prompt:
                body_audit_calls["n"] += 1
                body_audit_prompts.append(prompt)
                if body_audit_calls["n"] == 1:
                    # First body audit fails transiently (malformed -> unverified).
                    return {"unexpected": "shape"}
                return {"overall_status": "clean", "material_findings": []}
            if "## Comprobación de presencia en el borrador actual" in prompt:
                return {"results": [{"id": "g1", "asserted_in_draft": False}]}
            return _batch_verdicts(
                lambda label: (
                    ("disputed", "No confirmado.") if label == strawman else "confirmed"
                )
            )(prompt, system)

        agent._send_fact_check_prompt = _verifier

        result = agent.process_article(
            _base_article(id="fc-268-unverified-audit"), override_date="2026-12-19"
        )

        assert "Direct Headline" in result
        assert enrichment_calls["n"] == 2
        assert body_audit_calls["n"] == 3
        # Both initial and post-correction body audits received reference_date.
        assert all("2026-12-19" in p for p in body_audit_prompts)
        assert (
            agent.last_source_support_verdict["corrections"]["attempts"][0]["mode"]
            == "enrichment_regeneration"
        )
        assert agent.last_fact_check_attestation["status"] == "reviewed"


def test_long_revision_global_contradiction_and_residual_tail():
    from news_collector.components.editorial.fact_check_correction import (
        DerivedArticle,
        DisputedClaim,
    )

    agent = EditorAgent("http://example", "model")
    body = "Inicio 17. " + "Ensayo. " * 2300 + "Cierre 99."
    article = DerivedArticle(
        body, {"direct": "Titular final"}, {"summary_points": ["Punto revisado"]}
    )
    prompts = []

    def verify(prompt, system):
        prompts.append(prompt)
        if "## Artículo corregido" in prompt:
            return {"still_asserted": "Cierre 99." in prompt}
        if "## Comprobación de presencia" in prompt:
            return {"asserted_in_draft": "Cierre 99." in prompt}
        if "Inicio 17." in prompt and "Cierre 99." in prompt:
            return {
                "overall_status": "issues_found",
                "material_findings": [
                    {"claim": "99", "source_says": "17", "severity": "critical"}
                ],
            }
        return {"overall_status": "clean", "material_findings": []}

    agent._send_fact_check_prompt = verify
    result = agent._audit_body_claims(
        article, "Fuente completa.", content_mode="full_text"
    )
    assert [x.claim for x in result.blocking_findings] == ["99"]
    assert len(prompts) == 3 and "Revisión global" in prompts[-1]
    assert all(
        "Titular final" in p and "Punto revisado" in p and "Fuente completa." in p
        for p in prompts
    )
    claims = [DisputedClaim("99")]
    assert agent._claims_still_asserted_batch(article, claims) == {"99": True}
    assert agent._claims_asserted_in_draft_batch(article, claims) == {"99": True}


def test_post_seal_change_cannot_introduce_an_unreviewed_number(tmp_path):
    agent = _pipeline_agent(tmp_path)
    agent._upsert_source_identity_comment = (
        lambda body, *args: body + " Nuevo dato 887."
    )
    seen = []

    def verify(prompt, system):
        seen.append(prompt)
        if "Nuevo dato 887." in prompt:
            return {
                "overall_status": "issues_found",
                "material_findings": [
                    {"claim": "887", "source_says": "no consta", "severity": "major"}
                ],
            }
        return _batch_verdicts(lambda label: "confirmed")(prompt, system)

    agent._send_fact_check_prompt = verify
    with pytest.raises(GeneratedArticleValidationError, match="revisión global"):
        agent.prepare_article(_base_article(), override_date="2026-03-02")
    assert "Nuevo dato 887." in seen[-1] and "### final_panel" in seen[-1]


def test_local_prompt_reserves_output_and_system_bytes_before_network():
    from news_collector.components.editorial.ai_editor import _budgeted_route
    from news_collector.infrastructure.llm.provider import OllamaProvider

    provider = OllamaProvider(model="local", num_ctx=5124)
    route = _budgeted_route(provider, "Ω", "AB", local_output=4096)
    assert route._prepare_payload("Ω", system="AB")["options"] == {
        "num_ctx": 5124,
        "num_predict": 4096,
    }
    assert "num_predict" not in provider._prepare_payload("Ω")["options"]
    with pytest.raises(GeneratedArticleValidationError):
        _budgeted_route(provider, "Ω", "ABC", local_output=4096)
    with pytest.raises(GeneratedArticleValidationError):
        _budgeted_route(provider, "Ω", "AB", local_output=8192)
