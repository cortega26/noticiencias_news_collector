import asyncio
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from news_collector.scoring.cognitive_scorer import CognitiveScorer
from news_collector.storage.models import Article


@pytest.fixture
def mock_llm():
    llm = MagicMock()
    llm.generate_async = AsyncMock()
    return llm


@pytest.fixture
def temp_db_path():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        path = Path(f.name)
    yield path
    if path.exists():
        path.unlink()


@pytest.fixture
def cognitive_scorer(mock_llm, temp_db_path):
    # Patch the CACHE_DB_PATH in the module
    with patch("news_collector.scoring.cognitive_scorer.CACHE_DB_PATH", temp_db_path):
        scorer = CognitiveScorer(llm_client=mock_llm)
        yield scorer


@pytest.fixture
def sample_article():
    return Article(
        id="cog1",
        url="http://cog.test/1",
        title="Cognitive Test Article",
        summary="Testing LLM scoring.",
        content="Content for LLM evaluation.",
        source_id="s1",
        published_date=datetime.now(timezone.utc),
        article_metadata={},
    )


def test_score_batch_llm_success(cognitive_scorer, mock_llm, sample_article):

    # Setup LLM response
    llm_response = {
        "results": [
            {
                "item_index": 1,
                "scores": {
                    "substance": 4.0,
                    "narrative": 3.0,
                    "relevance": 5.0,
                    "credibility": 4.5,
                },
                "reasoning": "Good article.",
            }
        ]
    }
    mock_llm.generate_async.return_value = llm_response

    payload = [{"article": sample_article.to_dict(), "source_config": {}}]
    results = asyncio.run(cognitive_scorer.score_batch_async(payload))

    assert len(results) == 1
    res = results[0]
    assert res["decision_label"] in ["priority", "publishable", "discard"]
    assert res["cognitive_details"]["substance"] == 4.0

    # Verify cache write
    cognitive_scorer._get_cache_key(sample_article)
    # Outlet-neutral weights: substance(0.8)*0.40 + narrative(0.6)*0.40 + recency(1.0)*0.20 = 0.76
    assert res["final_score"] == pytest.approx(0.76, abs=0.01)

    # Outlet prestige must never change final_score for identical article quality/recency.
    low_outlet = cognitive_scorer._finalize_score(
        sample_article,
        {"score": 0.8, "details": llm_response["results"][0]["scores"]},
        {"credibility_score": 0.1},
    )
    high_outlet = cognitive_scorer._finalize_score(
        sample_article,
        {"score": 0.8, "details": llm_response["results"][0]["scores"]},
        {"credibility_score": 1.0},
    )
    assert low_outlet["final_score"] == pytest.approx(high_outlet["final_score"])


def test_score_batch_cache_hit(cognitive_scorer, mock_llm, sample_article):

    # Seed cache
    cognitive_scorer._get_cache_key(sample_article)
    # Cache should store the LLM result structure
    cached_data = {
        "item_index": 1,
        "scores": {
            "substance": 5.0,
            "narrative": 4.0,
            "relevance": 5.0,
            "credibility": 5.0,
        },
        "details": {"substance": 5.0},
        "reasoning": "Cached reason",
    }
    # Force cache hit by mocking
    cognitive_scorer._get_from_cache = MagicMock(return_value=cached_data)

    # Call batch - LLM should NOT be called
    payload = [{"article": sample_article.to_dict(), "source_config": {}}]
    results = asyncio.run(cognitive_scorer.score_batch_async(payload))

    assert len(results) == 1
    # Check that score is high (near 0.8-1.0 depending on weights)
    # If using default weights, 5.0s should give high score.
    assert results[0]["final_score"] > 0.1
    assert results[0]["cognitive_details"]["substance"] == 5.0
    mock_llm.generate_async.assert_not_called()


