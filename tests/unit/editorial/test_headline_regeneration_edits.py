"""Plan 240: headline regeneration edits the rejected payload; preprints are declared.

Run 237 (2026-12-06) exhausted three attempts because each regeneration
rewrote every field from scratch: attempt 1 fixed `direct`, attempt 2 broke
`question`, attempt 3 dropped the preprint caveat from `excerpt`.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

from news_collector.components.editorial.ai_editor import _publication_status_note
from tests.unit.editorial.test_ai_editor_coverage import _bare_agent, _json_parser

REJECTED = {
    "direct": "Rastrean 244.000 péptidos para detectar a tiempo la fiebre del valle",
    "question": "¿Pueden 244.000 proteínas anticipar la fiebre del valle?",
    "excerpt": "Un preprint propone un cribado temprano de la fiebre del valle.",
}


def _agent_returning(payload):
    agent = _bare_agent()
    agent.provider._extract_json = _json_parser()
    agent._send_prompt = MagicMock(return_value=json.dumps(payload))
    return agent


def test_regeneration_prompt_carries_the_rejected_payload_to_edit():
    fixed = {**REJECTED, "question": "¿Pueden 244.000 péptidos anticipar la fiebre?"}
    agent = _agent_returning({**fixed, "benefit": "b", "tags": ["fiebre del valle"]})

    agent._generate_headlines(
        "contenido",
        regenerate_instruction="corrige solo question",
        rejected_headlines=REJECTED,
    )

    prompt = agent._send_prompt.call_args.args[0]
    assert "TITULARES_RECHAZADOS_NO_CONFIABLES" in prompt
    assert REJECTED["excerpt"] in prompt
    assert "cambiando SOLO lo que pide la instrucción" in prompt


def test_first_attempt_prompt_has_no_rejected_block():
    agent = _agent_returning({**REJECTED, "benefit": "b", "tags": ["x"]})

    agent._generate_headlines("contenido")

    assert "TITULARES_RECHAZADOS" not in agent._send_prompt.call_args.args[0]


def test_orchestrator_passes_each_rejected_payload_to_the_next_attempt():
    agent = _bare_agent()
    first, second = {"direct": "A"}, {"direct": "B"}
    agent._generate_headlines = MagicMock(side_effect=[first, second])
    agent._headline_critic_pass = MagicMock(
        side_effect=[(False, "corrige direct"), (True, None)]
    )

    assert agent._generate_headlines_with_critic("cuerpo") == second

    regeneration = agent._generate_headlines.call_args_list[1]
    assert regeneration.kwargs["rejected_headlines"] == first
    assert regeneration.kwargs["regenerate_instruction"] == "corrige direct"


def test_preprint_metadata_becomes_a_verified_publication_note():
    note = _publication_status_note({"is_preprint": True})

    assert "Preprint" in note
    assert "sin revisión por pares" in note


def test_no_note_for_peer_reviewed_or_plain_text_inputs():
    assert _publication_status_note({"is_preprint": False}) == ""
    assert _publication_status_note("texto plano") == ""
