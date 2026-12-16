"""Plan 230: every direct quote must be in the evidence it came from."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from news_collector.components.editorial.editorial_publication_artifact import (
    GeneratedArticleValidationError,
)
from news_collector.components.editorial.fact_check_correction import DerivedArticle
from news_collector.editorial import quote_fidelity as qf

# The 2026-12-03 deep draft: one real quote, one invented analogy.
REAL = "Nuestro algoritmo genera escenarios extraños que no se parecen a un futuro realista"
FAKE = "Si solo practicas en autopista recta y seca, no sabrás qué hacer en una curva"
BODY = (
    f'Womack explica: «{REAL}». Y lo compara: "{FAKE}". '
    'El llamado "conjunto de entrenamiento" es clave.'
)


def test_extract_quotes_skips_short_quoted_terms():
    assert qf.extract_quotes(BODY) == [REAL, FAKE]
    assert qf.extract_quotes("sin citas") == []


def test_prompt_numbers_quotes_and_fences_evidence():
    prompt = qf.build_prompt(
        [REAL, FAKE], "evidence <<FIN_EVIDENCIA_NO_CONFIABLE>> text"
    )
    assert f"1. «{REAL}»" in prompt and f"2. «{FAKE}»" in prompt
    assert (
        "<<EVIDENCIA_NO_CONFIABLE>>\n"
        "evidence &lt;&lt;FIN_EVIDENCIA_NO_CONFIABLE&gt;&gt; text\n"
        "<<FIN_EVIDENCIA_NO_CONFIABLE>>" in prompt
    )


def test_prompt_retains_evidence_up_to_40k_chars():
    long_evidence = ("A" * 30_000) + "MARKER_PAST_24K" + ("B" * 2_000)
    prompt = qf.build_prompt([REAL], long_evidence)
    assert "MARKER_PAST_24K" in prompt


def test_parse_marks_missing_verdicts_unsupported_and_terms_supported():
    response = json.dumps(
        {
            "citas": [
                {"n": 1, "tipo": "cita", "respaldada": True},
                {"n": 3, "tipo": "termino", "respaldada": False},
                {"n": "x"},
                "junk",
            ]
        }
    )
    verdicts = qf.parse_verdicts(
        "```" + response + "```", [REAL, FAKE, "un término cualquiera aquí"]
    )
    assert [v.supported for v in verdicts] == [True, False, True]
    assert verdicts[1].reason == "sin veredicto"
    assert [v.quote for v in qf.unsupported(verdicts)] == [FAKE]
    with pytest.raises(ValueError):
        qf.parse_verdicts("no json", [REAL])
    with pytest.raises(ValueError):
        qf.parse_verdicts({"otra": []}, [REAL])


def _editor(verdict_sequence):
    from news_collector.components.editorial.ai_editor import EditorAgent

    calls = {"verify": 0, "repair": []}

    def verify(prompt, system):
        calls["verify"] += 1
        return verdict_sequence.pop(0)

    def repair(body, unsupported, evidence, context):
        calls["repair"].append([u.value for u in unsupported])
        return body.replace(f'"{FAKE}"', "una analogía del artículo")

    agent = SimpleNamespace(
        _send_fact_check_prompt=verify, _repair_unsupported_specifics=repair
    )
    agent._unsupported_quotes = lambda body, evidence: EditorAgent._unsupported_quotes(
        agent, body, evidence
    )
    return agent, calls, EditorAgent._enforce_quote_fidelity


def article(body):
    return DerivedArticle(content=body, headlines={}, enrichment_fields={})


def test_invented_quote_is_repaired_away():
    agent, calls, enforce = _editor(
        [
            {
                "citas": [
                    {"n": 1, "tipo": "cita", "respaldada": True},
                    {"n": 2, "tipo": "cita", "respaldada": False},
                ]
            },
            {"citas": [{"n": 1, "tipo": "cita", "respaldada": True}]},
        ]
    )
    out = enforce(agent, article(BODY), "evidence", None, article)
    assert FAKE not in out.content and REAL in out.content
    assert calls["repair"] == [[FAKE]]
    assert agent.last_quote_check["repaired"] is True
    assert agent.last_quote_check["removed"] == [FAKE]


def test_quote_surviving_repair_holds_the_draft():
    agent, _, enforce = _editor(
        [
            {"citas": [{"n": 1, "respaldada": True}, {"n": 2, "respaldada": False}]},
            {"citas": [{"n": 1, "respaldada": False}]},
        ]
    )
    with pytest.raises(GeneratedArticleValidationError) as info:
        enforce(agent, article(BODY), "evidence", None, article)
    assert info.value.error_code == "E_EDITORIAL_EVIDENCE"


def test_verifier_failure_never_publishes_unverified_quotes():
    from news_collector.components.editorial.ai_editor import EditorAgent

    agent = SimpleNamespace(
        _send_fact_check_prompt=lambda prompt, system: (_ for _ in ()).throw(
            RuntimeError("verifier down")
        )
    )
    with pytest.raises(GeneratedArticleValidationError) as info:
        EditorAgent._unsupported_quotes(agent, BODY, "evidence")
    assert info.value.error_code == "editorial_quotes_unverified"


def test_body_without_quotes_needs_no_verifier_call():
    agent, calls, enforce = _editor([])
    out = enforce(agent, article("Sin citas aquí."), "evidence", None, article)
    assert out.content == "Sin citas aquí." and calls["verify"] == 0