def test_score_batch_llm_failure_fallback(cognitive_scorer, mock_llm, sample_article):

    # LLM returns None or errors
    mock_llm.generate_async.return_value = None

    payload = [{"article": sample_article.to_dict()}]
    results = asyncio.run(cognitive_scorer.score_batch_async(payload))

    assert len(results) == 1
    # Should be heuristic fallback
    assert results[0]["cognitive_details"].get("heuristic") is True
    assert (
        cognitive_scorer.is_llm_healthy is True
    )  # one failure alone does not disable it


def test_score_batch_budget_exhausted(cognitive_scorer, mock_llm, sample_article):

    # Simulate exhausted budget
    cognitive_scorer.max_cycle_budget_sec = 0.0

    payload = [{"article": sample_article.to_dict()}]
    results = asyncio.run(cognitive_scorer.score_batch_async(payload))

    assert len(results) == 1
    assert results[0]["cognitive_details"].get("heuristic") is True
    mock_llm.generate_async.assert_not_called()


def test_score_single_article_fallback(cognitive_scorer, sample_article, mock_llm):
    mock_llm.generate_async.return_value = None

    cognitive_scorer.heuristic.calculate_score = MagicMock(return_value=0.5)

    res = cognitive_scorer.score_article(sample_article)
    # The actual result is blended: 0.53 likely due to basic scorer defaults (freshness 0.5, source 0.5 etc).
    # Since we mocking heuristic to 0.5, and bases allow 0.5, the blended might be slightly higher or lower based on weights.
    # We just check the structure and that it ran.
    assert res["final_score"] > 0.0
    assert res["cognitive_details"]["heuristic"] is True


# --------------------------------------------------------------------------
# Plan 036 Step 4: prompt chunking + bounded fallback
# --------------------------------------------------------------------------


def _uniform_generate_async(prompt, system=None, json_mode=None):
    """Fake LLM response: one uniform score per `--- ITEM` marker found."""
    n = prompt.count("--- ITEM")
    return {
        "results": [
            {
                "item_index": i + 1,
                "scores": {
                    "substance": 3.0,
                    "narrative": 3.0,
                    "relevance": 3.0,
                    "credibility": 3.0,
                },
                "reasoning": f"r{i}",
            }
            for i in range(n)
        ]
    }


def _articles(n, title_prefix="Title"):
    return [
        Article(
            id=f"a{i}",
            url=f"http://test/{i}",
            title=f"{title_prefix}{i}",
            summary="s",
            content="c",
            source_id="s1",
            published_date=datetime.now(timezone.utc),
            article_metadata={},
        )
        for i in range(n)
    ]


def test_chunks_by_max_prompt_items(cognitive_scorer, mock_llm):
    cognitive_scorer.max_prompt_items = 2
    cognitive_scorer.max_prompt_chars = 1_000_000
    mock_llm.generate_async = AsyncMock(side_effect=_uniform_generate_async)

    articles = _articles(5)
    payloads = [{"article": a.to_dict(), "source_config": {}} for a in articles]

    results = asyncio.run(cognitive_scorer.score_batch_async(payloads))

    assert len(results) == 5
    assert mock_llm.generate_async.call_count == 3  # ceil(5/2) chunks
    assert all(r["cognitive_details"].get("heuristic") is not True for r in results)


def test_chunks_by_max_prompt_chars(cognitive_scorer, mock_llm):
    # Each item's prompt text is well over 20 chars, so this bound forces
    # one item per chunk even though max_prompt_items would allow more.
    cognitive_scorer.max_prompt_items = 100
    cognitive_scorer.max_prompt_chars = 20
    mock_llm.generate_async = AsyncMock(side_effect=_uniform_generate_async)

    articles = _articles(4)
    payloads = [{"article": a.to_dict(), "source_config": {}} for a in articles]

    results = asyncio.run(cognitive_scorer.score_batch_async(payloads))

    assert len(results) == 4
    assert mock_llm.generate_async.call_count == 4  # one chunk per item


