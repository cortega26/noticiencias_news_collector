"""Plan 267: Editorial publication date (UTC) as canonical date.

Verifies the end-to-end invariant across storage, workflow, identity,
editorial input, source grounding, and prompts using real SQLite storage and
explicit frozen clocks (no dependence on wall-clock "today").
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import time_machine
import yaml

from news_collector.components.editorial.ai_editor import EditorAgent
from news_collector.components.editorial.editorial_input import EditorialInput
from news_collector.components.editorial.editorial_publication_artifact import (
    PublicationArtifactHooks,
    PublicationArtifactInput,
    prepare_editorial_draft,
)
from news_collector.editorial.fact_check_policy import build_fact_check_attestation
from news_collector.logic.workflows.publication_run_workflow import (
    PublicationRunWorkflow,
)
from news_collector.logic.workflows.refinery_engine import RefineryEngine
from news_collector.logic.workflows.refinery_run_state import _PublicationRun
from news_collector.storage.database import DatabaseManager
from news_collector.storage.models import Article, WorkflowRun
from news_collector.storage.publication_checkpoint_repository import (
    PublicationCheckpointRepository,
)


def _db(tmp_path: Path) -> DatabaseManager:
    return DatabaseManager({"type": "sqlite", "path": tmp_path / "plan267.db"})


def _minimal_config(tmp_path: Path) -> SimpleNamespace:
    return SimpleNamespace(
        app=SimpleNamespace(
            editorial_mode="standard", policy_integrity_mode="disabled"
        ),
        paths=SimpleNamespace(data_dir=str(tmp_path / "data")),
        github=SimpleNamespace(
            target_repo_url="https://example.invalid/repo.git",
            user_name="Bot",
            user_email="bot@example.invalid",
            token="",
        ),
        ollama=SimpleNamespace(api_url="http://localhost:11434"),
    )


# ---------------------------------------------------------------------------
# Durable UTC publication_date on WorkflowRun & CheckpointRepository
# ---------------------------------------------------------------------------


def test_enqueue_persists_utc_publication_date_even_across_local_midnight(
    tmp_path: Path,
) -> None:
    db = _db(tmp_path)
    wf = PublicationRunWorkflow(db)
    repo = PublicationCheckpointRepository(db)

    # 2026-12-16 22:30 UTC-3 == 2026-12-17 01:30 UTC
    late_local = datetime(2026, 12, 16, 22, 30, tzinfo=timezone(timedelta(hours=-3)))
    with time_machine.travel(late_local, tick=False):
        run_id, active_id = wf._enqueue({"article_id": 42})

    assert active_id == 0
    assert run_id is not None
    # Reading it days later still returns the persisted UTC date.
    with time_machine.travel(datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)):
        assert repo.get_publication_date(run_id) == date(2026, 12, 17)


def test_standalone_persists_utc_publication_date_and_survives_next_day(
    tmp_path: Path,
) -> None:
    db = _db(tmp_path)
    repo = PublicationCheckpointRepository(db)

    with time_machine.travel(
        datetime(2026, 12, 16, 14, 0, tzinfo=timezone.utc), tick=False
    ):
        run_id = repo.standalone(["101"])

    with time_machine.travel(
        datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc), tick=False
    ):
        assert repo.get_publication_date(run_id) == date(2026, 12, 16)


def test_get_publication_date_legacy_fallback_missing_and_corrupted(
    tmp_path: Path,
) -> None:
    db = _db(tmp_path)
    repo = PublicationCheckpointRepository(db)

    assert repo.get_publication_date(999999) is None

    with db.get_session() as session:
        legacy_row = WorkflowRun(
            run_type="publication",
            status="waiting_for_image",
            started_at=datetime(2026, 11, 20, 18, 0, tzinfo=timezone.utc),
            run_metadata={"article_id": 7},
        )
        corrupted_rows = [
            WorkflowRun(
                run_type="publication",
                status="failed",
                started_at=datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc),
                run_metadata={"article_id": 8, "publication_date": bad},
            )
            for bad in ("not-an-iso-date", "", "   ", None, 20261216)
        ]
        session.add_all([legacy_row, *corrupted_rows])
        session.flush()
        legacy_id = int(legacy_row.id)
        corrupted_ids = [int(r.id) for r in corrupted_rows]

    assert repo.get_publication_date(legacy_id) == date(2026, 11, 20)
    for cid in corrupted_ids:
        with pytest.raises(ValueError):
            repo.get_publication_date(cid)

    # Aware non-UTC started_at converts to UTC date on legacy rows without publication_date.
    fake_session = MagicMock()
    fake_session.__enter__.return_value = fake_session
    fake_session.get.return_value = SimpleNamespace(
        run_metadata={"article_id": 9},
        started_at=datetime(2026, 12, 16, 22, 30, tzinfo=timezone(timedelta(hours=-3))),
    )
    aware_repo = PublicationCheckpointRepository(
        SimpleNamespace(get_session=lambda: fake_session)  # type: ignore[arg-type]
    )
    assert aware_repo.get_publication_date(9) == date(2026, 12, 17)


# ---------------------------------------------------------------------------
# RefineryEngine wiring: uses persisted publication_date, preserves locked slug
# ---------------------------------------------------------------------------


def test_refinery_engine_uses_checkpoint_publication_date_and_locks_across_days(
    tmp_path: Path,
) -> None:
    db = _db(tmp_path)
    with db.get_session() as session:
        row = Article(
            url="https://example.org/quarry-flood",
            title="Quarry flood control in Indiana",
            source_id="the_conversation",
            source_name="The Conversation",
            published_date=datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc),
            collected_date=datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc),
        )
        session.add(row)
        session.flush()
        article_id = str(row.id)

    repo = PublicationCheckpointRepository(db)
    with time_machine.travel(
        datetime(2026, 12, 16, 15, 0, tzinfo=timezone.utc), tick=False
    ):
        run_id = repo.standalone([article_id])

    engine = RefineryEngine(
        db_manager=db,
        git_handler=MagicMock(),
        editor_agent=MagicMock(),
        config=_minimal_config(tmp_path),
        checkpoint_run_id=run_id,
        checkpoint_repository=repo,
    )
    posts_dir = tmp_path / "posts"
    posts_dir.mkdir()
    article = {
        "id": article_id,
        "title": "Quarry flood control in Indiana",
        "published_date": "2026-11-30",
        "collected_date": "2026-12-01",
    }

    try:
        # Blank explicit publication_date falls through to checkpoint_repository.
        engine.publication_date = "   "
        run = _PublicationRun(engine, article_id)
        identity = engine._resolve_identity(article_id, article, posts_dir, run)
        assert identity.is_new is True
        assert identity.canonical_date == "2026-12-16"
        assert identity.final_slug.startswith("2026-12-16-")
        assert run.stages[-1].name == "identity_resolved"
        assert run.stages[-1].details["publication_date"] == "2026-12-16"

        # Lock canonical_slug in DB (simulating post-gate persistence before image wait).
        assert engine.identity_resolver.register_slug(article_id, identity.final_slug)

        # Days later, even under a newer publication_date, P1 DB lock wins identically.
        with time_machine.travel(
            datetime(2026, 12, 20, 15, 0, tzinfo=timezone.utc), tick=False
        ):
            later_engine = RefineryEngine(
                db_manager=db,
                git_handler=MagicMock(),
                editor_agent=MagicMock(),
                config=_minimal_config(tmp_path),
                publication_date=date(2026, 12, 20),
            )
            try:
                later_run = _PublicationRun(later_engine, article_id)
                locked = later_engine._resolve_identity(
                    article_id, article, posts_dir, later_run
                )
                assert locked.is_new is False
                assert locked.canonical_date == "2026-12-16"
                assert locked.final_slug == identity.final_slug
                assert later_run.stages[-1].details["publication_date"] == "2026-12-20"
            finally:
                later_engine.close()
    finally:
        engine.close()


# ---------------------------------------------------------------------------
# EditorialInput, context formatting, source_date preservation, and prompts
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw_date", "expected"),
    [
        ("2026-11-30", "2026-11-30"),
        ("2026-11-30T14:25:00Z", "2026-11-30"),
        ("2026-11-30 14:25:00+00:00", "2026-11-30"),
        ("2026-12-17T02:00:00+09:00", "2026-12-16"),
        (
            datetime(2026, 12, 17, 2, 0, tzinfo=timezone(timedelta(hours=9))),
            "2026-12-16",
        ),
        (datetime(2026, 11, 30, 14, 25, tzinfo=timezone.utc), "2026-11-30"),
        (date(2026, 11, 30), "2026-11-30"),
        (None, None),
        ("", None),
        ("not-a-date", None),
    ],
)
def test_editorial_input_extracts_source_published_date(
    raw_date: object, expected: str | None
) -> None:
    editorial = EditorialInput.from_raw(
        {
            "id": "10",
            "title": "Study",
            "content": "Body",
            "published_date": raw_date,
        }
    )
    assert editorial.source_published_date == expected
    assert EditorialInput.from_raw("plain text").source_published_date is None


def test_editor_context_block_surfaces_both_publication_and_source_dates() -> None:
    block = EditorAgent._format_editor_context_block(
        {
            "title": "Original study",
            "source_name": "The Conversation",
            "publication_date": "2026-12-16",
            "source_published_date": "2026-11-30",
        }
    )
    assert "Fecha de publicación en Noticiencias:** 2026-12-16" in block
    assert "Fecha de publicación de la fuente original:** 2026-11-30" in block


def test_prepare_editorial_draft_uses_noticiencias_date_and_preserves_source_date() -> (
    None
):
    source_url = "https://theconversation.com/quarry-flood-indiana-296126"
    body = (
        "En noviembre de 2026, investigadores documentaron cómo una cantera de "
        "Indiana absorbió parte del caudal de una crecida tras invertir el curso "
        "de un arroyo cercano.\n\n"
        "## Qué se observó en el terreno\n\n"
        "Los registros estatales confirmaron la entrada de agua y la erosión "
        "junto al puente, sin cuantificar todavía cuántos daños se evitaron "
        "río abajo."
    )
    claims = [
        {
            "label": "La crecida desvió agua hacia una cantera en Indiana",
            "status": "confirmed",
        }
    ]
    evidence = (
        f"Source {source_url}. In November 2026 floodwater diverted into a "
        "limestone quarry in Indiana and caused erosion near a bridge."
    )
    attestation = build_fact_check_attestation(
        verification_status="reviewed",
        claims=claims,
        claims_checked=1,
        body_text=body,
        source_text=evidence,
        body_audit_status="clean",
    ).as_dict()

    draft = prepare_editorial_draft(
        PublicationArtifactInput(
            final_content=body,
            headlines={
                "title": "Cómo una cantera recibió parte de una crecida en Indiana",
                "excerpt": "Registros locales documentan el desvío del caudal hacia una cantera y sus límites.",
                "tags": ["inundación", "drenaje"],
            },
            enrichment_fields={
                "summary_points": [
                    "Una crecida desvió agua hacia una cantera en Indiana.",
                    "Los datos no cuantifican los daños evitados río abajo.",
                ],
                "glossary": [
                    {
                        "term": "Caudal",
                        "definition": "Volumen de agua por unidad de tiempo.",
                    }
                ],
                "fact_check": claims,
                "why_it_matters": [
                    "Muestra riesgos y límites del almacenamiento temporal de crecidas."
                ],
                "confidence": "Alta para el recorrido observado; limitada sobre daños evitados",
                "sources": [
                    {
                        "title": "How a quarry saved an Indiana city from flooding",
                        "url": source_url,
                        "publisher": "The Conversation",
                    }
                ],
            },
            verified_fact_check=claims,
            raw_text={"id": "9078", "published_date": "2026-11-30"},
            override_date="2026-12-16",
            article_id="9078",
            title="How a quarry saved an Indiana city from flooding",
            final_category="Ciencia",
            raw_category="science",
            metadata_category=None,
            image_url=None,
            image_alt=None,
            image_origin=None,
            source_id="the_conversation",
            source_name="The Conversation",
            source_url=source_url,
            required_enrichment_fields=(
                "summary_points",
                "glossary",
                "fact_check",
                "confidence",
                "sources",
            ),
            evidence_text=evidence,
            fact_check_attestation=attestation,
            source_published_date="2026-11-30",
        ),
        PublicationArtifactHooks(
            normalize_frontmatter=lambda fm: fm,
            upsert_source_identity=lambda text, _sid, _sname: text,
            strip_emojis=lambda text: text,
        ),
    )

    assert draft.frontmatter["date"] == date(2026, 12, 16)
    sources = draft.frontmatter["sources"]
    assert isinstance(sources, list) and len(sources) == 1
    assert sources[0]["url"] == source_url
    assert sources[0]["date"] == "2026-11-30"

    # Operator-supplied raw_text["sources"] remains untouched even with source_published_date.
    manual_sources = [
        {"title": "Manual citation", "url": source_url, "publisher": "The Conversation"}
    ]
    manual_draft = prepare_editorial_draft(
        PublicationArtifactInput(
            final_content=body,
            headlines={
                "title": "Cómo una cantera recibió parte de una crecida en Indiana",
                "excerpt": "Registros locales documentan el desvío del caudal hacia una cantera y sus límites.",
                "tags": ["inundación", "drenaje"],
            },
            enrichment_fields={
                "summary_points": [
                    "Una crecida desvió agua hacia una cantera en Indiana.",
                    "Los datos no cuantifican los daños evitados río abajo.",
                ],
                "glossary": [
                    {
                        "term": "Caudal",
                        "definition": "Volumen de agua por unidad de tiempo.",
                    }
                ],
                "fact_check": claims,
                "why_it_matters": [
                    "Muestra riesgos y límites del almacenamiento temporal de crecidas."
                ],
                "confidence": "Alta para el recorrido observado; limitada sobre daños evitados",
                "sources": manual_sources,
            },
            verified_fact_check=claims,
            raw_text={
                "id": "9078",
                "published_date": "2026-11-30",
                "sources": manual_sources,
            },
            override_date="2026-12-16",
            article_id="9078",
            title="How a quarry saved an Indiana city from flooding",
            final_category="Ciencia",
            raw_category="science",
            metadata_category=None,
            image_url=None,
            image_alt=None,
            image_origin=None,
            source_id="the_conversation",
            source_name="The Conversation",
            source_url=source_url,
            required_enrichment_fields=(
                "summary_points",
                "glossary",
                "fact_check",
                "confidence",
                "sources",
            ),
            evidence_text=evidence,
            fact_check_attestation=attestation,
            source_published_date="2026-11-30",
        ),
        PublicationArtifactHooks(
            normalize_frontmatter=lambda fm: fm,
            upsert_source_identity=lambda text, _sid, _sname: text,
            strip_emojis=lambda text: text,
        ),
    )
    assert "date" not in manual_draft.frontmatter["sources"][0]


def test_editor_cache_revision_changes_with_publication_or_source_date(
    tmp_path: Path,
) -> None:
    agent = EditorAgent.__new__(EditorAgent)
    agent.min_content_length = 10
    agent.prompts = {}
    agent.cache_dir = tmp_path
    agent.progress_callback = None
    agent.category_resolver = SimpleNamespace(
        resolve_category=lambda **_kw: SimpleNamespace(
            public_category="Ciencia", selected_raw_category="science"
        )
    )
    agent._translate_scientific = lambda _text: (_ for _ in ()).throw(
        RuntimeError("stop_after_cache_revision")
    )

    def _capture_revision(override_date: object, published_date: str) -> str:
        with pytest.raises(RuntimeError, match="stop_after_cache_revision"):
            agent.prepare_article(
                {
                    "id": "99",
                    "title": "Test study title",
                    "content": "Long enough body content for cache revision test.",
                    "url": "https://example.org/study",
                    "published_date": published_date,
                },
                override_date=override_date,  # type: ignore[arg-type]
                explicit_article_id="99",
            )
        return agent._cache_revision

    rev_base = _capture_revision("2026-12-16", "2026-11-30")
    rev_other_pub = _capture_revision("2026-12-17", "2026-11-30")
    rev_other_src = _capture_revision("2026-12-16", "2026-11-29")
    rev_date_obj = _capture_revision(date(2026, 12, 16), "2026-11-30")

    assert rev_base != rev_other_pub
    assert rev_base != rev_other_src
    assert rev_date_obj == rev_base


def test_prompts_yaml_documents_temporal_coherence_and_source_date() -> None:
    prompts_path = Path(__file__).resolve().parents[4] / "config" / "prompts.yaml"
    prompts = yaml.safe_load(prompts_path.read_text(encoding="utf-8"))
    assert "Coherencia temporal" in prompts["editor"]["system"]
    assert "no la fecha de publicación en\nNoticiencias" in prompts["enrichment"][
        "system"
    ] or "no la fecha de publicación en Noticiencias" in " ".join(
        prompts["enrichment"]["system"].split()
    )


def test_standalone_batch_keeps_single_utc_publication_date_across_midnight(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from news_collector.logic.workflows import publication_pipeline as pipeline_mod

    seen_dates: list[date | None] = []
    with time_machine.travel(
        datetime(2026, 12, 16, 23, 59, 50, tzinfo=timezone.utc), tick=False
    ) as traveller:

        def _fake_pipeline(**kwargs):  # noqa: ANN003
            seen_dates.append(kwargs.get("publication_date"))
            if len(seen_dates) == 1:
                # Cross 00:00 UTC before the second item starts.
                traveller.move_to(datetime(2026, 12, 17, 0, 5, 0, tzinfo=timezone.utc))
            return {"status": "success", "processed_count": 1}

        monkeypatch.setattr(pipeline_mod, "run_publication_pipeline", _fake_pipeline)
        result = pipeline_mod.run_publication_batch([10, 20])

    assert result["status"] == "success"
    assert seen_dates == [date(2026, 12, 16), date(2026, 12, 16)]


def test_checkpointed_waiting_for_image_park_and_resume_across_days(
    tmp_path: Path,
) -> None:
    db = _db(tmp_path)
    source_url = "https://theconversation.com/quarry-flood-indiana-296126"
    with db.get_session() as session:
        row = Article(
            url=source_url,
            title="Quarry flood control in Indiana",
            summary="A flood diverted creek water into an Indiana quarry.",
            content="In November 2026 floodwater diverted into a limestone quarry in Indiana.",
            source_id="the_conversation",
            source_name="The Conversation",
            published_date=datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc),
            collected_date=datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc),
        )
        session.add(row)
        session.flush()
        article_id = str(row.id)

    repo = PublicationCheckpointRepository(db)
    with time_machine.travel(
        datetime(2026, 12, 16, 15, 0, tzinfo=timezone.utc), tick=False
    ):
        run_id = repo.standalone([article_id])

    prepare_calls: list[str | None] = []
    assembled_dates: list[date] = []
    published_filenames: list[str | None] = []

    body = (
        "En noviembre de 2026, registros estatales documentaron cómo una crecida "
        "desvió parte del agua hacia una cantera en Indiana.\n\n"
        "## Qué se observó en el terreno\n\n"
        "Los informes confirmaron la entrada del caudal y la erosión junto a "
        "un puente cercano, sin cuantificar los daños evitados río abajo."
    )
    claims = [
        {
            "label": "La crecida desvió agua hacia una cantera en Indiana",
            "status": "confirmed",
        }
    ]
    evidence = (
        f"Source {source_url}. In November 2026 floodwater diverted into a "
        "limestone quarry in Indiana and caused erosion near a bridge."
    )
    attestation = build_fact_check_attestation(
        verification_status="reviewed",
        claims=claims,
        claims_checked=1,
        body_text=body,
        source_text=evidence,
        body_audit_status="clean",
    ).as_dict()

    class _FakeEditor:
        min_content_length = 10
        max_headline_retries = 1
        model = "fake"
        editor_model = "fake"
        translator_model = "fake"
        headlines_model = "fake"
        enrichment_model = "fake"
        fact_check_model = "fake"
        prompts: dict[str, object] = {}
        last_critic_verdict = {"approved": True, "average": 9.0}
        last_review_notes = ""
        last_fact_check_attestation = attestation
        last_source_support_verdict = {"verification_status": "reviewed"}
        last_quote_check: dict[str, object] = {}

        def prepare_article(
            self, raw_article, override_date=None, explicit_article_id=None
        ):
            prepare_calls.append(override_date)
            return prepare_editorial_draft(
                PublicationArtifactInput(
                    final_content=body,
                    headlines={
                        "title": "Cómo una cantera recibió parte de una crecida en Indiana",
                        "excerpt": "Registros locales documentan el desvío del caudal hacia una cantera y sus límites.",
                        "tags": ["inundación", "drenaje"],
                    },
                    enrichment_fields={
                        "summary_points": [
                            "Una crecida desvió agua hacia una cantera en Indiana.",
                            "No se cuantificaron los daños evitados río abajo.",
                        ],
                        "glossary": [
                            {
                                "term": "Caudal",
                                "definition": "Volumen de agua por unidad de tiempo.",
                            }
                        ],
                        "fact_check": claims,
                        "why_it_matters": [
                            "Ilustra límites del almacenamiento temporal de crecidas."
                        ],
                        "confidence": "Alta para el recorrido observado",
                        "sources": [
                            {
                                "title": "How a quarry saved an Indiana city from flooding",
                                "url": source_url,
                                "publisher": "The Conversation",
                                "role": "primary",
                            }
                        ],
                    },
                    verified_fact_check=claims,
                    raw_text=raw_article,
                    override_date=override_date,
                    article_id=str(explicit_article_id or article_id),
                    title=raw_article["title"],
                    final_category="Ciencia",
                    raw_category="science",
                    metadata_category=None,
                    image_url=None,
                    image_alt=None,
                    image_origin=None,
                    source_id="the_conversation",
                    source_name="The Conversation",
                    source_url=source_url,
                    required_enrichment_fields=(
                        "summary_points",
                        "glossary",
                        "fact_check",
                        "confidence",
                        "sources",
                    ),
                    evidence_text=evidence,
                    fact_check_attestation=attestation,
                    source_published_date="2026-11-30",
                ),
                PublicationArtifactHooks(
                    normalize_frontmatter=lambda fm: fm,
                    upsert_source_identity=lambda text, _sid, _sname: text,
                    strip_emojis=lambda text: text,
                ),
                critic_verdict=self.last_critic_verdict,
            ).bind_final_review(body_audit_status="clean", source_text=evidence)

        def assemble_article(self, draft, *, image_url, image_alt, image_origin):
            assembled_dates.append(draft.frontmatter["date"])
            return f"---\ndate: {draft.frontmatter['date'].isoformat()}\nimage: {image_url}\n---\n{draft.content}"

    article = {
        "id": article_id,
        "title": "Quarry flood control in Indiana",
        "url": source_url,
        "summary": "A flood diverted creek water into an Indiana quarry.",
        "content": evidence,
        "source_id": "the_conversation",
        "source_name": "The Conversation",
        "published_date": "2026-11-30",
        "collected_date": "2026-12-01",
    }
    target_dir = tmp_path / "frontend"
    (target_dir / "src/content/posts").mkdir(parents=True)

    engine = RefineryEngine(
        db_manager=db,
        git_handler=MagicMock(),
        editor_agent=_FakeEditor(),  # type: ignore[arg-type]
        config=_minimal_config(tmp_path),
        checkpoint_run_id=run_id,
        checkpoint_repository=repo,
    )
    engine.auditor = MagicMock()
    engine.auditor.get_cached_score.return_value = None
    engine.auditor.should_run_fast.return_value = False
    engine._enforce_editorial_policy = lambda _aid, _score: True  # type: ignore[method-assign]
    engine._enforce_evidence_gate = lambda _art, _content, _run: True  # type: ignore[method-assign]
    engine._enforce_article_substance = lambda _art, _content, _run: True  # type: ignore[method-assign]
    engine._enforce_primary_source = lambda _art, _content, _run: True  # type: ignore[method-assign]

    try:
        # Day 1: image unresolved -> parks in waiting_for_image with locked 2026-12-16 slug.
        engine.image_handler.resolve = MagicMock(  # type: ignore[method-assign]
            return_value=SimpleNamespace(
                resolved=False,
                reason="missing_source_image",
                image_url=None,
                image_alt=None,
                image_origin=None,
                message=None,
            )
        )
        with time_machine.travel(
            datetime(2026, 12, 16, 16, 0, tzinfo=timezone.utc), tick=False
        ):
            run_day1 = _PublicationRun(engine, article_id)
            assert (
                engine._process_checkpointed_article(
                    dict(article), article_id, MagicMock(), target_dir, run_day1
                )
                is False
            )

        assert prepare_calls == ["2026-12-16"]
        saved_cp = repo.load(run_id, article_id)
        assert saved_cp is not None
        assert saved_cp.status == "waiting_for_image"
        assert saved_cp.identity.canonical_date == "2026-12-16"
        assert saved_cp.draft.frontmatter["date"] == date(2026, 12, 16)
        assert saved_cp.draft.frontmatter["sources"][0]["date"] == "2026-11-30"

        # Day 2 (4 days later): image is ready -> resumes without re-running editor,
        # preserving 2026-12-16 canonical_date and filename.
        engine.image_handler.resolve = MagicMock(  # type: ignore[method-assign]
            return_value=SimpleNamespace(
                resolved=True,
                reason=None,
                image_url="~/assets/images/2026-12-16-quarry.png",
                image_alt="Ilustración de prueba",
                image_origin="original",
                message=None,
            )
        )

        def _fake_publish(**kwargs):  # noqa: ANN003
            published_filenames.append(kwargs["run"].output_filename)
            kwargs["run"].pr_url = "https://github.com/org/repo/pull/999"
            return True

        engine._publish_to_target_repo = _fake_publish  # type: ignore[method-assign]

        with time_machine.travel(
            datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc), tick=False
        ):
            run_day2 = _PublicationRun(engine, article_id)
            assert (
                engine._process_checkpointed_article(
                    dict(article), article_id, MagicMock(), target_dir, run_day2
                )
                is True
            )

        assert prepare_calls == ["2026-12-16"]  # reused checkpoint, no second LLM call
        assert assembled_dates == [date(2026, 12, 16)]
        assert published_filenames and published_filenames[0] is not None
        assert published_filenames[0].startswith("2026-12-16-")
    finally:
        engine.close()


def test_run_publication_pipeline_populates_engine_publication_date_from_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from news_collector.logic.workflows import publication_pipeline as pipeline_mod

    db = _db(tmp_path)
    repo = PublicationCheckpointRepository(db)
    with time_machine.travel(
        datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc), tick=False
    ):
        run_id = repo.standalone(["77"])

    captured_pub_dates: list[object] = []

    class _FakeEngine:
        def __init__(self, **_kw):  # noqa: ANN003
            self.checkpoint_repository = None
            self.checkpoint_run_id = None
            self.publication_date = None
            self.stage_listener = None
            self.primary_source_resolver = None
            self.progress_listener = None

        def process_articles(self, articles, _repo_obj, _target_dir):
            captured_pub_dates.append(self.publication_date)
            return {"processed_count": 1, "errors": [], "waiting": []}

        def close(self) -> None:
            pass

    monkeypatch.setattr(pipeline_mod, "load_config", lambda: _minimal_config(tmp_path))
    monkeypatch.setattr(pipeline_mod, "preflight_llm_provider", lambda **_kw: [])
    monkeypatch.setattr(
        "news_collector.config.settings.refresh_runtime_config", lambda _cfg: None
    )
    monkeypatch.setattr("news_collector.config.settings.LLM_SYSTEM_AVAILABLE", True)
    monkeypatch.setattr(
        pipeline_mod,
        "resolve_ollama_stage_models",
        lambda *_a, **_kw: {
            "default": "m",
            "translator": "m",
            "editor": "m",
            "headlines": "m",
            "enrichment": "m",
        },
    )
    monkeypatch.setattr(pipeline_mod, "GitHubPublisher", lambda *_a, **_kw: MagicMock())
    monkeypatch.setattr(pipeline_mod, "EditorAgent", lambda *_a, **_kw: MagicMock())
    monkeypatch.setattr(pipeline_mod, "RefineryEngine", _FakeEngine)
    monkeypatch.setattr(
        pipeline_mod,
        "_load_article_from_db",
        lambda _db, _pid: [
            {"id": "77", "title": "Test", "published_date": "2026-11-01"}
        ],
    )
    fake_git_repo = MagicMock()
    monkeypatch.setattr(
        pipeline_mod,
        "_provision_target_repo",
        lambda *_a, **_kw: (fake_git_repo, tmp_path / "target"),
    )

    with time_machine.travel(
        datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc), tick=False
    ):
        result = pipeline_mod.run_publication_pipeline(
            process_id="77",
            checkpoint_run_id=run_id,
            checkpoint_repository=repo,
            db_manager=db,
        )

    assert result["status"] == "success"
    assert captured_pub_dates == [date(2026, 12, 16)]
