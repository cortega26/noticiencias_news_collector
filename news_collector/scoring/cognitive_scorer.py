import asyncio
import json
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, cast

from noticiencias.config_manager import load_config

from news_collector.infrastructure.llm.factory import FallbackProvider, get_provider
from news_collector.infrastructure.llm.model_registry import get_model_for_stage
from news_collector.infrastructure.llm.rate_limiter import LLMRateLimiter
from news_collector.observability import llm_run_stats
from news_collector.scoring.latam_relevance import LATAM_KEYWORDS, LOW_VALUE_KEYWORDS
from news_collector.storage.models import Article
from news_collector.utils.dict_wrapper import SafeNamespace
from news_collector.utils.logger import get_logger

from .basic_scorer import BasicScorer
from .heuristic_scorer import HeuristicScorer

logger = get_logger().create_module_logger(__name__)

# None means "<paths.data_dir>/cache_cognitive.db"; tests may pin a path.
CACHE_DB_PATH: Optional[Path] = None


def _cache_db_path() -> Path:
    if CACHE_DB_PATH is not None:
        return CACHE_DB_PATH
    from news_collector.config.settings import runtime_data_path

    return runtime_data_path("cache_cognitive.db")


class CognitiveScorer(BasicScorer):
    """
    Advanced Scorer using a Hybrid Strategy (LLM + Heuristic + Cache).

    Strategy:
    1. Check Cache (SQLite) for existing cognitive scores.
    2. If miss, check LLM Health & Budget.
    3. If healthy, Call LLM (Batched).
    4. If unhealthy/timeout/budget-exhausted, Fallback to HeuristicScorer.
    """

    def __init__(
        self,
        weights: Optional[Dict[str, float]] = None,
        llm_client: Any | None = None,
        config: Any | None = None,
    ):
        print(
            f"{datetime.now(timezone.utc).strftime('%H:%M:%S')} | DEBUG: CognitiveScorer INITIALIZED (Hybrid Mode)"
        )

        # 1. Weights Setup (outlet-neutral: quality + recency + audience interest)
        default_weights = {
            "source_credibility": 0.0,
            "recency": 0.20,
            "content_quality": 0.40,
            "cognitive_engagement": 0.40,
        }
        final_weights = weights.copy() if weights else default_weights

        # Ensure 'engagement_potential' is used internally to match BaseScorer and config
        if "cognitive_engagement" in final_weights:
            final_weights["engagement_potential"] = final_weights.pop(
                "cognitive_engagement"
            )

        super().__init__(weights=final_weights)

        # 2. Components
        # Use provider directly
        active_config = config or load_config()
        if llm_client is None:
            model = get_model_for_stage("scoring", config=active_config, logger=logger)
            self.llm: Any = get_provider(
                purpose="scoring",
                config=active_config,
                api_url=active_config.ollama.api_url,
                model=model,
            )
        else:
            self.llm = llm_client
        self.heuristic = HeuristicScorer()
        self.version = "2.2-hybrid-unified"

        # 3. Budget Config
        # Measured 2026-09-19 for a 20-item batch: groq 6s, openrouter 18s,
        # gemini 48s, nvidia 53s, cloudflare 67s. Free tiers 429 after one big
        # batch (Groq ~8000 tokens/min), so a later batch may have to reach a
        # slower provider: the budget must fit one NVIDIA-class completion after
        # a fast failure. Scoring runs once per cycle, so the wait is bounded.
        self.max_cycle_budget_sec = float(
            active_config.scoring.llm_cycle_budget_seconds
        )
        self.batch_timeout_sec = 75.0
        self.cycle_start_time = time.time()
        self.llm_calls_count = 0
        self.heuristic_used_count = 0
        self.is_llm_healthy = True
        # One failed chunk must not disable the LLM for the rest of the cycle
        # (a real run lost 307 of 314 articles that way): give up only after
        # this many *consecutive* failed chunks, reset by any success.
        self.max_consecutive_chunk_failures = 2
        self._consecutive_chunk_failures = 0

        # Plan 036: bound each LLM prompt's item count/estimated size
        # instead of concatenating every uncached input into one prompt.
        self.max_prompt_items = active_config.scoring.max_prompt_items
        self.max_prompt_chars = active_config.scoring.max_prompt_chars

        # Plan 036 Step 5: workload telemetry (no article content).
        self.cache_hit_count = 0
        self.chunks_processed_count = 0
        self.prompt_chars_sent = 0

        # 4. Cache Init
        self._init_cache()

    def _init_cache(self):
        try:
            _cache_db_path().parent.mkdir(parents=True, exist_ok=True)
            from contextlib import closing

            with closing(sqlite3.connect(_cache_db_path())) as conn:  # noqa: SIM117
                with conn:
                    conn.execute("""
                        CREATE TABLE IF NOT EXISTS cognitive_scores (
                            key TEXT PRIMARY KEY,
                            score REAL,
                            details TEXT,
                            reasoning TEXT,
                            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                        )
                    """)
                    conn.execute(
                        "CREATE INDEX IF NOT EXISTS idx_created_at ON cognitive_scores(created_at)"
                    )
        except Exception as e:
            logger.error(f"Failed to init cognitive cache: {e}")

    def _get_cache_key(self, article: Any) -> str:
        # Simple key: Title + URL hash.
        # In prod, maybe hash inputs. For now, string concat is fine for uniqueness.
        safe_url = article.url or "no_url"
        safe_title = article.title or "no_title"
        return f"{safe_title[:50]}_{safe_url[-50:]}".replace(" ", "_")

    def reset_cycle_metrics(self):
        """Call this at the start of a collection cycle."""
        self.cycle_start_time = time.time()
        self.llm_calls_count = 0
        self.heuristic_used_count = 0
        self.cache_hit_count = 0
        self.chunks_processed_count = 0
        self.prompt_chars_sent = 0
        self.is_llm_healthy = True
        self._consecutive_chunk_failures = 0
        if hasattr(self.llm, "check_health"):
            ok, reason = self.llm.check_health(timeout_seconds=2.0)
            if not ok:
                logger.warning(
                    "CognitiveScorer: LLM unreachable at cycle start ({}). Using heuristic fallback.",
                    reason,
                )
                self.is_llm_healthy = False
        logger.info("CognitiveScorer Cycle Start.")

    def get_cycle_telemetry(self) -> Dict[str, Any]:
        """Workload telemetry for the current cycle, no article content."""
        return {
            "llm_calls": self.llm_calls_count,
            "chunks_processed": self.chunks_processed_count,
            "cache_hits": self.cache_hit_count,
            "heuristic_used": self.heuristic_used_count,
            "prompt_chars_sent": self.prompt_chars_sent,
        }

    def _unavailable_reason(self) -> str:
        """Why the LLM is not being used right now (for the run report)."""
        if time.time() - self.cycle_start_time >= self.max_cycle_budget_sec:
            return "budget_exhausted"
        if not self.is_llm_healthy:
            return "llm_unhealthy"
        return "breaker_open"

    def _check_budget(self) -> bool:
        """Return True if we have budget left and the circuit breaker is not open."""
        if not self.is_llm_healthy:
            return False
        # Only honor the legacy global Ollama circuit breaker when the active
        # provider is NOT a multi-provider FallbackProvider chain (each chain
        # member tracks its own breaker/health).
        providers = getattr(self.llm, "providers", None)
        if not isinstance(providers, list) or len(providers) <= 1:
            limiter = LLMRateLimiter.get_instance()
            if limiter.circuit_breaker.is_open:
                logger.warning(
                    "CognitiveScorer: Circuit breaker OPEN — using heuristic fallback."
                )
                self.is_llm_healthy = False
                return False
        elapsed = time.time() - self.cycle_start_time
        return elapsed < self.max_cycle_budget_sec

    def _get_from_cache(self, key: str) -> Optional[Dict[str, Any]]:
        try:
            from contextlib import closing

            with closing(sqlite3.connect(_cache_db_path())) as conn:
                # Default read is not transactional but good practice to be consistent
                cursor = conn.execute(
                    "SELECT score, details, reasoning FROM cognitive_scores WHERE key=?",
                    (key,),
                )
                row = cursor.fetchone()
                if row:
                    return {
                        "score": row[0],
                        "details": json.loads(row[1]),
                        "reasoning": row[2] + " (Cached)",
                    }
        except sqlite3.Error as e:
            logger.debug(f"Cache read failed or table missing: {e}")
        return None

    def _save_to_cache(self, key: str, result: Dict[str, Any]):
        try:
            from contextlib import closing

            with closing(sqlite3.connect(_cache_db_path())) as conn:  # noqa: SIM117
                with conn:
                    conn.execute(
                        "INSERT OR REPLACE INTO cognitive_scores (key, score, details, reasoning) VALUES (?, ?, ?, ?)",
                        (
                            key,
                            result["score"],
                            json.dumps(result["details"]),
                            result.get("reasoning", ""),
                        ),
                    )
        except Exception as e:
            logger.warning(f"Cache write failed: {e}")

    def _get_batch_from_cache(self, keys: List[str]) -> Dict[str, Dict[str, Any]]:
        """Fetch many cache keys in a single SQLite connection (chunked IN query)."""
        if not keys:
            return {}
        if "_get_from_cache" in self.__dict__:
            out: Dict[str, Dict[str, Any]] = {}
            for key in keys:
                hit = self._get_from_cache(key)
                if hit is not None:
                    out[key] = hit
            return out
        unique_keys = list(dict.fromkeys(keys))
        found: Dict[str, Dict[str, Any]] = {}
        try:
            from contextlib import closing

            with closing(sqlite3.connect(_cache_db_path())) as conn:
                for start in range(0, len(unique_keys), 500):
                    batch = unique_keys[start : start + 500]
                    placeholders = ",".join("?" for _ in batch)
                    cursor = conn.execute(
                        f"SELECT key, score, details, reasoning FROM cognitive_scores WHERE key IN ({placeholders})",  # noqa: S608  # nosec B608 - parameterized placeholders only
                        batch,
                    )
                    for key, score, details, reasoning in cursor.fetchall():
                        found[key] = {
                            "score": score,
                            "details": json.loads(details),
                            "reasoning": f"{reasoning} (Cached)",
                        }
        except sqlite3.Error as e:
            logger.debug(f"Batch cache read failed or table missing: {e}")
        return found

    def _save_batch_to_cache(self, entries: List[tuple[str, Dict[str, Any]]]) -> None:
        """Persist a chunk of scored entries in one SQLite transaction."""
        if not entries:
            return
        if "_save_to_cache" in self.__dict__:
            for key, result in entries:
                self._save_to_cache(key, result)
            return
        rows = [
            (
                key,
                result["score"],
                json.dumps(result["details"]),
                result.get("reasoning", ""),
            )
            for key, result in entries
        ]
        try:
            from contextlib import closing

            with closing(sqlite3.connect(_cache_db_path())) as conn:  # noqa: SIM117
                with conn:
                    conn.executemany(
                        "INSERT OR REPLACE INTO cognitive_scores (key, score, details, reasoning) VALUES (?, ?, ?, ?)",
                        rows,
                    )
        except Exception as e:
            logger.warning(f"Batch cache write failed: {e}")

    async def score_batch_async(  # noqa: C901
        self,
        payload_list: List[Dict[str, Any]],
        *,
        phase: str = "scoring",
        allow_llm: bool = True,
    ) -> List[Dict[str, Any]]:
        """
        Batched Scoring entry point.
        Scores a list of articles using Hybrid Strategy.

        ``phase`` labels the run-report stage ("scoring" = first-time scoring of
        new articles, "rescoring" = periodic re-score of already-completed ones).
        ``allow_llm=False`` serves cache hits and scores the rest heuristically
        without calling the LLM (used for re-scoring, see ``[scoring]
        rescore_uses_llm``).
        """
        # 1. Prep
        results_map = {}  # map index -> result
        articles_to_process = []  # list of (index, article_obj)

        # 2. Check Cache first for all (batched single-connection lookup)
        prepared: List[tuple[int, Any, str]] = []
        for i, payload in enumerate(payload_list):
            article_data = payload.get("article", payload)

            # Ensure dates are parsed/defaulted
            for date_field in ["published_date", "collected_date"]:
                val = article_data.get(date_field)
                if isinstance(val, str):
                    try:  # noqa: SIM105
                        article_data[date_field] = datetime.fromisoformat(
                            val.replace("Z", "+00:00")
                        )
                    except (ValueError, TypeError):
                        pass

            if not article_data.get("collected_date"):
                article_data["collected_date"] = datetime.now(timezone.utc)

            art_obj = SafeNamespace(**article_data)
            prepared.append((i, art_obj, self._get_cache_key(art_obj)))

        cached_map = self._get_batch_from_cache([key for _, _, key in prepared])
        for i, art_obj, key in prepared:
            cached = cached_map.get(key)
            if cached:
                # Apply cache hit immediately
                self.cache_hit_count += 1
                llm_run_stats.record(phase, "cached")
                results_map[i] = self._finalize_score(
                    art_obj, cached, payload_list[i].get("source_config")
                )
            else:
                articles_to_process.append((i, art_obj))

        # 3. Process remaining items — chunked by item count/estimated size
        # (plan 036) instead of one unbounded prompt for the whole batch.
        if articles_to_process:
            use_llm = allow_llm and self._check_budget()

            if use_llm:
                for chunk in self._chunk_articles(articles_to_process):
                    if not self._check_budget():
                        # Budget/circuit breaker tripped mid-cycle: this
                        # chunk (and any remaining ones) fall back, but
                        # chunks already scored above are untouched.
                        llm_run_stats.record(
                            phase,
                            f"heuristic.{self._unavailable_reason()}",
                            len(chunk),
                        )
                        self._heuristic_fallback(chunk, payload_list, results_map)
                        continue

                    batch_inputs = [text for _, _, text in chunk]
                    self.chunks_processed_count += 1
                    self.prompt_chars_sent += sum(len(t) for t in batch_inputs)
                    llm_results = await self._call_llm_batch(batch_inputs)

                    if llm_results:
                        self._consecutive_chunk_failures = 0
                        # A parseable reply can still omit items: those get a
                        # zero-score placeholder (details.error) that is NOT
                        # LLM work and must not be cached as if it were.
                        incomplete = sum(
                            1
                            for r in llm_results
                            if isinstance(r.get("details"), dict)
                            and r["details"].get("error")
                        )
                        llm_run_stats.record(phase, "llm", len(chunk) - incomplete)
                        llm_run_stats.record(
                            phase, "heuristic.incomplete_response", incomplete
                        )
                        omitted = []
                        to_cache: List[tuple[str, Dict[str, Any]]] = []
                        for j, res in enumerate(llm_results):
                            original_idx, art, _ = chunk[j]

                            if isinstance(res.get("details"), dict) and res[
                                "details"
                            ].get("error"):
                                # Not answered by the LLM: score it heuristically
                                # (a real score, not the zero placeholder).
                                omitted.append(chunk[j])
                                continue

                            to_cache.append((self._get_cache_key(art), res))

                            results_map[original_idx] = self._finalize_score(
                                art,
                                res,
                                payload_list[original_idx].get("source_config"),
                            )
                        if to_cache:
                            self._save_batch_to_cache(to_cache)
                        if omitted:
                            self._heuristic_fallback(omitted, payload_list, results_map)
                    else:
                        # This chunk failed completely -> fall back to
                        # heuristic for just this chunk's articles; other
                        # (already-scored) chunks are not repeated.
                        self._consecutive_chunk_failures += 1
                        if (
                            self._consecutive_chunk_failures
                            >= self.max_consecutive_chunk_failures
                        ):
                            self.is_llm_healthy = False
                            logger.warning(
                                "CognitiveScorer: {} consecutive chunk failures — "
                                "using heuristics for the rest of the cycle.",
                                self._consecutive_chunk_failures,
                            )
                        llm_run_stats.record(
                            phase, "heuristic.chunk_failed", len(chunk)
                        )
                        self._heuristic_fallback(chunk, payload_list, results_map)
            else:
                llm_run_stats.record(
                    phase,
                    (
                        "heuristic.no_llm_by_policy"
                        if not allow_llm
                        else f"heuristic.{self._unavailable_reason()}"
                    ),
                    len(articles_to_process),
                )
                self._heuristic_fallback(
                    [(idx, art, None) for idx, art in articles_to_process],
                    payload_list,
                    results_map,
                )

        # 4. Reconstruct ordered list
        final_results = []
        for i in range(len(payload_list)):
            if i in results_map:
                final_results.append(results_map[i])
            else:
                logger.error(f"Missing result for index {i} in batch scoring")
                # Fallback for missing items
                final_results.append(
                    {
                        "final_score": 0.0,
                        "should_include": False,
                        "components": {},
                        "decision_label": "error",
                        "explanation": {"reasoning": "Missing from batch results"},
                    }
                )

        return final_results

    def _chunk_articles(self, articles_to_process):
        """Partition (idx, article) pairs into chunks bounded by both
        `max_prompt_items` and `max_prompt_chars`, preserving order.

        Each entry becomes (idx, article, prompt_text) so callers never
        recompute the prompt text. A single article whose own prompt text
        already exceeds `max_prompt_chars` still becomes its own
        (oversized) one-item chunk — it cannot be split further.
        """
        chunks = []
        current_chunk: list = []
        current_chars = 0

        for idx, art in articles_to_process:
            raw_content = art.content or ""
            content_mode = getattr(art, "content_mode", None) or "full_text"
            text = (
                f"Title: {art.title}\n"
                f"Source length: {len(raw_content)} chars | Mode: {content_mode}\n"
                f"Summary: {art.summary}\n"
                f"Content: {raw_content[:2000]}"
            )
            text_len = len(text)
            exceeds_items = len(current_chunk) >= self.max_prompt_items
            exceeds_chars = current_chunk and (
                current_chars + text_len > self.max_prompt_chars
            )

            if current_chunk and (exceeds_items or exceeds_chars):
                chunks.append(current_chunk)
                current_chunk = []
                current_chars = 0

            current_chunk.append((idx, art, text))
            current_chars += text_len

        if current_chunk:
            chunks.append(current_chunk)

        return chunks

    def _heuristic_fallback(self, chunk_entries, payload_list, results_map):
        """Score each (idx, article, ...) entry heuristically, in place."""
        for entry in chunk_entries:
            idx, art = entry[0], entry[1]
            if idx in results_map:
                continue

            self.heuristic_used_count += 1
            h_score = self.heuristic.calculate_score(cast(Article, art))
            res = {
                "score": h_score,
                "details": {"heuristic": True},
                "reasoning": "Heuristic fallback (Budget/LLM unavailable)",
            }
            results_map[idx] = self._finalize_score(
                art,
                res,
                payload_list[idx].get("source_config"),
                is_heuristic=True,
            )

    async def _call_llm_batch(
        self, inputs: List[str]
    ) -> Optional[List[Dict[str, Any]]]:
        """
        Call LLM with a batch of articles to calculate NQI metrics.
        """
        if not inputs:
            return []

        self.llm_calls_count += 1

        joined_inputs = ""
        for k, text in enumerate(inputs):
            joined_inputs += f"--- ITEM {k+1} ---\n{text}\n\n"

        system_prompt = (
            "You are a Senior Editor at 'Noticiencias', a science news platform for Latin America.\n"
            "Evaluate each item with scores (0-5):\n\n"
            "1. substance — Scientific rigor, data density, evidence depth. "
            "Findings backed by concrete data, clear methodology, named sources, and full context score high. "
            "Thin RSS abstracts (Mode: summary_only or Source length < 1500 chars), vague announcements, "
            "or rehashed press releases MUST score low (0-2).\n\n"
            "2. narrative — Storytelling potential, tension, wow factor. "
            "Would a curious person stop scrolling to read this? "
            "Breakthroughs, mysteries, surprising findings, and human-impact stories score high.\n\n"
            "3. relevance — Universal human interest OR direct LatAm connection. "
            "Health, environment, space, AI, and climate score high even without LatAm mentions. "
            "Direct LatAm connection (researchers, institutions, geography) is a bonus. "
            "Ask: 'Would a curious, educated person in Mexico City, Buenos Aires, or Bogotá want to share this?'\n"
            "CRITICAL: Judge strictly by the story's own substance and audience appeal — never favor or penalize an item "
            "based on the prestige or name of the outlet that published it. Score 0-1 on relevance for: "
            "commercial developer/software tutorials & corporate cloud guides "
            "(e.g., AWS, Azure, GCP, SageMaker, Bedrock, Kubernetes, DevOps, Terraform, SDKs, API gateways, deployment guides); "
            "US domestic/local politics, partisan debates, & court battles (e.g., Supreme Court rulings, election campaigns/results, "
            "Senate/House debates, GOP/Democrat/republican policy disputes); highly academic/niche theoretical ML/CS jargon "
            "(e.g., OOD generalization, mechanistic interpretability, sparse autoencoders, "
            "transformer architecture, mathematical proofs/theorems); narrow preclinical/molecular studies "
            "in rodents, amphibians, or cell cultures (e.g., single-receptor signaling, assay protocols, in-vitro screens without clear "
            "human or general-reader stakes); and hyper-local university campus/alumni events/fundraisers.\n\n"
            "4. credibility — Trustworthiness, lack of hype. "
            "Named institutions, DOIs, and measured language score high. "
            "Clickbait, 'miracle cure', and unsourced claims score low.\n\n"
            'Return a JSON Object: { "results": [ { "item_index": 1, "scores": {...} }, ... ] } '
            "with ONE result per item and NO explanatory text: per-item justification "
            "roughly doubled the output tokens (5100 -> 2800 per 20-item batch) and "
            "nothing downstream reads it."
        )

        try:
            # Use async generation from OllamaProvider, enforcing batch_timeout_sec
            call_kwargs: Dict[str, Any] = {}
            if isinstance(self.llm, FallbackProvider):
                # Give the chain the whole budget so each provider gets a fair
                # slice and failover fits; the outer wait_for is a safety net.
                call_kwargs["budget"] = self.batch_timeout_sec
            resp = await asyncio.wait_for(
                self.llm.generate_async(
                    joined_inputs, system=system_prompt, json_mode=True, **call_kwargs
                ),
                timeout=self.batch_timeout_sec + 5.0,
            )

            if not isinstance(resp, dict) or "results" not in resp:
                return None

            outputs = []
            res_list_obj = resp["results"]
            if not isinstance(res_list_obj, list):
                return None
            res_list = res_list_obj
            res_map = {r.get("item_index", i + 1): r for i, r in enumerate(res_list)}

            for i in range(len(inputs)):
                item_res = res_map.get(i + 1)
                if item_res and "scores" in item_res:
                    scores = item_res["scores"]

                    substance = float(scores.get("substance", 0))
                    narrative = float(scores.get("narrative", 0))
                    relevance = float(scores.get("relevance", 0))
                    credibility = float(scores.get("credibility", 0))

                    raw_nqi = (
                        substance * 0.35
                        + narrative * 0.30
                        + relevance * 0.20
                        + credibility * 0.15
                    )
                    norm_score = min(1.0, raw_nqi / 5.0)

                    details = scores.copy()
                    details["reasoning"] = item_res.get("reasoning", "")

                    outputs.append(
                        {
                            "score": norm_score,
                            "details": details,
                            "reasoning": item_res.get("reasoning", ""),
                        }
                    )
                else:
                    outputs.append(
                        {
                            "score": 0.0,
                            "details": {"error": "Missing in batch response"},
                            "reasoning": "Batch parsing error",
                        }
                    )
            return outputs

        except asyncio.TimeoutError:
            logger.warning(
                "CognitiveScorer: LLM batch timed out after {}s — using heuristic fallback.",
                self.batch_timeout_sec,
            )
            return None
        except Exception as e:
            logger.warning(f"Batch LLM failed: {e}")
            return None

    def _finalize_score(
        self, article, cognitive_res, source_config, is_heuristic=False
    ) -> Dict[str, Any]:
        """
        Combine metrics into Final NQI Score.
        Mapping NQI Dimensions to Config Keys to maintain schema compatibility:
        - content_quality     <-- Substance
        - engagement_potential <-- Narrative
        - recency             <-- Time Decay + Relevance (Hybrid)
        - source_credibility  <-- Source Reputation + Credibility (Hybrid)
        """

        # 1. Base Metrics from BasicScorer logic (outlet-neutral: no source prestige lookup)
        base_recency = self._calculate_recency_score(article)
        # base_content and base_engagement ignored if we have cognitive data

        # 2. Extract Cognitive Dimensions (Normalized 0-1)
        # If heuristic fallback, these come from HeuristicScorer (which already computed NQI)
        # If LLM, they come from "scores" dict.

        details = cognitive_res.get("details", {})

        if is_heuristic:
            # HeuristicScorer logic already fused everything into 'score'.
            # We can try to unpack if HeuristicScorer returned details?
            # Current HeuristicScorer returns float only.
            # So we trust the single score as the "Global NQI".
            # To fit the schema, we assign the global score to all comps or just use it.
            # Let's trust final_score directly.

            final_score = cognitive_res["score"]
            # Fill components with the same value for simplicity or re-calc heuristic components?
            # Re-running heuristic breakdowns is cheap.

            # Actually, to be clean, let's just assign:
            comp_substance = final_score
            comp_narrative = final_score
            comp_relevance = final_score
            comp_credibility = final_score

        else:
            # LLM output available
            # Normalize 0-5 to 0-1
            def to_norm(x):
                return min(1.0, float(x) / 5.0)

            comp_substance = to_norm(details.get("substance", 0))
            comp_narrative = to_norm(details.get("narrative", 0))
            comp_relevance = to_norm(details.get("relevance", 0))
            comp_credibility = to_norm(details.get("credibility", 0))

        # Deterministic keyword-based relevance adjustments
        title = str(getattr(article, "title", "") or "")
        summary = str(getattr(article, "summary", "") or "")
        content = str(getattr(article, "content", "") or "")
        text = f"{title} {summary} {content}".lower()

        has_latam = any(kw in text for kw in LATAM_KEYWORDS)
        has_low_val = any(kw in text for kw in LOW_VALUE_KEYWORDS)

        if has_low_val and not has_latam:
            comp_relevance = 0.0
        elif has_latam:
            comp_relevance = min(1.0, comp_relevance + 0.2)

        # 3. Hybrid Usage (Blending LLM with deterministic signals)

        # A. Substance (35%): Blend LLM Substance (0.8) with Data Density/Length?
        # For now, trust LLM if available.
        final_content_quality = comp_substance

        # B. Narrative (30%): Trust LLM Narrative.
        final_engagement = comp_narrative

        # C. Relevance (20%): Blend Time Decay (Recency) with Semantic Relevance
        # If article is old (low recency), it kills relevance.
        # If Relevance is low (no LatAm/boring), it lowers score.
        final_recency = (base_recency * 0.5) + (comp_relevance * 0.5)

        # D. Credibility: article-level content credibility only (no outlet prestige bias;
        # downstream fact-checking verifies veracity independently).
        final_source_cred = comp_credibility

        # 4. Final Weighted Sum using Config Weights
        # weights should be: content=0.35, engagement=0.30, recency=0.20, source=0.15
        final_score = (
            final_content_quality * self.weights["content_quality"]
            + final_engagement * self.weights["engagement_potential"]
            + final_recency * self.weights["recency"]
            + final_source_cred * self.weights["source_credibility"]
        )

        final_score = max(0.0, min(1.0, final_score))

        # Strict Relevance Gate: Cap final score if relevance is low (< 0.4)
        if comp_relevance < 0.4:
            final_score = min(final_score, 0.55)

        decision = "discard"
        if final_score >= 0.75:
            decision = "priority"
        elif final_score >= 0.60:
            decision = "publishable"

        return {
            "final_score": round(final_score, 4),
            "should_include": final_score >= 0.60,
            "decision_label": decision,
            "components": {
                "source_credibility": round(final_source_cred, 4),
                "recency": round(final_recency, 4),
                "content_quality": round(final_content_quality, 4),
                "engagement_potential": round(final_engagement, 4),
                "nqi_substance": round(comp_substance, 4),
                "nqi_narrative": round(comp_narrative, 4),
                "nqi_relevance": round(comp_relevance, 4),
                "nqi_credibility": round(comp_credibility, 4),
            },
            "cognitive_details": details,
            "weights": self.weights.copy(),
            "explanation": self._generate_cognitive_explanation(
                article,
                final_score,
                final_source_cred,
                final_recency,
                final_content_quality,
                final_engagement,
                cognitive_res,
            ),
            "version": self.version,
            "calculated_at": datetime.now(timezone.utc).isoformat(),
        }

    def _generate_cognitive_explanation(
        self, article, final, source, recency, content, engagement, cognitive_res
    ):
        return {
            "overall_assessment": self._get_overall_assessment(final),
            "reasoning": cognitive_res.get("reasoning", ""),
        }

    # Override single score for compatibility (if called directly)
    def score_article(
        self, article: Article, source_config: Dict[str, Any] | None = None
    ) -> Dict[str, Any]:
        # Synchronous single item score - usually NOT used if batching enabled
        # But implemented for safety.
        # Use cache or heuristic fallback immediately to avoid blocking if LLM needed?
        # Or try LLM?
        # Let's try LLM if healthy.
        key = self._get_cache_key(article)
        cached = self._get_from_cache(key)
        if cached:
            return self._finalize_score(article, cached, source_config)

        if self._check_budget():
            # Try single LLM call ... reuse logic from original class ...
            # For now, just fallback to heuristic to encourage batching usage.
            pass

        # Fallback
        h_score = self.heuristic.calculate_score(article)
        res = {
            "score": h_score,
            "details": {"heuristic": True},
            "reasoning": "Single-item Fallback",
        }
        return self._finalize_score(article, res, source_config, is_heuristic=True)
