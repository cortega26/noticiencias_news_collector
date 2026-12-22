"""Declarative configuration schema for Noticiencias."""

from __future__ import annotations

import re
from contextlib import suppress
from pathlib import Path
from typing import Any, Dict, Iterable, List, Literal, Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeInt,
    PositiveFloat,
    PositiveInt,
    PrivateAttr,
    field_validator,
    model_validator,
)


class SchemaError(ValueError):
    """Raised when the configuration schema definition is invalid."""


class StrictModel(BaseModel):
    """Base model enforcing strict validation rules."""

    model_config = ConfigDict(
        populate_by_name=True,
        extra="forbid",
        validate_assignment=True,
        str_strip_whitespace=True,
    )


class AppSettings(StrictModel):
    """Top-level runtime metadata."""

    environment: str = Field(
        default="development",
        description="Normalized deployment environment name.",
        examples=["production"],
    )
    debug: bool = Field(
        default=False,
        description="When true, enables verbose logging and relaxed guards.",
    )
    timezone: str = Field(
        default="UTC",
        description="Default timezone for user-facing timestamps.",
        examples=["America/Santiago"],
    )
    editorial_mode: str = Field(
        default="standard",
        description="Editorial rigor level: velocity, standard, or strict.",
        examples=["standard"],
    )
    policy_integrity_mode: str = Field(
        default="enforced",
        description="Policy integrity check behavior: enforced, warn, or disabled.",
        examples=["enforced", "disabled"],
    )

    @field_validator("environment")
    @classmethod
    def _normalize_environment(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"development", "production", "staging", "test"}:
            raise ValueError(
                "environment must be one of: development, staging, production, test"
            )
        return normalized


_PROJECT_ROOT = Path(__file__).resolve().parent.parent


class PathsConfig(StrictModel):
    """Filesystem layout settings."""

    data_dir: Path = Field(
        default=Path("data"),
        description="Root directory for persistent runtime artefacts.",
        examples=["/var/lib/noticiencias"],
    )
    logs_dir: Path = Field(
        default=Path("logs"),
        description="Directory where operational logs are written.",
        examples=["/var/log/noticiencias"],
    )
    dlq_dir: Path = Field(
        default=Path("dlq"),
        description="Storage directory for dead-letter queue payloads.",
    )

    @model_validator(mode="after")
    def _ensure_child_paths(self) -> "PathsConfig":
        """Resolve relative directories against the repository root."""

        if self.data_dir.is_absolute():
            base = self.data_dir
        else:
            base = (_PROJECT_ROOT / self.data_dir).resolve()
        object.__setattr__(self, "data_dir", base)
        if self.logs_dir.is_absolute():
            logs = self.logs_dir
        else:
            logs = (base / self.logs_dir).resolve()
        if self.dlq_dir.is_absolute():
            dlq = self.dlq_dir
        else:
            dlq = (base / self.dlq_dir).resolve()
        object.__setattr__(self, "logs_dir", logs)
        object.__setattr__(self, "dlq_dir", dlq)
        return self