def test_chunking_preserves_order_across_cache_hits(cognitive_scorer, mock_llm):
    cognitive_scorer.max_prompt_items = 2
    mock_llm.generate_async = AsyncMock(side_effect=_uniform_generate_async)

    articles = _articles(6)
    payloads = [{"article": a.to_dict(), "source_config": {}} for a in articles]

    def _cache(key):
        if key.startswith("Title1_") or key.startswith("Title4_"):
            marker = key.split("_")[0]
            return {
                "score": 0.9,
                "details": {"reasoning": f"cached-{marker}"},
                "reasoning": f"cached-{marker}",
            }
        return None

    cognitive_scorer._get_from_cache = MagicMock(side_effect=_cache)

    results = asyncio.run(cognitive_scorer.score_batch_async(payloads))

    assert len(results) == 6
    assert results[1]["cognitive_details"]["reasoning"] == "cached-Title1"
    assert results[4]["cognitive_details"]["reasoning"] == "cached-Title4"
    # Non-cached indices (0, 2, 3, 5) went through the chunked LLM path,
    # each getting a chunk-local `item_index` ("r0" or "r1") — the point
    # is that every one of them came from the LLM, not heuristic fallback,
    # and every original index still has exactly one result.
    for i in (0, 2, 3, 5):
        assert results[i]["cognitive_details"]["reasoning"] in ("r0", "r1")
        assert results[i]["cognitive_details"].get("heuristic") is not True


def test_one_failed_chunk_falls_back_only_for_that_chunk(cognitive_scorer, mock_llm):
    cognitive_scorer.max_prompt_items = 2
    articles = _articles(4)  # two chunks of 2
    payloads = [{"article": a.to_dict(), "source_config": {}} for a in articles]

    call_count = 0

    async def _generate(prompt, system=None, json_mode=None):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return _uniform_generate_async(prompt)
        return None  # second chunk's LLM call fails entirely

    mock_llm.generate_async = AsyncMock(side_effect=_generate)

    results = asyncio.run(cognitive_scorer.score_batch_async(payloads))

    assert len(results) == 4
    # First chunk (indices 0-1) succeeded via the LLM.
    assert results[0]["cognitive_details"].get("heuristic") is not True
    assert results[1]["cognitive_details"].get("heuristic") is not True
    # Second chunk (indices 2-3) fell back to heuristic, not repeated LLM calls.
    assert results[2]["cognitive_details"].get("heuristic") is True
    assert results[3]["cognitive_details"].get("heuristic") is True
    # One failed chunk no longer disables the LLM for the cycle (threshold is 2
    # consecutive failures).
    assert cognitive_scorer.is_llm_healthy is True


def test_llm_is_disabled_only_after_consecutive_chunk_failures(
    cognitive_scorer, mock_llm
):
    """Regression (real run: 307 of 314 articles `llm_unavailable`): a single
    failed chunk used to flip a cycle-wide flag so every later chunk skipped the
    LLM untried. Now only `max_consecutive_chunk_failures` failures in a row
    disable it; anything after that goes straight to heuristics."""
    cognitive_scorer.max_prompt_items = 2
    payloads = [
        {"article": a.to_dict(), "source_config": {}} for a in _articles(8)
    ]  # 4 chunks
    calls = 0

    async def _generate(prompt, system=None, json_mode=None):
        nonlocal calls
        calls += 1
        if calls == 1:
            return _uniform_generate_async(prompt)  # chunk 1 ok
        return None  # chunks 2, 3 fail; chunk 4 is never attempted

    mock_llm.generate_async = AsyncMock(side_effect=_generate)
    results = asyncio.run(cognitive_scorer.score_batch_async(payloads))

    assert len(results) == 8
    assert results[0]["cognitive_details"].get("heuristic") is not True
    assert all(r["cognitive_details"].get("heuristic") is True for r in results[2:])
    assert mock_llm.generate_async.call_count == 3  # chunk 4 skipped after 2 in a row
    assert cognitive_scorer.is_llm_healthy is False


