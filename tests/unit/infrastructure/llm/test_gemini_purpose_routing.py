"""Plan 231: per-purpose Gemini 4 / 3.8 Flash routing and EditorAgent stage split."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from noticiencias.config_manager import load_config
from noticiencias.config_schema import Config, GeminiPurposeProfile
from pydantic import ValidationError

from news_collector.components.editorial.ai_editor import EditorAgent
from news_collector.infrastructure.llm.attempts import provider_name
from news_collector.infrastructure.llm.factory import FallbackProvider, get_provider
from news_collector.infrastructure.llm.gemini_provider import GeminiProvider


def test_gemini_purpose_profile_validates_thinking_level():
    profile = GeminiPurposeProfile(
        model="gemini-4-neon", thinking_level="medium", max_tokens=4096
    )
    assert profile.thinking_level == "MEDIUM"

    with pytest.raises(ValidationError):
        GeminiPurposeProfile(model="gemini-4-neon", thinking_level="invalid")


def test_get_provider_resolves_per_purpose_gemini_model_and_thinking_level():
    cfg = Config.model_validate(
        {
            "gemini": {
                "api_key": "test-key",
                "model": "gemini-4-hydrogen",
                "thinking_level": "LOW",
                "max_tokens": 16384,
                "purposes": {
                    "editorial_critic": {
                        "model": "gemini-4-neon",
                        "thinking_level": "MEDIUM",
                        "max_tokens": 4096,
                    },
                    "headlines": {
                        "model": "gemini-3.8-flash",
                        "thinking_level": "LOW",
                        "max_tokens": 2048,
                    },
                },
            }
        }
    )
    cfg.nvidia.api_key = None

    critic_chain = get_provider(
        purpose="editorial_critic", model="qwen3.6:35b", config=cfg
    )
    assert isinstance(critic_chain, FallbackProvider)
    gemini_critic = critic_chain.providers[0]
    assert isinstance(gemini_critic, GeminiProvider)
    assert gemini_critic.model == "gemini-4-neon"
    assert gemini_critic.thinking_level == "MEDIUM"
    assert gemini_critic.max_tokens == 4096

    headlines_chain = get_provider(purpose="headlines", config=cfg)
    gemini_headlines = headlines_chain.providers[0]
    assert isinstance(gemini_headlines, GeminiProvider)
    assert gemini_headlines.model == "gemini-3.8-flash"
    assert gemini_headlines.thinking_level == "LOW"
    assert gemini_headlines.max_tokens == 2048


def test_shipped_config_implements_plan_231_gemini_and_groq_routing():
    cfg = load_config(Path(__file__).resolve().parents[4] / "config.toml")
    assert cfg.gemini.model == "gemini-4-hydrogen"
    assert cfg.gemini.thinking_level == "LOW"
    assert cfg.gemini.purposes["prescoring"].model == "gemini-3.8-flash"
    assert cfg.gemini.purposes["scoring"].model == "gemini-3.8-flash"
    assert cfg.gemini.purposes["translation"].model == "gemini-4-hydrogen"
    assert cfg.gemini.purposes["editing"].model == "gemini-4-hydrogen"
    assert cfg.gemini.purposes["editorial_critic"].model == "gemini-4-neon"
    assert cfg.gemini.purposes["headlines"].model == "gemini-3.8-flash"
    assert cfg.gemini.purposes["enrichment"].model == "gemini-3.8-flash"
    assert cfg.gemini.purposes["fact_check"].model == "gemini-4-neon"
    assert cfg.gemini.purposes["fact_check"].thinking_level == "MEDIUM"

    assert cfg.llm.purpose_chains["fact_check"][0] == "groq"
    assert cfg.llm.purpose_chains["scoring"][0] == "groq"
    assert cfg.llm.purpose_chains["editing"][0] == "gemini"
    assert cfg.llm.purpose_chains["editorial_critic"][0] == "gemini"


def test_editor_agent_routes_stages_and_respects_provider_override(
    monkeypatch, tmp_path
):
    cfg = load_config(Path(__file__).resolve().parents[4] / "config.toml")
    cfg.gemini.api_key = "test-gemini-key"
    cfg.nvidia.api_key = None
    cfg.paths.data_dir = tmp_path

    agent = EditorAgent(
        api_url="http://localhost:11434/api/generate", model="qwen3.6:35b", config=cfg
    )
    assert agent.translator_model == "gemini-4-hydrogen"
    assert agent.editor_model == "gemini-4-hydrogen"
    assert agent.headlines_model == "gemini-3.8-flash"
    assert agent.enrichment_model == "gemini-3.8-flash"
    assert provider_name(agent.editorial_critic_provider.providers[0]) == "gemini"
    assert agent.editorial_critic_provider.providers[0].model == "gemini-4-neon"

    # External replacement of `agent.provider` in tests overrides every stage.
    calls: list[tuple[str, str]] = []
    override = SimpleNamespace(
        model="fake-override",
        generate_sync=lambda prompt, system=None, stream=False, model=None: (
            calls.append((prompt, str(model))) or iter(["ok"])
        ),
    )
    agent.provider = override
    assert agent._provider_for_stage("headlines_provider") is override
    assert agent._send_stage_prompt("headlines_provider", "hola") == "ok"
    assert calls == [("hola", "fake-override")]