class DatabaseConfig(StrictModel):
    """Database connectivity parameters."""

    driver: str = Field(
        default="sqlite",
        description="Database backend driver to use.",
        examples=["postgresql"],
    )
    path: Optional[Path] = Field(
        default=Path("data/news.db"),
        description="Filesystem path for SQLite database files.",
    )
    host: Optional[str] = Field(
        default=None,
        description="Hostname for the SQL server when using a network backend.",
        examples=["db.internal"],
    )
    port: Optional[int] = Field(
        default=None,
        description="TCP port for the SQL server backend.",
        examples=[5432],
    )
    name: str = Field(
        default="noticiencias",
        description="Database name or schema.",  # noqa: E501
    )
    user: Optional[str] = Field(
        default=None,
        description="Database username for authenticated connections.",
    )
    password: Optional[str] = Field(
        default=None,
        description="Database password; treated as secret.",
    )
    sslmode: Optional[str] = Field(
        default=None,
        description="libpq-compatible SSL mode string for PostgreSQL.",
    )
    connect_timeout: PositiveInt = Field(
        default=10, description="Seconds to wait when establishing a connection."
    )
    statement_timeout: PositiveInt = Field(
        default=30_000,
        description="Maximum execution time for SQL statements (ms).",
    )
    pool_size: PositiveInt = Field(
        default=10, description="Number of persistent connections per worker."
    )
    max_overflow: PositiveInt = Field(
        default=5,
        description="How many extra connections can be opened temporarily.",
    )
    pool_timeout: PositiveInt = Field(
        default=30,
        description="Seconds to wait when the pool is exhausted before failing.",
    )
    pool_recycle: PositiveInt = Field(
        default=1_800,
        description="Seconds after which pooled connections are recycled.",
    )

    @field_validator("host", "user", "password", "sslmode", mode="before")
    @classmethod
    def _blank_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("port", mode="before")
    @classmethod
    def _normalize_port(cls, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return None
            if not text.isdigit():
                raise ValueError("port must be a positive integer")
            return int(text)
        return value

    @model_validator(mode="after")
    def _validate_backend(self) -> "DatabaseConfig":
        driver = self.driver.lower()
        if driver not in {"sqlite", "postgresql"}:
            raise ValueError("driver must be either 'sqlite' or 'postgresql'")
        if driver == "sqlite":
            if not self.path:
                raise ValueError("SQLite configuration requires a file path")
        else:
            missing: list[str] = []
            for field_name in ("host", "port", "user"):
                if getattr(self, field_name) in (None, ""):
                    missing.append(field_name)
            if missing:
                raise ValueError(
                    "PostgreSQL configuration requires fields: " + ", ".join(missing)
                )
            if self.port is not None and self.port <= 0:
                raise ValueError("Database port must be a positive integer")
        return self


class CollectionConfig(StrictModel):
    """News collection behaviour parameters."""

    collection_interval_hours: PositiveInt = Field(
        default=6,
        description="Interval between collector runs in hours.",
    )
    request_timeout_seconds: PositiveInt = Field(
        default=30,
        description="HTTP request timeout used by collectors.",
    )
    async_enabled: bool = Field(
        default=False, description="Enable asyncio-based fetchers when available."
    )
    max_concurrent_requests: PositiveInt = Field(
        default=8,
        description=(
            "RESERVED, no live consumer (plan 110): per-request politeness "
            "is enforced by rate_limiting delays, fan-out by "
            "max_concurrent_sources. Do not tune; wire a consumer first."
        ),
    )
    max_concurrent_sources: PositiveInt = Field(
        default=10,
        description="Cap on sources collected concurrently during async fan-out.",
    )
    max_articles_per_source: PositiveInt = Field(
        default=50,
        description="Cap on articles per source per run.",
    )
    recent_days_threshold: PositiveInt = Field(
        default=30,
        description=(
            "Collection age cutoff in days: items published earlier are not "
            "fetched, enriched or admitted. The effective cutoff is the smaller "
            "of this and scoring.candidate_max_age_days."
        ),
    )
    user_agent: str = Field(
        # Use a standard browser UA to minimize 403 blocks from sites like Cell/Phys.org
        default="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        description="HTTP User-Agent header sent to providers.",
    )
    canonicalization_cache_size: NonNegativeInt = Field(
        default=2048,
        description="LRU cache size for canonical URLs; set to 0 to disable caching.",
    )
    source_timeout_seconds: PositiveInt = Field(
        default=300,
        description="Total soft timeout per source (includes fetch, parse, enrichment).",
    )
    manual_ingest_source_credibility: float = Field(
        default=0.5,
        ge=0.0,
        le=1.0,
        description="Credibility score assigned to auto-created manual-ingest sources.",
    )
    manual_ingest_source_tier: str = Field(
        default="D",
        description='Tier assigned to auto-created manual-ingest sources ("D" = manual/restricted).',
    )
    manual_ingest_min_words: PositiveInt = Field(
        default=80,
        description="Minimum narrative words required for a manual-ingest article.",
    )
    manual_ingest_summary_min_words: PositiveInt = Field(
        default=40,
        description="Minimum narrative words for summary-only manual ingest (no full text).",
    )

    @field_validator("manual_ingest_source_tier")
    @classmethod
    def _normalize_manual_ingest_tier(cls, value: str) -> str:
        normalized = value.strip().upper()
        if normalized not in {"A", "B", "C", "D"}:
            raise ValueError("manual_ingest_source_tier must be one of: A, B, C, D")
        return normalized


class RateLimitingConfig(StrictModel):
    """Request throttling configuration."""

    delay_between_requests_seconds: PositiveFloat = Field(
        default=1.0,
        description="Base delay enforced between requests to the same source.",
    )
    domain_default_delay_seconds: PositiveFloat = Field(
        default=1.0,
        description="Fallback delay applied when a domain has no override.",
    )
    domain_overrides: Dict[str, PositiveFloat] = Field(
        default_factory=lambda: {
            "export.arxiv.org": 20.0,
            "arxiv.org": 20.0,
            "www.reddit.com": 30.0,
            "reddit.com": 30.0,
        },
        description="Per-domain throttle overrides in seconds.",
    )
    max_retries: PositiveInt = Field(
        default=3, description="Maximum number of retry attempts per request."
    )
    retry_delay_seconds: PositiveFloat = Field(
        default=1.0,
        description="Initial delay between retries, subject to backoff.",
    )
    backoff_base: PositiveFloat = Field(
        default=0.5,
        description="Base factor for exponential backoff.",  # noqa: E501
    )
    backoff_max: PositiveFloat = Field(
        default=10.0,
        description="Maximum jitter-free delay enforced by backoff.",
    )
    jitter_max: PositiveFloat = Field(
        default=0.3, description="Maximum random jitter added to delays."
    )


class RobotsConfig(StrictModel):
    """Robots.txt compliance toggles."""

    respect_robots: bool = Field(
        # Set to False to bypass robots.txt blocks on Reddit/Arxiv per user request
        default=False,
        description="Honor robots.txt directives when collecting.",
    )
    cache_ttl_seconds: PositiveInt = Field(
        default=3_600,
        description="Seconds to cache robots.txt fetch results.",
    )


class DedupConfig(StrictModel):
    """Document deduplication behaviour."""

    simhash_threshold: PositiveInt = Field(
        default=10, description="Maximum allowed SimHash distance for duplicates."
    )
    simhash_candidate_window: PositiveInt = Field(
        default=500, description="Window size for near-duplicate candidate search."
    )


class WeightsConfig(StrictModel):
    """Helper model storing scoring weights."""

    source_credibility: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Weight applied to source trustworthiness scoring feature (0.0 = outlet-neutral ranking).",
    )
    recency: float = Field(
        default=0.20,
        ge=0.0,
        le=1.0,
        description="Weight for publication recency component.",
    )
    content_quality: float = Field(
        default=0.40,
        ge=0.0,
        le=1.0,
        description="Weight for content quality heuristics.",
    )
    engagement_potential: float = Field(
        default=0.40,
        ge=0.0,
        le=1.0,
        description="Weight for predicted audience engagement.",
    )

    @model_validator(mode="after")
    def _check_sum(self) -> "WeightsConfig":
        total = (
            self.source_credibility
            + self.recency
            + self.content_quality
            + self.engagement_potential
        )
        if abs(total - 1.0) > 0.01:
            raise ValueError("Weights must sum to approximately 1.0")
        return self