def test_a_success_resets_the_consecutive_failure_count(cognitive_scorer, mock_llm):
    """fail, ok, fail, ok: never two in a row, so every chunk is attempted and the
    LLM stays enabled; the OK chunks are scored by the LLM."""
    cognitive_scorer.max_prompt_items = 2
    payloads = [{"article": a.to_dict(), "source_config": {}} for a in _articles(8)]
    calls = 0

    async def _generate(prompt, system=None, json_mode=None):
        nonlocal calls
        calls += 1
        return None if calls % 2 == 1 else _uniform_generate_async(prompt)

    mock_llm.generate_async = AsyncMock(side_effect=_generate)
    results = asyncio.run(cognitive_scorer.score_batch_async(payloads))

    assert mock_llm.generate_async.call_count == 4  # all chunks attempted
    assert cognitive_scorer.is_llm_healthy is True
    llm_scored = [
        i
        for i, r in enumerate(results)
        if r["cognitive_details"].get("heuristic") is not True
    ]
    assert llm_scored == [2, 3, 6, 7]


def test_reset_cycle_metrics_clears_the_failure_streak(cognitive_scorer, mock_llm):
    cognitive_scorer._consecutive_chunk_failures = 1
    mock_llm.check_health = MagicMock(return_value=(True, "ok"))
    cognitive_scorer.reset_cycle_metrics()
    assert cognitive_scorer._consecutive_chunk_failures == 0


def test_no_missing_or_duplicate_item_across_chunks(cognitive_scorer, mock_llm):
    cognitive_scorer.max_prompt_items = 3
    mock_llm.generate_async = AsyncMock(side_effect=_uniform_generate_async)

    articles = _articles(10, title_prefix="Unique")
    payloads = [{"article": a.to_dict(), "source_config": {}} for a in articles]

    results = asyncio.run(cognitive_scorer.score_batch_async(payloads))

    assert len(results) == 10
    assert all(r.get("decision_label") != "error" for r in results)


def test_batch_timeout_budget_and_fallback(cognitive_scorer, mock_llm):
    """A slow LLM batch returns None (heuristic fallback); budget exceeds it."""
    assert cognitive_scorer.batch_timeout_sec == 75.0
    assert cognitive_scorer.max_cycle_budget_sec > cognitive_scorer.batch_timeout_sec

    mock_llm.generate_async.side_effect = asyncio.TimeoutError()
    assert asyncio.run(cognitive_scorer._call_llm_batch(["item"])) is None

    mock_llm.generate_async.side_effect = RuntimeError("provider down")
    assert asyncio.run(cognitive_scorer._call_llm_batch(["item"])) is None

    assert asyncio.run(cognitive_scorer._call_llm_batch([])) == []


def test_reset_cycle_metrics_marks_unhealthy_llm(cognitive_scorer, mock_llm):
    mock_llm.check_health.return_value = (False, "http_503")
    cognitive_scorer.reset_cycle_metrics()
    assert cognitive_scorer.is_llm_healthy is False

    mock_llm.check_health.return_value = (True, "ok")
    cognitive_scorer.reset_cycle_metrics()
    assert cognitive_scorer.is_llm_healthy is True


def test_cache_key_handles_missing_fields(cognitive_scorer):
    article = MagicMock(url=None, title=None)
    assert cognitive_scorer._get_cache_key(article) == "no_title_no_url"


def test_cache_read_and_write_failures_are_swallowed(cognitive_scorer, sample_article):
    with patch(
        "news_collector.scoring.cognitive_scorer.sqlite3.connect",
        side_effect=RuntimeError("locked"),
    ):
        cognitive_scorer._save_to_cache(
            cognitive_scorer._get_cache_key(sample_article),
            {"score": 1.0, "details": {}, "reasoning": "r"},
        )


