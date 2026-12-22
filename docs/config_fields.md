| Field | Type | Default | Description | Constraints | Example |
| --- | --- | --- | --- | --- | --- |
| app | AppSettings |  |  |  |  |
| app.environment | str | "development" | Normalized deployment environment name. |  | production |
| app.debug | bool | false | When true, enables verbose logging and relaxed guards. |  |  |
| app.timezone | str | "UTC" | Default timezone for user-facing timestamps. |  | America/Santiago |
| app.editorial_mode | str | "standard" | Editorial rigor level: velocity, standard, or strict. |  | standard |
| app.policy_integrity_mode | str | "enforced" | Policy integrity check behavior: enforced, warn, or disabled. |  | enforced, disabled |
| paths | PathsConfig |  |  |  |  |
| paths.data_dir | Path | data | Root directory for persistent runtime artefacts. |  | /var/lib/noticiencias |
| paths.logs_dir | Path | logs | Directory where operational logs are written. |  | /var/log/noticiencias |
| paths.dlq_dir | Path | dlq | Storage directory for dead-letter queue payloads. |  |  |
| database | DatabaseConfig |  |  |  |  |
| database.driver | str | "sqlite" | Database backend driver to use. |  | postgresql |
| database.path | Optional | data/news.db | Filesystem path for SQLite database files. |  |  |
| database.host | Optional |  | Hostname for the SQL server when using a network backend. |  | db.internal |
| database.port | Optional |  | TCP port for the SQL server backend. |  | 5432 |
| database.name | str | "noticiencias" | Database name or schema. |  |  |
| database.user | Optional |  | Database username for authenticated connections. |  |  |
| database.password | Optional |  | Database password; treated as secret. |  |  |
| database.sslmode | Optional |  | libpq-compatible SSL mode string for PostgreSQL. |  |  |
| database.connect_timeout | int | 10 | Seconds to wait when establishing a connection. |  |  |
| database.statement_timeout | int | 30000 | Maximum execution time for SQL statements (ms). |  |  |
| database.pool_size | int | 10 | Number of persistent connections per worker. |  |  |
| database.max_overflow | int | 5 | How many extra connections can be opened temporarily. |  |  |
| database.pool_timeout | int | 30 | Seconds to wait when the pool is exhausted before failing. |  |  |
| database.pool_recycle | int | 1800 | Seconds after which pooled connections are recycled. |  |  |
| collection | CollectionConfig |  |  |  |  |
| collection.collection_interval_hours | int | 6 | Interval between collector runs in hours. |  |  |
| collection.request_timeout_seconds | int | 30 | HTTP request timeout used by collectors. |  |  |
| collection.async_enabled | bool | false | Enable asyncio-based fetchers when available. |  |  |
| collection.max_concurrent_requests | int | 8 | RESERVED, no live consumer (plan 110): per-request politeness is enforced by rate_limiting delays, fan-out by max_concurrent_sources. Do not tune; wire a consumer first. |  |  |
| collection.max_concurrent_sources | int | 10 | Cap on sources collected concurrently during async fan-out. |  |  |
| collection.max_articles_per_source | int | 50 | Cap on articles per source per run. |  |  |
| collection.recent_days_threshold | int | 30 | Collection age cutoff in days: items published earlier are not fetched, enriched or admitted. The effective cutoff is the smaller of this and scoring.candidate_max_age_days. |  |  |
| collection.user_agent | str | "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36" | HTTP User-Agent header sent to providers. |  |  |
| collection.canonicalization_cache_size | int | 2048 | LRU cache size for canonical URLs; set to 0 to disable caching. |  |  |
| collection.source_timeout_seconds | int | 300 | Total soft timeout per source (includes fetch, parse, enrichment). |  |  |
| collection.manual_ingest_source_credibility | float | 0.5 | Credibility score assigned to auto-created manual-ingest sources. |  |  |
| collection.manual_ingest_source_tier | str | "D" | Tier assigned to auto-created manual-ingest sources ("D" = manual/restricted). |  |  |
| collection.manual_ingest_min_words | int | 80 | Minimum narrative words required for a manual-ingest article. |  |  |
| collection.manual_ingest_summary_min_words | int | 40 | Minimum narrative words for summary-only manual ingest (no full text). |  |  |
| rate_limiting | RateLimitingConfig |  |  |  |  |
| rate_limiting.delay_between_requests_seconds | float | 1.0 | Base delay enforced between requests to the same source. |  |  |
| rate_limiting.domain_default_delay_seconds | float | 1.0 | Fallback delay applied when a domain has no override. |  |  |
| rate_limiting.domain_overrides | Dict | {"export.arxiv.org": 20.0, "arxiv.org": 20.0, "www.reddit.com": 30.0, "reddit.com": 30.0} | Per-domain throttle overrides in seconds. |  |  |
| rate_limiting.max_retries | int | 3 | Maximum number of retry attempts per request. |  |  |
| rate_limiting.retry_delay_seconds | float | 1.0 | Initial delay between retries, subject to backoff. |  |  |
| rate_limiting.backoff_base | float | 0.5 | Base factor for exponential backoff. |  |  |
| rate_limiting.backoff_max | float | 10.0 | Maximum jitter-free delay enforced by backoff. |  |  |
| rate_limiting.jitter_max | float | 0.3 | Maximum random jitter added to delays. |  |  |
| robots | RobotsConfig |  |  |  |  |
| robots.respect_robots | bool | false | Honor robots.txt directives when collecting. |  |  |
| robots.cache_ttl_seconds | int | 3600 | Seconds to cache robots.txt fetch results. |  |  |
| dedup | DedupConfig |  |  |  |  |
| dedup.simhash_threshold | int | 10 | Maximum allowed SimHash distance for duplicates. |  |  |
| dedup.simhash_candidate_window | int | 500 | Window size for near-duplicate candidate search. |  |  |
| scoring | ScoringConfig |  |  |  |  |
| scoring.weights | WeightsConfig |  |  |  |  |
| scoring.weights.source_credibility | float | 0.0 | Weight applied to source trustworthiness scoring feature (0.0 = outlet-neutral ranking). |  |  |
| scoring.weights.recency | float | 0.2 | Weight for publication recency component. |  |  |
| scoring.weights.content_quality | float | 0.4 | Weight for content quality heuristics. |  |  |
| scoring.weights.engagement_potential | float | 0.4 | Weight for predicted audience engagement. |  |  |
| scoring.feature_weights | FeatureWeightsConfig |  |  |  |  |
| scoring.feature_weights.source_credibility | float | 0.0 |  |  |  |
| scoring.feature_weights.freshness | float | 0.25 |  |  |  |
| scoring.feature_weights.content_quality | float | 0.4 |  |  |  |
| scoring.feature_weights.engagement | float | 0.35 |  |  |  |
| scoring.daily_top_count | int | 10 | Number of articles promoted per day. |  |  |
| scoring.minimum_score | float | 0.3 | Minimum score required for surfacing an article. |  |  |
| scoring.mode | str | "advanced" | Active scoring pipeline variant (basic|advanced). |  | basic |
| scoring.workers | int | 4 | Max concurrent scoring workers. Also used as the bounded fallback-concurrency limit for per-article scoring when the scorer has no batch method (plan 036). |  |  |
| scoring.freshness | FreshnessConfig |  |  |  |  |
| scoring.freshness.half_life_hours | float | 18.0 |  |  |  |
| scoring.freshness.max_decay_hours | float | 168.0 |  |  |  |
| scoring.diversity_penalty | DiversityPenaltyConfig |  |  |  |  |
| scoring.diversity_penalty.weight | float | 0.15 |  |  |  |
| scoring.diversity_penalty.max_penalty | float | 0.3 |  |  |  |
| scoring.content_quality_heuristics | ContentQualityHeuristics |  |  |  |  |
| scoring.content_quality_heuristics.title_length_divisor | float | 120.0 |  |  |  |
| scoring.content_quality_heuristics.summary_length_divisor | float | 400.0 |  |  |  |
| scoring.content_quality_heuristics.entity_target_count | float | 5.0 |  |  |  |
| scoring.content_quality_heuristics.weights | ContentQualityWeights |  |  |  |  |
| scoring.content_quality_heuristics.weights.title | float | 0.4 |  |  |  |
| scoring.content_quality_heuristics.weights.summary | float | 0.4 |  |  |  |
| scoring.content_quality_heuristics.weights.entity | float | 0.2 |  |  |  |
| scoring.engagement_heuristics | EngagementHeuristics |  |  |  |  |
| scoring.engagement_heuristics.sentiment_scores | SentimentScores |  |  |  |  |
| scoring.engagement_heuristics.sentiment_scores.positive | float | 0.7 |  |  |  |
| scoring.engagement_heuristics.sentiment_scores.negative | float | 0.6 |  |  |  |
| scoring.engagement_heuristics.sentiment_scores.neutral | float | 0.5 |  |  |  |
| scoring.engagement_heuristics.fallback_sentiment | float | 0.5 |  |  |  |
| scoring.engagement_heuristics.word_count_divisor | float | 800.0 |  |  |  |
| scoring.engagement_heuristics.external_weight | float | 0.6 |  |  |  |
| scoring.engagement_heuristics.length_weight | float | 0.4 |  |  |  |
| scoring.reranker_seed | int | 1337 |  |  |  |
| scoring.source_cap_percentage | float | 0.5 |  |  |  |
| scoring.topic_cap_percentage | float | 0.6 |  |  |  |
| scoring.category_cap_percentage | float | 0.35 |  |  |  |
| scoring.llm_model | str | "qwen2.5:32b" | Ollama model to use for cognitive scoring. |  | qwen2.5:14b, qwen2.5:32b |
| scoring.rescore_days_back | int | 14 | Lookback window in days to re-score completed unpublished articles. |  |  |
| scoring.llm_cycle_budget_seconds | int | 600 | Total wall-clock seconds the cognitive scorer may spend on LLM batches per cycle; once spent, remaining items are scored heuristically (reported as heuristic.budget_exhausted). A 20-item batch takes ~5-25 s on the free tiers and Groq refills its token cap at ~3 batches/min, so ~370 items need several minutes. |  |  |
| scoring.candidate_max_age_days | int | 30 | Maximum age in days of an article's reference date (published_date, else collected_date) for it to remain a candidate. Applied by candidate/selection/export queries and by the recency decay tail, which reaches 0.0 exactly at this cutoff. |  |  |
| scoring.page_size | int | 200 | Number of articles fetched per repository page during a scoring cycle, instead of loading the entire pending/rescore backlog into memory at once. |  |  |
| scoring.max_prompt_items | int | 20 | Max articles bundled into a single CognitiveScorer LLM prompt chunk. Provider context limits cannot be reliably determined without a live model probe, so this is a conservative, documented estimate rather than a measured limit. |  |  |
| scoring.max_prompt_chars | int | 16000 | Estimated max total characters per CognitiveScorer LLM prompt chunk (sum of each article's own truncated prompt text). A chunk closes when the next item would exceed this bound or max_prompt_items, whichever comes first. |  |  |
| scoring.rescore_uses_llm | bool | false | Whether re-scoring of already-completed articles may call the LLM. Off by default: re-scores are ~80% of a cycle's items, only LLM results are cached, and their cognitive part is served from the cache or scored heuristically; the LLM capacity goes to new articles. Turn on to also upgrade heuristic-scored items. |  |  |
| scoring.cycle_item_budget | Optional |  | Optional cap on total articles processed by one scoring cycle, across both the pending and rescore sources. None means unbounded-by-budget (still bounded by page_size, one page at a time). |  |  |
| text_processing | TextProcessingConfig |  |  |  |  |
| text_processing.supported_languages | List | ["en", "es", "pt", "fr"] | Languages supported by NLP routines. |  |  |
| text_processing.min_content_length | int | 750 | Minimum number of characters required for an article. |  |  |
| text_processing.max_headline_retries | int | 2 | Headline-critic regeneration attempts (0 disables the critic retry loop). Each attempt costs two LLM calls (generate + critic); the critic verdict is advisory at exhaustion, so lowering this trades headline quality for latency/cost. |  |  |
| text_processing.boost_keywords | List | ["breakthrough", "discovery", "research", "study", "clinical trial", "peer-reviewed", "published", "journal", "university", "scientists", "artificial intelligence", "machine learning", "climate change", "medical", "technology", "innovation", "Nobel", "FDA approved"] | Keywords boosting article relevance. |  |  |
| text_processing.penalty_keywords | List | ["shocking", "you won't believe", "doctors hate", "miracle cure", "secret", "conspiracy", "hoax", "fake news"] | Keywords penalizing credibility (clickbait). Currently has no consumer: its previous consumer was a dead code path in BaseCollector that was never actually invoked on the real save path (removed by plan 034, centralize article admission). Admission is now structural-only (title/content length); reintroducing keyword-based rejection or wiring this into scoring both need a deliberate, characterized decision, not an incidental reconnection. |  |  |
| enrichment | EnrichmentConfig |  |  |  |  |
| enrichment.default_model | str | "pattern_v1" |  |  |  |
| enrichment.analysis_cache_size | int | 512 |  |  |  |
| enrichment.result_cache_size | int | 256 |  |  |  |
| enrichment.host_min_interval_seconds | float | 1.5 | Minimum seconds between consecutive article-page fetches to the same host (per-host politeness interval, plan 116). 0 disables interval pacing. |  |  |
| enrichment.host_max_concurrency | int | 1 | Max concurrent article-page fetches per host (plan 116). 1 = strictly sequential per host; 0 = uncapped. |  |  |
| enrichment.models | Dict | {'pattern_v1': ModelConfig(version='2025.02-pattern-v1', provider='pattern', languages=['en', 'es', 'pt', 'fr'], default_language='en', default_topic='general', entities=EntityPatterns(entries={'shared': [EntityPattern(label='ORG', pattern='NASA', alias=None, case_sensitive=False), EntityPattern(label='ORG', pattern='Google', alias=None, case_sensitive=False), EntityPattern(label='LOC', pattern='Mars', alias=None, case_sensitive=False), EntityPattern(label='ORG', pattern='ESA', alias=None, case_sensitive=False), EntityPattern(label='ORG', pattern='IMF', alias=None, case_sensitive=False), EntityPattern(label='ORG', pattern='ONU', alias=None, case_sensitive=False)], 'en': [EntityPattern(label='EVENT', pattern='Artemis II', alias=None, case_sensitive=False), EntityPattern(label='PRODUCT', pattern='Orion', alias=None, case_sensitive=False), EntityPattern(label='ORG', pattern='Wall Street', alias=None, case_sensitive=False)], 'es': [EntityPattern(label='ORG', pattern='Ministerio de Salud de Chile', alias=None, case_sensitive=False), EntityPattern(label='ORG', pattern='Universidad Nacional Autónoma de México', alias=None, case_sensitive=False), EntityPattern(label='ORG', pattern='Telefónica', alias=None, case_sensitive=False), EntityPattern(label='TECH', pattern='IA', alias='IA', case_sensitive=True)], 'pt': [EntityPattern(label='ORG', pattern='Universidade de São Paulo', alias=None, case_sensitive=False), EntityPattern(label='LOC', pattern='Amazônia', alias=None, case_sensitive=False)], 'fr': [EntityPattern(label='ORG', pattern='Agence spatiale européenne', alias=None, case_sensitive=False), EntityPattern(label='PRODUCT', pattern='Ariane 6', alias=None, case_sensitive=False)]}), topics={'space': TopicConfig(keywords={'shared': ['space', 'espacio', 'espaço', 'espace', 'lunar', 'orbit', 'orbital', 'rocket', 'cohete', 'foguete', 'fusée'], 'en': ['nasa', 'artemis', 'orion'], 'es': ['nasa', 'lunar'], 'pt': ['nasa', 'orbital'], 'fr': ['esa', 'ariane', 'européenne']}), 'science': TopicConfig(keywords={'shared': ['science', 'ciencia', 'ciência', 'scientifique', 'recherche', 'research', 'investigación', 'pesquisa', 'laboratorio', 'laboratory', 'laboratoire'], 'en': ['scientists', 'researchers'], 'es': ['investigadores', 'científicos', 'cientifico', 'científica', 'cientificos', 'cientificas', 'equipo científico'], 'pt': ['pesquisadores', 'cientistas', 'cientista'], 'fr': ['chercheurs', 'scientifiques']}), 'health': TopicConfig(keywords={'shared': ['health', 'salud', 'santé', 'sanitario'], 'en': ['ministry of health', 'hospital'], 'es': ['ministerio de salud', 'hospital'], 'pt': ['saúde', 'hospital'], 'fr': ['ministère de la santé', 'hôpital']}), 'technology': TopicConfig(keywords={'shared': ['technology', 'tecnología', 'tecnologia', 'technologie', 'ai', 'ia', 'inteligencia artificial', 'inteligência artificial'], 'en': ['platform', 'software'], 'es': ['plataforma', 'software'], 'pt': ['plataforma', 'software'], 'fr': ['plateforme', 'logiciel']}), 'climate': TopicConfig(keywords={'shared': ['climate', 'clima', 'climático', 'climática', 'climatique', 'emissions', 'emisiones', 'emissões', 'émissions', 'carbon', 'carbono', 'carbone'], 'en': ['climate', 'carbon'], 'es': ['emisiones', 'climática'], 'pt': ['climática', 'amazônia'], 'fr': ['climatique', 'carbone']}), 'economy': TopicConfig(keywords={'shared': ['economy', 'economía', 'economia', 'économie', 'market', 'mercado', 'marché', 'inflation', 'recession', 'recesión', 'recessão'], 'en': ['inflation', 'recession'], 'es': ['inflación', 'recesión'], 'pt': ['inflação', 'recessão'], 'fr': ['inflation', 'récession']})}, sentiment=SentimentConfig(default='neutral', tie_breaker='neutral', lexicon=SentimentLexicon(shared_positive=['confirmed', 'progress', 'celebrated', 'avance', 'avances', 'innovador', 'innovadora', 'soluciones', 'parceria', 'sucesso'], shared_negative=['warned', 'risk', 'crisis', 'preocupante', 'urgente', 'urgentes', 'inflation', 'recession', 'recesión', 'recessão'], languages={'en': SentimentLanguageLexicon(positive=['confirmed', 'progress', 'celebrated'], negative=['warned', 'recession', 'risk', 'negative']), 'es': SentimentLanguageLexicon(positive=['avance', 'celebró', 'soluciones', 'positivo', 'positiva'], negative=['alerta', 'preocupante', 'urgente', 'urgentes']), 'pt': SentimentLanguageLexicon(positive=['celebraram', 'parceria', 'inovador'], negative=['crise', 'alerta']), 'fr': SentimentLanguageLexicon(positive=['succès', 'avancée'], negative=['alerte', 'inquiétude'])})))} |  |  |  |
| news | NewsConfig |  |  |  |  |
| news.max_items | int | 50 | Maximum number of articles served per request. |  |  |
| news.default_language | str | "es" | Default language when none is specified by the user. |  | en |
| logging | LoggingConfig |  |  |  |  |
| logging.level | str | "INFO" | Minimum log level captured by the collector logger. |  | DEBUG |
| logging.file_path | Path | data/logs/collector.log | Absolute path of the rotating log file. |  |  |
| logging.max_file_size_mb | int | 10 | Maximum size per log file before rotation (MiB). |  |  |
| logging.retention_days | int | 30 | Number of days to keep rotated log files. |  |  |
| logging.format | str | "{time:YYYY-MM-DD HH:mm:ss} | {level:<8} | {name}:{line} | {message}" | Log formatting template compatible with structlog/loguru. |  |  |
| github | GitHubConfig |  |  |  |  |
| github.token | Optional |  | Personal Access Token for GitHub API. |  |  |
| github.user_name | str | "Noticiencias Bot" | Git user.name for commits. |  |  |
| github.user_email | str | "bot@noticiencias.com" | Git user.email for commits. |  |  |
| github.source_repo_url | str | "https://github.com/cortega26/noticiencias_news_collector" | URL of the source content repository. |  |  |
| github.target_repo_url | str | "https://github.com/cortega26/noticiencias" | URL of the target publishing repository. |  |  |
| ollama | OllamaConfig |  |  |  |  |
| ollama.api_url | str | "http://localhost:11434" | Base URL for the Ollama API. |  |  |
| ollama.model | str | "qwen3-next:80b-a3b-instruct-q4_K_M" | Model tag to use for generation. |  |  |
| ollama.timeout | int | 300 | Request timeout in seconds. |  |  |
| ollama.num_ctx | int | 32768 | Plan 227: context window sent to Ollama. 8192 truncated full editorial prompts (system + source + draft). |  |  |
| ollama.think | bool | false | Plan 227: let thinking models (qwen3.5+) reason before answering. Off: on CPU (~10 tok/s) hidden reasoning multiplies latency. |  |  |
| ollama.translator_model | Optional |  | Model override for translation phase. |  |  |
| ollama.editor_model | Optional |  | Model override for editorial phase. |  |  |
| ollama.headlines_model | Optional |  | Model override for headlines phase. |  |  |
| ollama.enrichment_model | Optional |  | Model override for enrichment phase (Stage 6). |  |  |
| ollama.fact_check_model | Optional |  | Model override for the Stage 7 fact-check verification phase. Deliberately intended to be a different model than editor_model (independent verification). Defaults to editor_model's resolved value when unset. |  |  |
| gemini | GeminiConfig |  |  |  |  |
| gemini.api_key | Optional |  | Google AI Studio API Key. |  |  |
| gemini.model | str | "gemini-2.5-flash" | Model identifier to use for generation. |  |  |
| gemini.timeout | int | 300 | Request timeout in seconds. |  |  |
| gemini.thinking_level | Optional |  | Default Gemini thinkingLevel (MINIMAL, LOW, MEDIUM, HIGH, XHIGH). |  |  |
| gemini.max_tokens | Optional |  | Default maxOutputTokens sent in generationConfig when set. |  |  |
| gemini.purposes | Dict | {} | Per-purpose Gemini overrides (model, thinking_level, max_tokens), keyed by purpose label (e.g. 'editing', 'editorial_critic', 'fact_check'). |  |  |
| nvidia | NvidiaConfig |  |  |  |  |
| nvidia.api_key | Optional |  | NVIDIA API key from build.nvidia.com. |  |  |
| nvidia.model | str | "nvidia/nemotron-3-super-120b-a12b" | NVIDIA NIM model identifier (e.g. 'nvidia/nemotron-3-super-120b-a12b'). |  |  |
| nvidia.base_url | str | "https://integrate.api.nvidia.com/v1" | Base URL for the NVIDIA NIM API. |  |  |
| nvidia.timeout | int | 300 | Request timeout in seconds. |  |  |
| nvidia.max_tokens | int | 4096 | Maximum number of tokens to generate per request. |  |  |
| nvidia.degraded_failure_threshold | int | 2 | Consecutive LLM failures before the NVIDIA provider is marked degraded and skipped by the fallback chain. |  |  |
| nvidia.degraded_cooldown_seconds | float | 300.0 | Seconds the provider stays degraded before a health probe is allowed to re-arm it. |  |  |
| nvidia.degraded_probe_timeout_seconds | float | 5.0 | Timeout used for the health probe that re-arms a degraded provider. |  |  |
| nvidia.degraded_window_size | int | 5 | Number of most-recent LLM call outcomes to track when deciding whether to mark the NVIDIA provider degraded. A provider is marked degraded once `degraded_failure_threshold` failures appear within this window — not only on strictly consecutive failures. |  |  |
| nvidia.slow_response_seconds | Optional | 60.0 | Treat successful responses at or above this many seconds as degradation signals (counted in the same window as failures, with the same threshold). Guards against slow-but-successful endpoints that never trip the error-based mechanism. Set to 0 or empty to disable latency-based degradation. |  |  |
| nvidia.purpose_extra_body | Dict | {} | Per-purpose top-level request fields merged into NVIDIA calls (never overriding model/messages/stream), keyed by the purpose label (e.g. 'prescoring'). Used to lower NIM reasoning effort for cheap selection tasks while editing keeps full reasoning. |  |  |
| llm_rate_limiting | LLMRateLimitingConfig |  |  |  |  |
| llm_rate_limiting.max_concurrent_requests | int | 2 | Maximum number of concurrent in-flight LLM requests. |  |  |
| llm_rate_limiting.min_delay_between_requests | float | 1.0 | Minimum seconds between consecutive LLM requests. |  |  |
| llm_rate_limiting.circuit_breaker_threshold | int | 3 | Consecutive 429 errors before the circuit breaker opens. |  |  |
| llm_rate_limiting.circuit_breaker_cooldown | float | 60.0 | Seconds the circuit breaker stays open before half-open probe. |  |  |
| llm_rate_limiting.max_retries | int | 3 | Maximum retry attempts per LLM request. |  |  |
| llm_rate_limiting.retry_backoff_base | float | 2.0 | Base for exponential backoff between retries. |  |  |
| llm_rate_limiting.retry_backoff_max | float | 30.0 | Maximum backoff delay in seconds. |  |  |
| llm_rate_limiting.retry_jitter_max | float | 2.0 | Maximum jitter added to backoff delay. |  |  |
| llm | LLMChainConfig |  |  |  |  |
| llm.chain | list | [] | Explicit provider order using 'nvidia', 'gemini' and endpoint names. Empty = nvidia, gemini, endpoints (declared order). Ollama is always appended last. |  |  |
| llm.purpose_chains | dict | {} | Per-purpose override of `chain` (purposes: prescoring, scoring, classification, council, editing...). Same rules as `chain`. Lets latency-bound batch work use the fastest provider first. |  |  |
| llm_health | LLMHealthConfig |  |  |  |  |
| llm_health.enabled | bool | true | Print/export the per-run LLM health report. |  |  |
| llm_health.warn_heuristic_ratio | float | 0.5 | Emit a degraded-run warning when more than this share of a stage's items fell back to heuristics while an LLM was in use. |  |  |
| image_autogen | ImageAutogenConfig |  |  |  |  |
| image_autogen.enabled | bool | false | Generate the hero image of articles parked in waiting_for_image using the art director and configured image backend. |  |  |
| image_autogen.backend | Literal | "codex" | Image generation backend: 'codex' (local Codex CLI) or 'gemini_imagen' (unattended Gemini Imagen REST API). |  |  |
| image_autogen.imagen_model | str | "gemini-3.1-flash-image" | Gemini image model identifier used when backend='gemini_imagen'. |  |  |
| image_autogen.codex_bin | str | "codex" | Codex CLI executable. |  |  |
| image_autogen.timeout_seconds | int | 900 | Limit per image generation call. |  |  |
| image_autogen.max_attempts | int | 2 | Generations per article, ever. |  |  |
| image_autogen.interval_seconds | int | 60 | Pause between queue scans. |  |  |
| daily_publish | DailyPublishConfig |  |  |  |  |
| daily_publish.enabled | bool | false | Let scripts/ops/daily_publish.py publish. |  |  |
| daily_publish.api_url | str | "http://127.0.0.1:8000" | Admin API base URL. |  |  |
| daily_publish.categories | list | ["popular_science", "multidisciplinary", "space", "medicine", "biology", "technology", "artificial_intelligence"] | Focus topics; only these categories are candidates. |  |  |
| daily_publish.min_score | float | 0.0 | Below this final score nothing is published that day. |  |  |
| daily_publish.collect_timeout_minutes | int | 45 | Wait limit for the collection run. |  |  |
| daily_publish.max_attempts | int | 3 | Plan 225: candidates tried per day when a run fails. |  |  |
| daily_publish.image_wait_minutes | int | 30 | Plan 225: wait for the generated hero image before giving up. |  |  |
| daily_publish.deadline_minutes | int | 120 | Plan 225: overall budget for one day's run (keep < systemd timeout). |  |  |
| daily_publish.audience_fit | bool | true | Plan 229: reorder the shortlist by audience fit (one LLM call/day). |  |  |
| daily_publish.audience_pool_size | int | 15 | Plan 229: how many top candidates the audience ranking judges. |  |  |
| daily_publish.alert_github_issue | bool | true | Plan 225: open/comment a GitHub issue on a day without a PR. |  |  |
| daily_publish.retry_cooldown_days | int | 14 | Plan 225: days before a failed candidate can be tried again. |  |  |
| llm_endpoints | list | [] | Extra OpenAI-compatible LLM endpoints (see LLMEndpointConfig). |  |  |
| editorial_auditor | EditorialAuditorConfig |  |  |  |  |
| editorial_auditor.enabled | bool | true | Enable the editorial auditor. |  |  |
| editorial_auditor.sampling_rate | float | 0.2 | Probability of auditing an article. |  |  |
| editorial_auditor.blocking | bool | false | If true, blocks publication on audit failure. |  |  |
| editorial_auditor.timeout_seconds | int | 45 | LLM request timeout for auditor calls. |  |  |
| editorial_auditor.max_retries | int | 2 | Retry attempts after the first audit request (total attempts = retries + 1). |  |  |
| editorial_auditor.health_timeout_seconds | int | 2 | Timeout used by preflight Ollama health checks. |  |  |