class FeatureWeightsConfig(StrictModel):
    """Detailed feature weights for advanced scorer."""

    source_credibility: float = Field(default=0.0, ge=0.0, le=1.0)
    freshness: float = Field(default=0.25, ge=0.0, le=1.0)
    content_quality: float = Field(default=0.40, ge=0.0, le=1.0)
    engagement: float = Field(default=0.35, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _check_sum(self) -> "FeatureWeightsConfig":
        total = (
            self.source_credibility
            + self.freshness
            + self.content_quality
            + self.engagement
        )
        if abs(total - 1.0) > 0.01:
            raise ValueError("Feature weights must sum to approximately 1.0")
        return self


class FreshnessConfig(StrictModel):
    """Freshness decay parameters."""

    half_life_hours: PositiveFloat = Field(default=18.0)
    max_decay_hours: PositiveFloat = Field(default=168.0)


class DiversityPenaltyConfig(StrictModel):
    """Penalty parameters for diversity adjustments."""

    weight: float = Field(default=0.15, ge=0.0, le=1.0)
    max_penalty: float = Field(default=0.30, ge=0.0, le=1.0)


class ContentQualityWeights(StrictModel):
    """Nested weights for content quality heuristics."""

    title: float = Field(default=0.4, ge=0.0, le=1.0)
    summary: float = Field(default=0.4, ge=0.0, le=1.0)
    entity: float = Field(default=0.2, ge=0.0, le=1.0)


class ContentQualityHeuristics(StrictModel):
    """Heuristics for content quality scoring."""

    title_length_divisor: PositiveFloat = Field(default=120.0)
    summary_length_divisor: PositiveFloat = Field(default=400.0)
    entity_target_count: PositiveFloat = Field(default=5.0)
    weights: ContentQualityWeights = Field(default_factory=ContentQualityWeights)


class SentimentScores(StrictModel):
    """Sentiment scoring weights for engagement heuristics."""

    positive: float = Field(default=0.7, ge=0.0, le=1.0)
    negative: float = Field(default=0.6, ge=0.0, le=1.0)
    neutral: float = Field(default=0.5, ge=0.0, le=1.0)


class EngagementHeuristics(StrictModel):
    """Heuristics for engagement potential scoring."""

    sentiment_scores: SentimentScores = Field(default_factory=SentimentScores)
    fallback_sentiment: float = Field(default=0.5, ge=0.0, le=1.0)
    word_count_divisor: PositiveFloat = Field(default=800.0)
    external_weight: float = Field(default=0.6, ge=0.0, le=1.0)
    length_weight: float = Field(default=0.4, ge=0.0, le=1.0)


class ScoringConfig(StrictModel):
    """Scoring engine parameters."""

    weights: WeightsConfig = Field(default_factory=WeightsConfig)
    feature_weights: FeatureWeightsConfig = Field(default_factory=FeatureWeightsConfig)
    daily_top_count: PositiveInt = Field(
        default=10, description="Number of articles promoted per day."
    )
    minimum_score: float = Field(
        default=0.3,
        ge=0.0,
        le=1.0,
        description="Minimum score required for surfacing an article.",
    )
    mode: str = Field(
        default="advanced",
        description="Active scoring pipeline variant (basic|advanced).",
        examples=["basic"],
    )
    workers: PositiveInt = Field(
        default=4,
        le=64,
        description=(
            "Max concurrent scoring workers. Also used as the bounded "
            "fallback-concurrency limit for per-article scoring when the "
            "scorer has no batch method (plan 036)."
        ),
    )
    freshness: FreshnessConfig = Field(default_factory=FreshnessConfig)
    diversity_penalty: DiversityPenaltyConfig = Field(
        default_factory=DiversityPenaltyConfig
    )
    content_quality_heuristics: ContentQualityHeuristics = Field(
        default_factory=ContentQualityHeuristics
    )
    engagement_heuristics: EngagementHeuristics = Field(
        default_factory=EngagementHeuristics
    )
    reranker_seed: PositiveInt = Field(default=1_337)
    source_cap_percentage: float = Field(default=0.5, ge=0.0, le=1.0)
    topic_cap_percentage: float = Field(default=0.6, ge=0.0, le=1.0)
    category_cap_percentage: float = Field(default=0.35, ge=0.0, le=1.0)
    llm_model: str = Field(
        default="qwen2.5:32b",
        description="Ollama model to use for cognitive scoring.",
        examples=["qwen2.5:14b", "qwen2.5:32b"],
    )
    rescore_days_back: PositiveInt = Field(
        default=14,
        description="Lookback window in days to re-score completed unpublished articles.",
    )
    llm_cycle_budget_seconds: PositiveInt = Field(
        default=600,
        description=(
            "Total wall-clock seconds the cognitive scorer may spend on LLM "
            "batches per cycle; once spent, remaining items are scored "
            "heuristically (reported as heuristic.budget_exhausted). A 20-item "
            "batch takes ~5-25 s on the free tiers and Groq refills its token "
            "cap at ~3 batches/min, so ~370 items need several minutes."
        ),
    )
    candidate_max_age_days: PositiveInt = Field(
        default=30,
        description=(
            "Maximum age in days of an article's reference date "
            "(published_date, else collected_date) for it to remain a "
            "candidate. Applied by candidate/selection/export queries and "
            "by the recency decay tail, which reaches 0.0 exactly at this "
            "cutoff."
        ),
    )
    page_size: PositiveInt = Field(
        default=200,
        le=5000,
        description=(
            "Number of articles fetched per repository page during a "
            "scoring cycle, instead of loading the entire pending/rescore "
            "backlog into memory at once."
        ),
    )
    max_prompt_items: PositiveInt = Field(
        default=20,
        le=200,
        description=(
            "Max articles bundled into a single CognitiveScorer LLM prompt "
            "chunk. Provider context limits cannot be reliably determined "
            "without a live model probe, so this is a conservative, "
            "documented estimate rather than a measured limit."
        ),
    )
    max_prompt_chars: PositiveInt = Field(
        default=16000,
        ge=1000,
        le=200000,
        description=(
            "Estimated max total characters per CognitiveScorer LLM prompt "
            "chunk (sum of each article's own truncated prompt text). A "
            "chunk closes when the next item would exceed this bound or "
            "max_prompt_items, whichever comes first."
        ),
    )
    rescore_uses_llm: bool = Field(
        default=False,
        description=(
            "Whether re-scoring of already-completed articles may call the LLM. "
            "Off by default: re-scores are ~80% of a cycle's items, only LLM "
            "results are cached, and their cognitive part is served from the "
            "cache or scored heuristically; the LLM capacity goes to new "
            "articles. Turn on to also upgrade heuristic-scored items."
        ),
    )
    cycle_item_budget: Optional[PositiveInt] = Field(
        default=None,
        le=1_000_000,
        description=(
            "Optional cap on total articles processed by one scoring "
            "cycle, across both the pending and rescore sources. None "
            "means unbounded-by-budget (still bounded by page_size, one "
            "page at a time)."
        ),
    )


class TextProcessingConfig(StrictModel):
    """Text normalization options."""

    supported_languages: List[str] = Field(
        default_factory=lambda: ["en", "es", "pt", "fr"],
        description="Languages supported by NLP routines.",
    )
    min_content_length: PositiveInt = Field(
        default=750,
        description="Minimum number of characters required for an article.",
    )
    max_headline_retries: NonNegativeInt = Field(
        default=2,
        description=(
            "Headline-critic regeneration attempts (0 disables the critic "
            "retry loop). Each attempt costs two LLM calls (generate + "
            "critic); the critic verdict is advisory at exhaustion, so "
            "lowering this trades headline quality for latency/cost."
        ),
    )
    boost_keywords: List[str] = Field(
        default_factory=lambda: [
            "breakthrough",
            "discovery",
            "research",
            "study",
            "clinical trial",
            "peer-reviewed",
            "published",
            "journal",
            "university",
            "scientists",
            "artificial intelligence",
            "machine learning",
            "climate change",
            "medical",
            "technology",
            "innovation",
            "Nobel",
            "FDA approved",
        ],
        description="Keywords boosting article relevance.",
    )
    penalty_keywords: List[str] = Field(
        default_factory=lambda: [
            "shocking",
            "you won't believe",
            "doctors hate",
            "miracle cure",
            "secret",
            "conspiracy",
            "hoax",
            "fake news",
        ],
        description=(
            "Keywords penalizing credibility (clickbait). Currently has no "
            "consumer: its previous consumer was a dead code path in "
            "BaseCollector that was never actually invoked on the real save "
            "path (removed by plan 034, centralize article admission). "
            "Admission is now structural-only (title/content length); "
            "reintroducing keyword-based rejection or wiring this into "
            "scoring both need a deliberate, characterized decision, not an "
            "incidental reconnection."
        ),
    )


class SentimentLanguageLexicon(StrictModel):
    """Language specific sentiment keywords."""

    positive: List[str] = Field(default_factory=list)
    negative: List[str] = Field(default_factory=list)


class SentimentLexicon(StrictModel):
    """Lexicon entries for sentiment scoring."""

    shared_positive: List[str] = Field(default_factory=list)
    shared_negative: List[str] = Field(default_factory=list)
    languages: Dict[str, SentimentLanguageLexicon] = Field(default_factory=dict)


class SentimentConfig(StrictModel):
    """Sentiment detection configuration."""

    default: str = Field(default="neutral")
    tie_breaker: str = Field(default="neutral")
    lexicon: SentimentLexicon = Field(default_factory=SentimentLexicon)


class TopicConfig(StrictModel):
    """Topic classification keywords."""

    keywords: Dict[str, List[str]] = Field(default_factory=dict)


class EntityPattern(StrictModel):
    """Entity pattern definition."""

    label: str = Field(default="MISC")
    pattern: str = Field(..., min_length=1)
    alias: Optional[str] = Field(default=None)
    case_sensitive: bool = Field(default=False)


class EntityPatterns(StrictModel):
    """Entity pattern collections."""

    entries: Dict[str, List[EntityPattern]] = Field(default_factory=dict)


class ModelConfig(StrictModel):
    """Per-model enrichment configuration."""

    version: str = Field(default="2025.02-pattern-v1")
    provider: str = Field(default="pattern")
    languages: List[str] = Field(default_factory=lambda: ["en", "es", "pt", "fr"])
    default_language: str = Field(default="en")
    default_topic: str = Field(default="general")
    entities: EntityPatterns = Field(default_factory=EntityPatterns)
    topics: Dict[str, TopicConfig] = Field(default_factory=dict)
    sentiment: SentimentConfig = Field(default_factory=SentimentConfig)


class EnrichmentConfig(StrictModel):
    """Configuration for the enrichment pipeline."""

    default_model: str = Field(default="pattern_v1")
    analysis_cache_size: PositiveInt = Field(default=512)
    result_cache_size: PositiveInt = Field(default=256)
    host_min_interval_seconds: float = Field(
        default=1.5,
        ge=0,
        description=(
            "Minimum seconds between consecutive article-page fetches to "
            "the same host (per-host politeness interval, plan 116). "
            "0 disables interval pacing."
        ),
    )
    host_max_concurrency: NonNegativeInt = Field(
        default=1,
        description=(
            "Max concurrent article-page fetches per host (plan 116). "
            "1 = strictly sequential per host; 0 = uncapped."
        ),
    )
    models: Dict[str, ModelConfig] = Field(default_factory=dict)


class NewsConfig(StrictModel):
    """Presentation-layer settings."""

    max_items: PositiveInt = Field(
        default=50,
        description="Maximum number of articles served per request.",
    )
    default_language: str = Field(
        default="es",
        description="Default language when none is specified by the user.",
        examples=["en"],
    )


class LoggingConfig(StrictModel):
    """Logging subsystem configuration."""

    level: str = Field(
        default="INFO",
        description="Minimum log level captured by the collector logger.",
        examples=["DEBUG"],
    )
    file_path: Path = Field(
        default=Path("data/logs/collector.log"),
        description="Absolute path of the rotating log file.",
    )
    max_file_size_mb: PositiveInt = Field(
        default=10,
        description="Maximum size per log file before rotation (MiB).",
    )
    retention_days: PositiveInt = Field(
        default=30,
        description="Number of days to keep rotated log files.",
    )
    format: str = Field(
        default="{time:YYYY-MM-DD HH:mm:ss} | {level:<8} | {name}:{line} | {message}",
        description="Log formatting template compatible with structlog/loguru.",
    )

    @model_validator(mode="after")
    def _resolve_path(self) -> "LoggingConfig":
        if not self.file_path.is_absolute():
            self.file_path = self.file_path.resolve()
        return self


class GitHubConfig(StrictModel):
    """GitHub integration settings."""

    token: Optional[str] = Field(
        default=None,
        description="Personal Access Token for GitHub API.",
    )
    user_name: str = Field(
        default="Noticiencias Bot",
        description="Git user.name for commits.",
    )
    user_email: str = Field(
        default="bot@noticiencias.com",
        description="Git user.email for commits.",
    )
    source_repo_url: str = Field(
        default="https://github.com/cortega26/noticiencias_news_collector",
        description="URL of the source content repository.",
    )
    target_repo_url: str = Field(
        default="https://github.com/cortega26/noticiencias",
        description="URL of the target publishing repository.",
    )

    @field_validator("token", mode="before")
    @classmethod
    def _blank_to_none(cls, v):
        if v == "":
            return None
        return v


class OllamaConfig(StrictModel):
    """Ollama LLM settings."""

    api_url: str = Field(
        default="http://localhost:11434",
        description="Base URL for the Ollama API.",
    )
    model: str = Field(
        default="qwen3-next:80b-a3b-instruct-q4_K_M",
        description="Model tag to use for generation.",
    )
    timeout: PositiveInt = Field(
        default=300,
        description="Request timeout in seconds.",
    )
    num_ctx: PositiveInt = Field(
        default=32768,
        description=(
            "Plan 227: context window sent to Ollama. 8192 truncated full "
            "editorial prompts (system + source + draft)."
        ),
    )
    think: bool = Field(
        default=False,
        description=(
            "Plan 227: let thinking models (qwen3.5+) reason before answering. "
            "Off: on CPU (~10 tok/s) hidden reasoning multiplies latency."
        ),
    )
    translator_model: Optional[str] = Field(
        default=None,
        description="Model override for translation phase.",
    )
    editor_model: Optional[str] = Field(
        default=None,
        description="Model override for editorial phase.",
    )
    headlines_model: Optional[str] = Field(
        default=None,
        description="Model override for headlines phase.",
    )
    enrichment_model: Optional[str] = Field(
        default=None,
        description="Model override for enrichment phase (Stage 6).",
    )
    fact_check_model: Optional[str] = Field(
        default=None,
        description=(
            "Model override for the Stage 7 fact-check verification phase. "
            "Deliberately intended to be a different model than editor_model "
            "(independent verification). Defaults to editor_model's resolved "
            "value when unset."
        ),
    )

    @field_validator(
        "model",
        "translator_model",
        "editor_model",
        "headlines_model",
        "enrichment_model",
        "fact_check_model",
    )
    @classmethod
    def _validate_model_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        # Allowlist regex: alphanum starting char, then allow . : - _
        # Max length 128
        pattern = r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}$"
        if not re.match(pattern, v):
            raise ValueError(
                f"Invalid model name '{v}'. Must start with alphanumeric and only contain [a-zA-Z0-9_.:-], max 128 chars."
            )
        return v