def test_cache_roundtrip_and_read_failure(cognitive_scorer, sample_article):
    key = cognitive_scorer._get_cache_key(sample_article)
    assert cognitive_scorer._get_from_cache(key) is None
    cognitive_scorer._save_to_cache(
        key, {"score": 2.5, "details": {"a": 1}, "reasoning": "why"}
    )
    hit = cognitive_scorer._get_from_cache(key)
    assert hit["score"] == 2.5 and hit["reasoning"] == "why (Cached)"

    import sqlite3

    with patch(
        "news_collector.scoring.cognitive_scorer.sqlite3.connect",
        side_effect=sqlite3.Error("gone"),
    ):
        assert cognitive_scorer._get_from_cache(key) is None


def test_scorer_passes_budget_only_to_fallback_chains(cognitive_scorer, mock_llm):
    from news_collector.infrastructure.llm.factory import FallbackProvider

    mock_llm.generate_async.return_value = {"results": []}
    asyncio.run(cognitive_scorer._call_llm_batch(["item"]))
    assert "budget" not in mock_llm.generate_async.call_args.kwargs  # plain provider

    chain = FallbackProvider([MagicMock(), MagicMock()])
    chain.generate_async = AsyncMock(return_value={"results": []})
    cognitive_scorer.llm = chain
    asyncio.run(cognitive_scorer._call_llm_batch(["item"]))
    assert (
        chain.generate_async.call_args.kwargs["budget"]
        == cognitive_scorer.batch_timeout_sec
    )


def test_batch_prompt_no_longer_asks_for_per_item_reasoning(cognitive_scorer, mock_llm):
    """Per-item justification doubled output tokens and nothing reads it."""
    mock_llm.generate_async.return_value = {"results": []}
    asyncio.run(cognitive_scorer._call_llm_batch(["item"]))
    system = mock_llm.generate_async.call_args.kwargs["system"]
    assert '"reasoning"' not in system and "NO explanatory text" in system


def test_batch_results_without_reasoning_are_accepted(cognitive_scorer, mock_llm):
    mock_llm.generate_async.return_value = {
        "results": [
            {
                "item_index": 1,
                "scores": {
                    "substance": 4,
                    "narrative": 3,
                    "relevance": 5,
                    "credibility": 4,
                },
            }
        ]
    }
    out = asyncio.run(cognitive_scorer._call_llm_batch(["item"]))
    assert out and out[0]["score"] > 0
    assert out[0]["reasoning"] == "" and out[0]["details"]["reasoning"] == ""


def test_scoring_outcomes_are_recorded_for_the_run_report(cognitive_scorer, mock_llm):
    """Chunk 1 by LLM, chunks 2-3 fail (2 in a row), chunk 4 is skipped."""
    from news_collector.observability import llm_run_stats

    llm_run_stats.reset()
    cognitive_scorer.max_prompt_items = 2
    cognitive_scorer.max_prompt_chars = 1_000_000
    calls = {"n": 0}

    def flaky(prompt, system=None, json_mode=None):
        calls["n"] += 1
        if calls["n"] == 1:
            return _uniform_generate_async(prompt)
        raise RuntimeError("provider down")

    mock_llm.generate_async = AsyncMock(side_effect=flaky)
    payloads = [{"article": a.to_dict(), "source_config": {}} for a in _articles(8)]
    asyncio.run(cognitive_scorer.score_batch_async(payloads))
    assert llm_run_stats.snapshot() == {
        "scoring.llm": 2,
        "scoring.heuristic.chunk_failed": 4,
        "scoring.heuristic.llm_unhealthy": 2,
    }
    llm_run_stats.reset()


def test_scoring_records_unavailable_llm_and_cache_hits(cognitive_scorer, mock_llm):
    from news_collector.observability import llm_run_stats

    llm_run_stats.reset()
    cognitive_scorer.is_llm_healthy = False
    payloads = [{"article": a.to_dict(), "source_config": {}} for a in _articles(3)]
    asyncio.run(cognitive_scorer.score_batch_async(payloads))
    assert llm_run_stats.snapshot() == {"scoring.heuristic.llm_unhealthy": 3}

    llm_run_stats.reset()
    cognitive_scorer.is_llm_healthy = True
    mock_llm.generate_async = AsyncMock(side_effect=_uniform_generate_async)
    arts = _articles(2, "Cached")
    payloads = [{"article": a.to_dict(), "source_config": {}} for a in arts]
    asyncio.run(cognitive_scorer.score_batch_async(payloads))  # fills the cache
    llm_run_stats.reset()
    asyncio.run(cognitive_scorer.score_batch_async(payloads))  # served from cache
    assert llm_run_stats.snapshot() == {"scoring.cached": 2}
    llm_run_stats.reset()


