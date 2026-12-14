"""Plan 264 regression tests — Wave 4 editorial & pipeline leap."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from news_collector.config.sources import (
    ALL_SOURCES,
    collect_source_strategy_audit,
    validate_source_catalog,
)
from news_collector.logic.workflows.image_handler import (
    REMOTE_IMAGE_ALLOWLIST as _SHIPPED_ALLOWLIST,
)
from news_collector.storage.database import DatabaseManager
from news_collector.storage.models import Article, WebhookReceipt
from news_collector.storage.webhook_receipt_repository import WebhookReceiptRepository


def test_source_catalog_includes_rebalanced_spanish_and_climate_sources():
    assert validate_source_catalog(ALL_SOURCES) == []
    assert collect_source_strategy_audit(ALL_SOURCES) == {}

    expected_ids = {
        "agencia_sinc",
        "csic_noticias",
        "the_conversation_es",
        "nasa_ciencia_es",
        "conicet_noticias",
        "unam_ciencia",
        "eso_noticias_es",
        "mongabay_es",
        "carbon_brief",
        "noaa_climate",
        "esa_science",
        "plos_biology",
        "agencia_fapesp",
    }
    assert expected_ids.issubset(set(ALL_SOURCES))
    es_sources = [
        sid for sid, cfg in ALL_SOURCES.items() if cfg.get("language") == "es"
    ]
    assert len(es_sources) >= 8


def test_basic_scorer_scores_spanish_science_articles_without_english_penalty():
    from news_collector.scoring.basic_scorer import BasicScorer

    scorer = BasicScorer()

    es_title_score = scorer._evaluate_title_quality(
        "Un nuevo estudio de la Universidad Nacional revela un hallazgo en 120 pacientes"
    )
    en_title_score = scorer._evaluate_title_quality(
        "A new University study reveals a discovery in 120 patients"
    )
    assert es_title_score >= 0.8
    assert abs(es_title_score - en_title_score) <= 0.15

    es_clickbait = scorer._evaluate_title_quality(
        "No podrás creer este milagro secreto que los médicos odian"
    )
    assert es_clickbait < 0.3

    es_text = scorer._evaluate_text_quality(
        "El experimento analizó la proteína y la célula en un organismo con metodología estadística significativa y correlación en el tratamiento."
    )
    assert es_text >= 0.8

    es_article = SimpleNamespace(
        title="Primer avance sin precedentes sobre cambio climático y biodiversidad en Marte",
        summary="Investigación con telescopio webb sobre energía renovable y carbono.",
    )
    assert scorer._evaluate_trending_topics(es_article) >= 0.9
    assert scorer._evaluate_wow_factor(es_article) >= 0.9


def test_gemini_imagen_tool_uses_header_key_and_writes_png(tmp_path: Path, monkeypatch):
    from news_collector.logic.workflows import image_autogen
    from news_collector.logic.workflows.image_autogen import GeminiImagenTool

    png_bytes = b"\x89PNG\r\n\x1a\nfake-imagen-payload"
    captured: dict = {}

    class _Resp:
        status_code = 200
        text = "ok"

        def json(self):
            return {
                "predictions": [
                    {"bytesBase64Encoded": base64.b64encode(png_bytes).decode("ascii")}
                ]
            }

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["url"] = url
        captured["headers"] = headers
        captured["json"] = json
        captured["timeout"] = timeout
        return _Resp()

    monkeypatch.setattr(image_autogen.requests, "post", fake_post)

    tool = GeminiImagenTool(
        api_key="test-key-value", model="imagen-3.0-generate-002", timeout_seconds=45
    )
    result = tool.generate("Scientific illustration", ["No text"], tmp_path)

    assert result.content == png_bytes
    assert result.filename == "hero.png"
    assert result.passed_review is True
    assert (tmp_path / "hero.png").read_bytes() == png_bytes
    assert "test-key-value" not in captured["url"]
    assert captured["headers"]["x-goog-api-key"] == "test-key-value"
    assert captured["json"]["parameters"]["aspectRatio"] == "16:9"


def test_gemini_native_image_model_uses_generate_content_and_matches_mime(
    tmp_path: Path, monkeypatch
):
    from news_collector.logic.workflows import image_autogen
    from news_collector.logic.workflows.image_autogen import (
        GeminiImagenTool,
        _extract_gemini_image_b64,
    )

    jpg_bytes = b"\xff\xd8\xff\xe0fake-jpeg-payload"
    captured: dict = {}

    class _Resp:
        status_code = 200
        text = "ok"

        def json(self):
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": "Generated illustration"},
                                {
                                    "inlineData": {
                                        "mimeType": "image/jpeg",
                                        "data": base64.b64encode(jpg_bytes).decode(
                                            "ascii"
                                        ),
                                    }
                                },
                            ]
                        }
                    }
                ]
            }

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["url"] = url
        captured["headers"] = headers
        captured["json"] = json
        return _Resp()

    monkeypatch.setattr(image_autogen.requests, "post", fake_post)

    tool = GeminiImagenTool(
        api_key="test-key-value", model="gemini-3.1-flash-image", timeout_seconds=45
    )
    result = tool.generate("Coral reef illustration", ["No text"], tmp_path)

    assert result.content == jpg_bytes
    assert result.filename == "hero.jpg"
    assert (tmp_path / "hero.jpg").read_bytes() == jpg_bytes
    assert captured["url"].endswith("/gemini-3.1-flash-image:generateContent")
    assert captured["headers"]["x-goog-api-key"] == "test-key-value"
    assert captured["json"]["generationConfig"]["responseModalities"] == ["IMAGE"]
    assert captured["json"]["generationConfig"]["imageConfig"]["aspectRatio"] == "16:9"

    with pytest.raises(RuntimeError):
        _extract_gemini_image_b64([], is_imagen_predict=False)
    with pytest.raises(RuntimeError):
        _extract_gemini_image_b64({"candidates": []}, is_imagen_predict=False)
    with pytest.raises(RuntimeError):
        _extract_gemini_image_b64(
            {"candidates": [{"content": {"parts": [{"text": "no image"}]}}]},
            is_imagen_predict=False,
        )
    with pytest.raises(RuntimeError):
        _extract_gemini_image_b64({"predictions": []}, is_imagen_predict=True)
    with pytest.raises(RuntimeError):
        _extract_gemini_image_b64(
            {"predictions": [{"bytesBase64Encoded": ""}]}, is_imagen_predict=True
        )


def test_gemini_imagen_tool_raises_environment_error_on_missing_key_or_429(
    tmp_path: Path, monkeypatch
):
    from news_collector.logic.workflows import image_autogen
    from news_collector.logic.workflows.image_autogen import (
        GeminiImagenTool,
        ImageEnvironmentError,
    )

    unconfigured = GeminiImagenTool(api_key="")
    with pytest.raises(ImageEnvironmentError):
        unconfigured.generate("prompt", [], tmp_path)

    class _RateLimited:
        status_code = 429
        text = "quota exceeded"

    monkeypatch.setattr(image_autogen.requests, "post", lambda *a, **k: _RateLimited())
    tool = GeminiImagenTool(api_key="test-key-value")
    with pytest.raises(ImageEnvironmentError):
        tool.generate("prompt", [], tmp_path)


def test_build_image_tool_selects_configured_backend():
    from news_collector.logic.workflows.image_autogen import (
        CodexImageTool,
        GeminiImagenTool,
        build_image_tool,
    )

    codex_tool = build_image_tool(
        SimpleNamespace(backend="codex", codex_bin="codex", timeout_seconds=300)
    )
    assert isinstance(codex_tool, CodexImageTool)

    imagen_tool = build_image_tool(
        SimpleNamespace(
            backend="gemini_imagen",
            imagen_model="imagen-3.0-generate-002",
            timeout_seconds=120,
        ),
        gemini_api_key="test-key-value",
    )
    assert isinstance(imagen_tool, GeminiImagenTool)
    assert imagen_tool.tool_name == "gemini-imagen:imagen-3.0-generate-002"


def test_remote_image_allowlist_permits_registered_open_agencies_only():
    assert "images-assets.nasa.gov" in _SHIPPED_ALLOWLIST
    assert "cdn.eso.org" in _SHIPPED_ALLOWLIST
    assert "www.noaa.gov" in _SHIPPED_ALLOWLIST
    assert "www.wired.com" not in _SHIPPED_ALLOWLIST
    assert "www.nature.com" not in _SHIPPED_ALLOWLIST


def test_load_article_from_db_bypasses_top50_export_bridge():
    from news_collector.logic.workflows.publication_pipeline import (
        _load_article_from_db,
    )

    now = datetime.now(timezone.utc)
    article = Article(
        id=999,
        title="Investigación directa desde SQLite sin export JSON",
        url="https://www.agenciasinc.es/noticias/ejemplo-999",
        summary="Resumen sustantivo del estudio científico desde la base de datos.",
        content="Contenido completo del artículo científico almacenado en SQLite." * 10,
        source_id="agencia_sinc",
        source_name="Agencia SINC",
        category="multidisciplinary",
        published_date=now,
        collected_date=now,
        article_metadata={"image_url": "https://images-assets.nasa.gov/hero.jpg"},
    )
    db = MagicMock()
    db.get_article_by_id.return_value = article

    loaded = _load_article_from_db(db, "999")
    assert len(loaded) == 1
    assert loaded[0]["id"] == 999
    assert loaded[0]["source_id"] == "agencia_sinc"
    assert loaded[0]["url"] == "https://www.agenciasinc.es/noticias/ejemplo-999"


def test_cognitive_scorer_batches_sqlite_cache_reads_and_writes(
    tmp_path: Path, monkeypatch
):
    from news_collector.scoring import cognitive_scorer as mod
    from news_collector.scoring.cognitive_scorer import CognitiveScorer

    db_file = tmp_path / "cognitive_cache.db"
    monkeypatch.setattr(mod, "_cache_db_path", lambda: db_file)

    fake_llm = SimpleNamespace(
        providers=[object(), object()],
        check_health=lambda timeout_seconds=2.0: (True, "ok"),
    )
    scorer = CognitiveScorer(llm_client=fake_llm)

    entries = [
        ("k1", {"score": 0.85, "details": {"novelty": 9}, "reasoning": "Strong"}),
        ("k2", {"score": 0.65, "details": {"novelty": 6}, "reasoning": "Solid"}),
    ]
    scorer._save_batch_to_cache(entries)

    hits = scorer._get_batch_from_cache(["k1", "k2", "missing"])
    assert set(hits.keys()) == {"k1", "k2"}
    assert hits["k1"]["score"] == 0.85
    assert hits["k1"]["reasoning"].endswith("(Cached)")
    assert hits["k2"]["details"] == {"novelty": 6}


def test_webhook_receipt_prune_processed_before_keeps_unprocessed_rows(tmp_path: Path):
    db_path = tmp_path / "receipts.db"
    db = DatabaseManager({"type": "sqlite", "path": db_path})
    repo = WebhookReceiptRepository(db)

    old_time = datetime.now(timezone.utc) - timedelta(days=45)
    recent_time = datetime.now(timezone.utc) - timedelta(days=2)
    cutoff = datetime.now(timezone.utc) - timedelta(days=30)

    repo.record_receipt(delivery_key="old-processed", event_type="deploy", payload={})
    repo.mark_processed("old-processed", result={"ok": True})
    repo.record_receipt(delivery_key="recent-ok", event_type="deploy", payload={})
    repo.mark_processed("recent-ok", result={"ok": True})
    repo.record_receipt(delivery_key="old-failed", event_type="deploy", payload={})
    repo.mark_failed("old-failed", error="boom")
    repo.record_receipt(delivery_key="old-received", event_type="deploy", payload={})

    with db.get_session() as session:
        session.query(WebhookReceipt).filter(
            WebhookReceipt.delivery_key == "old-processed"
        ).update({"processed_at": old_time})
        session.query(WebhookReceipt).filter(
            WebhookReceipt.delivery_key == "recent-ok"
        ).update({"processed_at": recent_time})
        session.query(WebhookReceipt).filter(
            WebhookReceipt.delivery_key == "old-failed"
        ).update({"processed_at": old_time})

    deleted = repo.prune_processed_before(cutoff)
    assert deleted == 1
    assert repo.get_receipt("old-processed") is None
    assert repo.get_receipt("recent-ok") is not None
    assert repo.get_receipt("old-failed") is not None
    assert repo.get_receipt("old-received") is not None
    db.close()


def test_auditor_requests_explicit_auditor_purpose(tmp_path: Path, monkeypatch):
    from news_collector.components.editorial import auditor as auditor_mod

    captured: dict = {}

    def fake_get_provider(**kwargs):
        captured.update(kwargs)
        return MagicMock()

    monkeypatch.setattr(auditor_mod, "get_provider", fake_get_provider)
    cfg = SimpleNamespace(
        paths=SimpleNamespace(data_dir=str(tmp_path)),
        ollama=SimpleNamespace(
            api_url="http://localhost:11434",
            auditor_model="llama3",
            model="llama3",
        ),
        editorial_auditor=SimpleNamespace(
            enabled=True,
            sampling_rate=0.2,
            blocking=False,
            timeout_seconds=15,
            max_retries=1,
            health_timeout_seconds=2,
        ),
    )

    auditor_mod.EditorialAuditor(cfg)
    assert captured.get("purpose") == "auditor"


def test_lazy_package_exports_dir_and_missing_attr():
    import news_collector
    import news_collector.utils as nc_utils

    assert "get_logger" in dir(nc_utils)
    assert callable(nc_utils.get_logger)
    with pytest.raises(AttributeError):
        getattr(nc_utils, "nonexistent_export_symbol")

    assert "BasicScorer" in dir(news_collector)
    assert news_collector.BasicScorer is not None
    with pytest.raises(AttributeError):
        getattr(news_collector, "nonexistent_export_symbol")