_VALID_GEMINI_THINKING_LEVELS = ("MINIMAL", "LOW", "MEDIUM", "HIGH", "XHIGH")


def _normalize_gemini_thinking_level(v: Any) -> Optional[str]:
    if v is None:
        return None
    if not isinstance(v, str):
        raise ValueError("thinking_level must be a string")
    normalized = v.strip().upper()
    if not normalized:
        return None
    if normalized not in _VALID_GEMINI_THINKING_LEVELS:
        raise ValueError(
            f"Invalid Gemini thinking_level '{v}'. Must be one of: "
            + ", ".join(_VALID_GEMINI_THINKING_LEVELS)
        )
    return normalized


class GeminiPurposeProfile(StrictModel):
    """Per-purpose model and reasoning override for Gemini."""

    model: Optional[str] = Field(
        default=None,
        description="Optional Gemini model override for this purpose.",
    )
    thinking_level: Optional[str] = Field(
        default=None,
        description="Optional Gemini thinkingLevel (MINIMAL, LOW, MEDIUM, HIGH, XHIGH).",
    )
    max_tokens: Optional[PositiveInt] = Field(
        default=None,
        description="Optional maxOutputTokens override for this purpose.",
    )

    @field_validator("model", mode="before")
    @classmethod
    def _blank_model_to_none(cls, v: Any) -> Any:
        if isinstance(v, str) and not v.strip():
            return None
        return v

    @field_validator("thinking_level", mode="before")
    @classmethod
    def _validate_thinking_level(cls, v: Any) -> Optional[str]:
        return _normalize_gemini_thinking_level(v)