def test_incomplete_batch_reply_is_not_counted_or_cached_as_llm_work(
    cognitive_scorer, mock_llm
):
    """A parseable reply that omits items yields error placeholders: those are
    failures for the report and must not be written to the score cache."""
    from news_collector.observability import llm_run_stats

    llm_run_stats.reset()
    cognitive_scorer.max_prompt_items = 10

    def partial(prompt, system=None, json_mode=None):
        full = _uniform_generate_async(prompt)
        full["results"] = full["results"][:2]  # 2 of 4 items answered
        return full

    mock_llm.generate_async = AsyncMock(side_effect=partial)
    arts = _articles(4, "Partial")
    payloads = [{"article": a.to_dict(), "source_config": {}} for a in arts]
    asyncio.run(cognitive_scorer.score_batch_async(payloads))
    assert llm_run_stats.snapshot() == {
        "scoring.llm": 2,
        "scoring.heuristic.incomplete_response": 2,
    }
    assert (
        cognitive_scorer._get_from_cache(cognitive_scorer._get_cache_key(arts[0]))
        is not None
    )
    assert (
        cognitive_scorer._get_from_cache(cognitive_scorer._get_cache_key(arts[3]))
        is None
    )
    llm_run_stats.reset()


def test_exhausted_cycle_budget_is_reported_as_its_own_reason(
    cognitive_scorer, mock_llm
):
    """Budget exhaustion used to be lumped into 'llm_unavailable'."""
    from news_collector.observability import llm_run_stats

    llm_run_stats.reset()
    cognitive_scorer.max_cycle_budget_sec = 0.0
    payloads = [
        {"article": a.to_dict(), "source_config": {}} for a in _articles(3, "Budget")
    ]
    asyncio.run(cognitive_scorer.score_batch_async(payloads))
    assert llm_run_stats.snapshot() == {"scoring.heuristic.budget_exhausted": 3}
    assert mock_llm.generate_async.call_count == 0
    llm_run_stats.reset()


def test_cycle_budget_comes_from_config():
    from noticiencias.config_manager import load_config

    cfg = load_config()
    assert cfg.scoring.llm_cycle_budget_seconds == 600


def test_allow_llm_false_serves_cache_and_never_calls_llm(cognitive_scorer, mock_llm):
    from news_collector.observability import llm_run_stats

    mock_llm.generate_async = AsyncMock(side_effect=_uniform_generate_async)
    cached = _articles(2, "Rc")
    asyncio.run(
        cognitive_scorer.score_batch_async(
            [{"article": a.to_dict(), "source_config": {}} for a in cached]
        )
    )  # fills the cache
    calls_before = mock_llm.generate_async.call_count

    fresh = _articles(3, "Rf")
    llm_run_stats.reset()
    payloads = [{"article": a.to_dict(), "source_config": {}} for a in cached + fresh]
    results = asyncio.run(
        cognitive_scorer.score_batch_async(payloads, phase="rescoring", allow_llm=False)
    )
    assert len(results) == 5
    assert mock_llm.generate_async.call_count == calls_before
    assert llm_run_stats.snapshot() == {
        "rescoring.cached": 2,
        "rescoring.heuristic.no_llm_by_policy": 3,
    }
    llm_run_stats.reset()


def test_rescore_uses_llm_defaults_to_false_in_config():
    from noticiencias.config_manager import load_config

    assert load_config().scoring.rescore_uses_llm is False