class GeminiConfig(StrictModel):
    """Gemini LLM settings."""

    api_key: Optional[str] = Field(
        default=None,
        description="Google AI Studio API Key.",
    )
    model: str = Field(
        default="gemini-2.5-flash",
        description="Model identifier to use for generation.",
    )
    timeout: PositiveInt = Field(
        default=300,
        description="Request timeout in seconds.",
    )
    thinking_level: Optional[str] = Field(
        default=None,
        description="Default Gemini thinkingLevel (MINIMAL, LOW, MEDIUM, HIGH, XHIGH).",
    )
    max_tokens: Optional[PositiveInt] = Field(
        default=None,
        description="Default maxOutputTokens sent in generationConfig when set.",
    )
    purposes: Dict[str, GeminiPurposeProfile] = Field(
        default_factory=dict,
        description=(
            "Per-purpose Gemini overrides (model, thinking_level, max_tokens), "
            "keyed by purpose label (e.g. 'editing', 'editorial_critic', 'fact_check')."
        ),
    )

    @field_validator("api_key", mode="before")
    @classmethod
    def _blank_to_none(cls, v):
        if v == "":
            return None
        return v

    @field_validator("thinking_level", mode="before")
    @classmethod
    def _validate_thinking_level(cls, v: Any) -> Optional[str]:
        return _normalize_gemini_thinking_level(v)


class NvidiaConfig(StrictModel):
    """NVIDIA NIM LLM settings (OpenAI-compatible API)."""

    api_key: Optional[str] = Field(
        default=None,
        description="NVIDIA API key from build.nvidia.com.",
    )
    model: str = Field(
        default="nvidia/nemotron-3-super-120b-a12b",
        description=(
            "NVIDIA NIM model identifier (e.g. 'nvidia/nemotron-3-super-120b-a12b')."
        ),
    )
    base_url: str = Field(
        default="https://integrate.api.nvidia.com/v1",
        description="Base URL for the NVIDIA NIM API.",
    )
    timeout: PositiveInt = Field(
        default=300,
        description="Request timeout in seconds.",
    )
    max_tokens: PositiveInt = Field(
        default=4096,
        description="Maximum number of tokens to generate per request.",
    )
    degraded_failure_threshold: PositiveInt = Field(
        default=2,
        description=(
            "Consecutive LLM failures before the NVIDIA provider is marked "
            "degraded and skipped by the fallback chain."
        ),
    )
    degraded_cooldown_seconds: PositiveFloat = Field(
        default=300.0,
        description=(
            "Seconds the provider stays degraded before a health probe "
            "is allowed to re-arm it."
        ),
    )
    degraded_probe_timeout_seconds: PositiveFloat = Field(
        default=5.0,
        description="Timeout used for the health probe that re-arms a degraded provider.",
    )
    degraded_window_size: PositiveInt = Field(
        default=5,
        description=(
            "Number of most-recent LLM call outcomes to track when deciding "
            "whether to mark the NVIDIA provider degraded. A provider is "
            "marked degraded once `degraded_failure_threshold` failures "
            "appear within this window — not only on strictly consecutive "
            "failures."
        ),
    )
    slow_response_seconds: Optional[float] = Field(
        default=60.0,
        description=(
            "Treat successful responses at or above this many seconds as "
            "degradation signals (counted in the same window as failures, "
            "with the same threshold). Guards against slow-but-successful "
            "endpoints that never trip the error-based mechanism. Set to 0 "
            "or empty to disable latency-based degradation."
        ),
    )
    purpose_extra_body: Dict[str, Dict[str, Any]] = Field(
        default_factory=dict,
        description=(
            "Per-purpose top-level request fields merged into NVIDIA calls "
            "(never overriding model/messages/stream), keyed by the purpose "
            "label (e.g. 'prescoring'). Used to lower NIM reasoning effort for "
            "cheap selection tasks while editing keeps full reasoning."
        ),
    )

    @field_validator("api_key", mode="before")
    @classmethod
    def _blank_to_none(cls, v):
        if v == "":
            return None
        return v

    @field_validator("model", mode="before")
    @classmethod
    def _validate_nvidia_model(cls, v: str) -> str:
        import re

        # NVIDIA models follow <org>/<model-name> or plain <model-name> format.
        # Allow letters, numbers, '.', '-', '_', '/' — no colons (Ollama tags).
        pattern = r"^[a-zA-Z0-9][a-zA-Z0-9._/-]{0,127}$"
        if not re.match(pattern, v):
            raise ValueError(
                f"Invalid NVIDIA model name '{v}'. Must start with alphanumeric and "
                "only contain [a-zA-Z0-9._/-], max 128 chars. "
                "Example: 'qwen/qwen3-235b-a22b-thinking'."
            )
        return v


class LLMEndpointConfig(StrictModel):
    """One OpenAI-compatible LLM endpoint (Groq, Cerebras, OpenRouter, ...).

    Endpoints join the provider chain after NVIDIA/Gemini and before Ollama.
    Secrets never live in config: ``api_key_env`` names the environment
    variable holding the key. An endpoint whose variable is unset is skipped
    with a warning instead of failing startup.
    """

    name: str = Field(
        description="Unique slug used in logs and metrics (e.g. 'groq').",
        pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$",
    )
    base_url: str = Field(
        description=(
            "OpenAI-compatible base URL (without /chat/completions). May contain "
            "${VAR} placeholders resolved from the environment/.env."
        ),
        pattern=r"^https?://",
    )
    model: str = Field(
        description="Model identifier served by this endpoint (check its /models).",
        min_length=1,
        max_length=128,
    )
    api_key_env: str = Field(
        description="Environment variable that holds the API key.",
        pattern=r"^[A-Z][A-Z0-9_]*$",
    )
    enabled: bool = Field(
        default=True, description="Set false to keep it configured but off."
    )
    timeout: PositiveInt = Field(default=120, description="Request timeout in seconds.")
    max_tokens: PositiveInt = Field(
        default=4096, description="Maximum number of tokens to generate per request."
    )
    max_retries: PositiveInt = Field(
        default=2,
        description=(
            "Total attempts per call on this endpoint. Low on purpose: inside the "
            "provider chain, failing over beats sleeping through a 429 backoff."
        ),
    )
    json_mode_supported: bool = Field(
        default=True,
        description=(
            "Send response_format=json_object. Set false for endpoints that "
            "reject it; JSON is then extracted from the text."
        ),
    )
    extra_headers: dict[str, str] = Field(
        default_factory=dict,
        description="Additional static headers (e.g. OpenRouter attribution).",
    )
    extra_body: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Extra top-level fields merged into every chat/completions request "
            '(e.g. {reasoning_effort = "low"} for gpt-oss models to cut output '
            "tokens). Never overrides model/messages/stream."
        ),
    )
    degraded_failure_threshold: Optional[PositiveInt] = Field(
        default=None, description="Overrides [nvidia] degraded_failure_threshold."
    )
    degraded_cooldown_seconds: Optional[PositiveFloat] = Field(
        default=None, description="Overrides [nvidia] degraded_cooldown_seconds."
    )

    @model_validator(mode="after")
    def _openrouter_models_must_be_free(self) -> "LLMEndpointConfig":
        """Free-only guard: an OpenRouter key may hold purchased credit, and
        a paid model id would silently start spending it."""
        if "openrouter.ai" in self.base_url and not self.model.endswith(":free"):
            raise ValueError(
                f"llm endpoint '{self.name}': OpenRouter models must end with "
                "':free' to guarantee zero spend."
            )
        return self


class LLMChainConfig(StrictModel):
    """Ordering of the LLM provider chain."""

    chain: list[str] = Field(
        default_factory=list,
        description=(
            "Explicit provider order using 'nvidia', 'gemini' and endpoint "
            "names. Empty = nvidia, gemini, endpoints (declared order). "
            "Ollama is always appended last."
        ),
    )
    purpose_chains: dict[str, list[str]] = Field(
        default_factory=dict,
        description=(
            "Per-purpose override of `chain` (purposes: prescoring, scoring, "
            "classification, council, editing...). Same rules as `chain`. Lets "
            "latency-bound batch work use the fastest provider first."
        ),
    )


class ImageAutogenConfig(StrictModel):
    """Plan 202 / 264: automatic hero images for articles waiting for one."""

    enabled: bool = Field(
        default=False,
        description=(
            "Generate the hero image of articles parked in waiting_for_image "
            "using the art director and configured image backend."
        ),
    )
    backend: Literal["codex", "gemini_imagen"] = Field(
        default="codex",
        description=(
            "Image generation backend: 'codex' (local Codex CLI) or "
            "'gemini_imagen' (unattended Gemini Imagen REST API)."
        ),
    )
    imagen_model: str = Field(
        default="gemini-3.1-flash-image",
        description="Gemini image model identifier used when backend='gemini_imagen'.",
    )
    codex_bin: str = Field(default="codex", description="Codex CLI executable.")
    timeout_seconds: int = Field(
        default=900, ge=60, le=3600, description="Limit per image generation call."
    )
    max_attempts: int = Field(
        default=2, ge=1, le=5, description="Generations per article, ever."
    )
    interval_seconds: int = Field(
        default=60, ge=15, le=3600, description="Pause between queue scans."
    )


class DailyPublishConfig(StrictModel):
    """Plan 203: one article a day from the focus topics."""

    enabled: bool = Field(
        default=False, description="Let scripts/ops/daily_publish.py publish."
    )
    api_url: str = Field(
        default="http://127.0.0.1:8000", description="Admin API base URL."
    )
    categories: list[str] = Field(
        default_factory=lambda: [
            "popular_science",
            "multidisciplinary",
            "space",
            "medicine",
            "biology",
            "technology",
            "artificial_intelligence",
        ],
        description="Focus topics; only these categories are candidates.",
    )
    min_score: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Below this final score nothing is published that day.",
    )
    collect_timeout_minutes: int = Field(
        default=45, ge=5, le=240, description="Wait limit for the collection run."
    )
    max_attempts: int = Field(
        default=3,
        ge=1,
        le=10,
        description="Plan 225: candidates tried per day when a run fails.",
    )
    image_wait_minutes: int = Field(
        default=30,
        ge=0,
        le=180,
        description="Plan 225: wait for the generated hero image before giving up.",
    )
    deadline_minutes: int = Field(
        default=120,
        ge=10,
        le=600,
        description="Plan 225: overall budget for one day's run (keep < systemd timeout).",
    )
    audience_fit: bool = Field(
        default=True,
        description="Plan 229: reorder the shortlist by audience fit (one LLM call/day).",
    )
    audience_pool_size: int = Field(
        default=15,
        ge=2,
        le=50,
        description="Plan 229: how many top candidates the audience ranking judges.",
    )
    alert_github_issue: bool = Field(
        default=True,
        description="Plan 225: open/comment a GitHub issue on a day without a PR.",
    )
    retry_cooldown_days: int = Field(
        default=14,
        ge=0,
        le=365,
        description="Plan 225: days before a failed candidate can be tried again.",
    )


class LLMHealthConfig(StrictModel):
    """End-of-run LLM health report (see observability/llm_run_report.py)."""

    enabled: bool = Field(
        default=True, description="Print/export the per-run LLM health report."
    )
    warn_heuristic_ratio: float = Field(
        default=0.5,
        ge=0.0,
        le=1.0,
        description=(
            "Emit a degraded-run warning when more than this share of a stage's "
            "items fell back to heuristics while an LLM was in use."
        ),
    )


class LLMRateLimitingConfig(StrictModel):
    """Rate limiting configuration for LLM API calls."""

    max_concurrent_requests: PositiveInt = Field(
        default=2,
        description="Maximum number of concurrent in-flight LLM requests.",
    )
    min_delay_between_requests: float = Field(
        default=1.0,
        ge=0.0,
        description="Minimum seconds between consecutive LLM requests.",
    )
    circuit_breaker_threshold: PositiveInt = Field(
        default=3,
        description="Consecutive 429 errors before the circuit breaker opens.",
    )
    circuit_breaker_cooldown: float = Field(
        default=60.0,
        gt=0.0,
        description="Seconds the circuit breaker stays open before half-open probe.",
    )
    max_retries: NonNegativeInt = Field(
        default=3,
        description="Maximum retry attempts per LLM request.",
    )
    retry_backoff_base: float = Field(
        default=2.0,
        gt=0.0,
        description="Base for exponential backoff between retries.",
    )
    retry_backoff_max: float = Field(
        default=30.0,
        gt=0.0,
        description="Maximum backoff delay in seconds.",
    )
    retry_jitter_max: float = Field(
        default=2.0,
        ge=0.0,
        description="Maximum jitter added to backoff delay.",
    )


class EditorialAuditorConfig(StrictModel):
    """Configuration for Editorial Auditor."""

    enabled: bool = Field(default=True, description="Enable the editorial auditor.")
    sampling_rate: float = Field(
        default=0.2, ge=0.0, le=1.0, description="Probability of auditing an article."
    )
    blocking: bool = Field(
        default=False, description="If true, blocks publication on audit failure."
    )
    timeout_seconds: PositiveInt = Field(
        default=45,
        description="LLM request timeout for auditor calls.",
    )
    max_retries: NonNegativeInt = Field(
        default=2,
        description="Retry attempts after the first audit request (total attempts = retries + 1).",
    )
    health_timeout_seconds: PositiveInt = Field(
        default=2,
        description="Timeout used by preflight Ollama health checks.",
    )


class Config(StrictModel):
    """Complete Noticiencias configuration model."""

    app: AppSettings = Field(default_factory=AppSettings)
    paths: PathsConfig = Field(default_factory=PathsConfig)
    database: DatabaseConfig = Field(default_factory=DatabaseConfig)
    collection: CollectionConfig = Field(default_factory=CollectionConfig)
    rate_limiting: RateLimitingConfig = Field(default_factory=RateLimitingConfig)
    robots: RobotsConfig = Field(default_factory=RobotsConfig)
    dedup: DedupConfig = Field(default_factory=DedupConfig)
    scoring: ScoringConfig = Field(default_factory=ScoringConfig)
    text_processing: TextProcessingConfig = Field(default_factory=TextProcessingConfig)
    enrichment: EnrichmentConfig = Field(default_factory=EnrichmentConfig)
    news: NewsConfig = Field(default_factory=NewsConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    github: GitHubConfig = Field(default_factory=GitHubConfig)
    ollama: OllamaConfig = Field(default_factory=OllamaConfig)
    gemini: GeminiConfig = Field(default_factory=GeminiConfig)
    nvidia: NvidiaConfig = Field(default_factory=NvidiaConfig)
    llm_rate_limiting: LLMRateLimitingConfig = Field(
        default_factory=LLMRateLimitingConfig
    )
    llm: LLMChainConfig = Field(default_factory=LLMChainConfig)
    llm_health: LLMHealthConfig = Field(default_factory=LLMHealthConfig)
    image_autogen: ImageAutogenConfig = Field(default_factory=ImageAutogenConfig)
    daily_publish: DailyPublishConfig = Field(default_factory=DailyPublishConfig)
    llm_endpoints: list[LLMEndpointConfig] = Field(
        default_factory=list,
        description="Extra OpenAI-compatible LLM endpoints (see LLMEndpointConfig).",
    )
    editorial_auditor: EditorialAuditorConfig = Field(
        default_factory=EditorialAuditorConfig
    )
    _metadata: object = PrivateAttr(default=None)

    @model_validator(mode="after")
    def _ensure_enrichment_models(self) -> "Config":
        if not self.enrichment.models:
            self.enrichment.models = {
                "pattern_v1": ModelConfig(
                    version="2025.02-pattern-v1",
                    provider="pattern",
                    entities=EntityPatterns(
                        entries={
                            "shared": [
                                EntityPattern(label="ORG", pattern="NASA"),
                                EntityPattern(label="ORG", pattern="Google"),
                                EntityPattern(label="LOC", pattern="Mars"),
                                EntityPattern(label="ORG", pattern="ESA"),
                                EntityPattern(label="ORG", pattern="IMF"),
                                EntityPattern(label="ORG", pattern="ONU"),
                            ],
                            "en": [
                                EntityPattern(label="EVENT", pattern="Artemis II"),
                                EntityPattern(label="PRODUCT", pattern="Orion"),
                                EntityPattern(label="ORG", pattern="Wall Street"),
                            ],
                            "es": [
                                EntityPattern(
                                    label="ORG",
                                    pattern="Ministerio de Salud de Chile",
                                ),
                                EntityPattern(
                                    label="ORG",
                                    pattern="Universidad Nacional Autónoma de México",
                                ),
                                EntityPattern(label="ORG", pattern="Telefónica"),
                                EntityPattern(
                                    label="TECH",
                                    pattern="IA",
                                    alias="IA",
                                    case_sensitive=True,
                                ),
                            ],
                            "pt": [
                                EntityPattern(
                                    label="ORG", pattern="Universidade de São Paulo"
                                ),
                                EntityPattern(label="LOC", pattern="Amazônia"),
                            ],
                            "fr": [
                                EntityPattern(
                                    label="ORG", pattern="Agence spatiale européenne"
                                ),
                                EntityPattern(label="PRODUCT", pattern="Ariane 6"),
                            ],
                        }
                    ),
                    topics={
                        "space": TopicConfig(
                            keywords={
                                "shared": [
                                    "space",
                                    "espacio",
                                    "espaço",
                                    "espace",
                                    "lunar",
                                    "orbit",
                                    "orbital",
                                    "rocket",
                                    "cohete",
                                    "foguete",
                                    "fusée",
                                ],
                                "en": ["nasa", "artemis", "orion"],
                                "es": ["nasa", "lunar"],
                                "pt": ["nasa", "orbital"],
                                "fr": ["esa", "ariane", "européenne"],
                            }
                        ),
                        "science": TopicConfig(
                            keywords={
                                "shared": [
                                    "science",
                                    "ciencia",
                                    "ciência",
                                    "scientifique",
                                    "recherche",
                                    "research",
                                    "investigación",
                                    "pesquisa",
                                    "laboratorio",
                                    "laboratory",
                                    "laboratoire",
                                ],
                                "en": ["scientists", "researchers"],
                                "es": [
                                    "investigadores",
                                    "científicos",
                                    "cientifico",
                                    "científica",
                                    "cientificos",
                                    "cientificas",
                                    "equipo científico",
                                ],
                                "pt": ["pesquisadores", "cientistas", "cientista"],
                                "fr": ["chercheurs", "scientifiques"],
                            }
                        ),
                        "health": TopicConfig(
                            keywords={
                                "shared": ["health", "salud", "santé", "sanitario"],
                                "en": ["ministry of health", "hospital"],
                                "es": ["ministerio de salud", "hospital"],
                                "pt": ["saúde", "hospital"],
                                "fr": ["ministère de la santé", "hôpital"],
                            }
                        ),
                        "technology": TopicConfig(
                            keywords={
                                "shared": [
                                    "technology",
                                    "tecnología",
                                    "tecnologia",
                                    "technologie",
                                    "ai",
                                    "ia",
                                    "inteligencia artificial",
                                    "inteligência artificial",
                                ],
                                "en": ["platform", "software"],
                                "es": ["plataforma", "software"],
                                "pt": ["plataforma", "software"],
                                "fr": ["plateforme", "logiciel"],
                            }
                        ),
                        "climate": TopicConfig(
                            keywords={
                                "shared": [
                                    "climate",
                                    "clima",
                                    "climático",
                                    "climática",
                                    "climatique",
                                    "emissions",
                                    "emisiones",
                                    "emissões",
                                    "émissions",
                                    "carbon",
                                    "carbono",
                                    "carbone",
                                ],
                                "en": ["climate", "carbon"],
                                "es": ["emisiones", "climática"],
                                "pt": ["climática", "amazônia"],
                                "fr": ["climatique", "carbone"],
                            }
                        ),
                        "economy": TopicConfig(
                            keywords={
                                "shared": [
                                    "economy",
                                    "economía",
                                    "economia",
                                    "économie",
                                    "market",
                                    "mercado",
                                    "marché",
                                    "inflation",
                                    "recession",
                                    "recesión",
                                    "recessão",
                                ],
                                "en": ["inflation", "recession"],
                                "es": ["inflación", "recesión"],
                                "pt": ["inflação", "recessão"],
                                "fr": ["inflation", "récession"],
                            }
                        ),
                    },
                    sentiment=SentimentConfig(
                        default="neutral",
                        tie_breaker="neutral",
                        lexicon=SentimentLexicon(
                            shared_positive=[
                                "confirmed",
                                "progress",
                                "celebrated",
                                "avance",
                                "avances",
                                "innovador",
                                "innovadora",
                                "soluciones",
                                "parceria",
                                "sucesso",
                            ],
                            shared_negative=[
                                "warned",
                                "risk",
                                "crisis",
                                "preocupante",
                                "urgente",
                                "urgentes",
                                "inflation",
                                "recession",
                                "recesión",
                                "recessão",
                            ],
                            languages={
                                "en": SentimentLanguageLexicon(
                                    positive=["confirmed", "progress", "celebrated"],
                                    negative=[
                                        "warned",
                                        "recession",
                                        "risk",
                                        "negative",
                                    ],
                                ),
                                "es": SentimentLanguageLexicon(
                                    positive=[
                                        "avance",
                                        "celebró",
                                        "soluciones",
                                        "positivo",
                                        "positiva",
                                    ],
                                    negative=[
                                        "alerta",
                                        "preocupante",
                                        "urgente",
                                        "urgentes",
                                    ],
                                ),
                                "pt": SentimentLanguageLexicon(
                                    positive=["celebraram", "parceria", "inovador"],
                                    negative=["crise", "alerta"],
                                ),
                                "fr": SentimentLanguageLexicon(
                                    positive=["succès", "avancée"],
                                    negative=["alerte", "inquiétude"],
                                ),
                            },
                        ),
                    ),
                )
            }
            self.enrichment.default_model = "pattern_v1"
        return self


DEFAULT_CONFIG = Config()


def iter_field_docs(
    model: BaseModel | type[BaseModel],
    prefix: str = "",
    *,
    include_defaults: bool = True,
) -> Iterable[dict[str, object]]:
    """Yield flattened schema documentation entries."""

    instance = DEFAULT_CONFIG if isinstance(model, type) else model
    target_model = type(instance) if not isinstance(model, type) else model

    for name, field in target_model.model_fields.items():
        value = getattr(instance, name, field.default)
        key = f"{prefix}{name}" if not prefix else f"{prefix}.{name}"
        is_nested = isinstance(value, BaseModel)
        default_value = None
        if include_defaults and not is_nested:
            default_value = _format_default_value(field, value)
        entry: dict[str, object] = {
            "name": key,
            "type": getattr(field.annotation, "__name__", str(field.annotation)),
            "description": field.description or "",
            "default": default_value,
            "examples": field.examples or [],
            "constraints": _describe_constraints(field),
            "is_nested": is_nested,
        }
        yield entry
        if is_nested:
            yield from iter_field_docs(value, key)


def _format_default_value(field: Any, value: Any) -> Any:
    """Return a deterministic representation for documented defaults."""

    if isinstance(value, Path):
        return _normalize_path_default(value, field)
    return value


def _normalize_path_default(path_value: Path, field: Any) -> Path:
    """Normalize path defaults so documentation remains environment agnostic."""

    raw_default = getattr(field, "default", None)
    if isinstance(raw_default, Path):
        return raw_default
    if isinstance(raw_default, str):
        return Path(raw_default)
    default_factory = getattr(field, "default_factory", None)
    if callable(default_factory):
        candidate = default_factory()
        if isinstance(candidate, Path):
            return candidate
        if isinstance(candidate, str):
            return Path(candidate)
    if path_value.is_absolute():
        with suppress(ValueError):
            return path_value.relative_to(_PROJECT_ROOT)
    return path_value


def _describe_constraints(field: Any) -> str:
    """Return a human readable description of field constraints."""

    parts: list[str] = []
    for attr in ("ge", "gt", "le", "lt", "max_length", "min_length"):
        bound = getattr(field, attr, None)
        if bound is not None:
            comparator = {
                "ge": ">=",
                "gt": ">",
                "le": "<=",
                "lt": "<",
                "max_length": "len<=",
                "min_length": "len>=",
            }[attr]
            parts.append(f"{comparator} {bound}")
    return ", ".join(parts)


__all__ = [
    "Config",
    "DEFAULT_CONFIG",
    "SchemaError",
    "iter_field_docs",
]
