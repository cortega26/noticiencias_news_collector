/**
 * Typed mirrors of the Phase-1 admin contracts
 * (`news_collector/contracts/admin.py`). Field-for-field copies of the
 * Pydantic models; the backend contract tests are the source of truth and
 * the runtime responses validate these shapes on every fetch.
 *
 * The four workflow run contracts (collect/publish started+status) are now
 * generated from the committed OpenAPI artifact instead of handwritten:
 * `npm run contracts:generate` / `contracts:check` (plan 080 Phase 2).
 */
import type { components } from './generated/api';

export interface AdminSource {
  id: string;
  name: string;
}

export interface AdminArticleListItem {
  id: number;
  title: string;
  summary: string | null;
  url: string;
  source: AdminSource;
  category: string | null;
  topics: string[];
  published_at: string | null;
  collected_at: string | null;
  final_score: number | null;
  score_components: Record<string, number | null> | null;
  why_ranked: string[];
  processing_status: string | null;
  error_message: string | null;
  published_url: string | null;
  refinery_id: string | null;
  publishable: boolean;
  export_score: number | null;
  similar_group_id?: string | null;
  similar_group_size?: number | null;
  /** Plan 241: resolved | self_primary | first_party | none_found | fetch_failed | unchecked. */
  primary_source_status?: string | null;
  /** Plan 252: slug of the published post (or "articulo <id>" with an open PR) with this DOI. */
  covered_by?: string | null;
  covered_doi?: string | null;
  /** Plan 252: published post whose source title resembles this one; a person decides. */
  possible_duplicate_of?: string | null;
  possible_duplicate_score?: number | null;
}

export interface AdminArticleDetail extends AdminArticleListItem {
  content: string | null;
  cluster_id: string | null;
  article_metadata: Record<string, unknown>;
  publication: Record<string, unknown>;
  audit: Record<string, unknown>;
  latest_score: number | null;
  latest_score_explanation: Record<string, unknown> | null;
}

export interface AdminPagination {
  next_cursor: string | null;
  has_more: boolean;
  page_size: number;
  returned: number;
}

export interface AdminArticleListEnvelope {
  data: AdminArticleListItem[];
  pagination: AdminPagination;
  filters: { status: string; source: string[]; include_unsourced?: boolean };
  meta: {
    generated_at: string;
    hidden_without_primary_source?: number;
    /** Plan 252: shortlist items whose study is already published (never listed). */
    hidden_already_covered?: number;
  };
}

export interface AdminSourceHealthEnvelope {
  // eslint-disable-next-line no-secrets/no-secrets -- OpenAPI schema name, not a credential.
  status: components['schemas']['AdminSourceHealthEnvelope']['status'];
  generated_at: string | null;
  sources: components['schemas']['SourceHealthRecord'][];
}

export interface AdminAnalyticsEnvelope {
  stats: Array<Record<string, unknown>>;
  total_articles: number;
  source_perf: Array<Record<string, unknown>>;
  avg_score_overall: number;
  dist: Record<string, unknown>;
  cats: Array<Record<string, unknown>>;
  top_sources: Array<Record<string, unknown>>;
  as_of: string;
}

export interface AdminConfigSnapshot {
  environment: string;
  debug: boolean;
  timezone: string;
  github: Record<string, unknown>;
  ollama: Record<string, unknown>;
  scoring: Record<string, unknown>;
  sources: Array<Record<string, unknown>>;
  meta?: Record<string, unknown>;
}

export interface AdminMutationResult {
  status: 'ok' | 'not_found' | 'noop';
  detail: string;
  updated: number;
}

export type ArticleStatus =
  | 'pending'
  | 'publishing'
  | 'rejected'
  | 'completed'
  // Collected and validated, but not scored yet (plan 113): where the last
  // fetch's fresh articles land until scoring commits.
  | 'validated'
  // Virtual filter (not a real processing_status): the current export
  // shortlist minus anything already in flight / deployed — the "Refine &
  // publish" candidate list.
  | 'publishable';

export const ARTICLE_STATUSES: ArticleStatus[] = [
  'publishable',
  'validated',
  'pending',
  'publishing',
  'rejected',
  'completed',
];

export type AdminCollectStarted = components['schemas']['AdminCollectStarted'];
export type AdminCollectStatus = components['schemas']['AdminCollectStatus'];
export type AdminPublishStarted = components['schemas']['AdminPublishStarted'];
export type AdminPublishStatus = components['schemas']['AdminPublishStatus'];
export type AdminRunHistoryItem = components['schemas']['AdminRunHistoryItem'];
// eslint-disable-next-line no-secrets/no-secrets -- OpenAPI schema name, not a credential.
export type AdminRunHistoryEnvelope = components['schemas']['AdminRunHistoryEnvelope'];
export type AdminRunProgressEvent = components['schemas']['AdminRunProgressEvent'];

export interface AdminPublishBatchItem {
  article_id: number;
  status: 'succeeded' | 'failed' | 'waiting_for_image';
  pr_url: string | null;
  failure_class: string | null;
  final_slug: string | null;
  message: string | null;
  image_brief_slug?: string | null;
  image_reason?: string | null;
}

export interface AdminPublishBatchStarted {
  run_id: string;
  status: AdminPublishStarted['status'];
  detail: string;
  accepted_ids: number[];
}

export interface AdminSourceListItem {
  source_id: string;
  name: string | null;
  url: string | null;
  category: string | null;
  content_mode: string | null;
  enrichment_strategy: string | null;
  is_active: boolean;
  circuit: Record<string, unknown> | null;
}

export interface AdminPromptsEnvelope {
  prompts: Record<string, Record<string, unknown>>;
}

export interface AdminContentEnvelope {
  source_label: string;
  freshness_label: string;
  articles: Array<{
    file_name: string;
    title: string;
    refinery_id: string | null;
    modified_at: string;
  }>;
}

export interface AdminQualityReadability {
  ifsz: number | null;
  ifh: number | null;
  grade: string | null;
  suitability: number | null;
  words: number | null;
  sentences: number | null;
}

export interface AdminQualityStageItem {
  name: string;
  success: boolean;
  details: Record<string, unknown>;
}

export interface AdminQualityRunItem {
  run_id: number;
  status: string;
  started_at: string | null;
  finished_at: string | null;
  article_id: string | null;
  article_url: string | null;
  final_slug: string | null;
  output_filename: string | null;
  pr_url: string | null;
  failure_class: string | null;
  error: string | null;
  readability: AdminQualityReadability | null;
  audit_state: string | null;
  stages: AdminQualityStageItem[];
}

export interface AdminQualityRecentEnvelope {
  runs: AdminQualityRunItem[];
  aggregate: {
    count: number;
    succeeded: number;
    failed: number;
    with_readability: number;
    avg_suitability: number | null;
  };
  meta: { generated_at: string };
}

export interface ImageGenerationMetadata {
  prompt: string;
  tool: string;
  sha256: string;
  width: number;
  height: number;
}

export interface AdminImageBriefItem {
  slug: string;
  article_id: string;
  status: string;
  reason: string;
  topic: string;
  news_angle: string | null;
  scientific_domain: string | null;
  subject_scene: string | null;
  draft_alt_text: string | null;
  tone: string | null;
  updated_at: string | null;
  generated_prompt: string | null;
  image_origin: 'unknown' | 'ai_generated' | 'licensed' | 'original';
  generation_metadata?: ImageGenerationMetadata | null;
  asset_sha256?: string | null;
  asset_width?: number | null;
  asset_height?: number | null;
}

export interface AdminBulkResetResult {
  succeeded?: string[];
  failed?: Array<{ refinery_id: string; error: string }>;
  summary: string;
  not_processed?: string[];
  cap_note?: string | null;
}

export interface AdminImageBriefUploadResult {
  brief: Record<string, unknown>;
  asset_path: string;
}

export interface AdminSourceUpsertPayload {
  source_id: string;
  name: string;
  url: string;
  credibility_score: number;
  category: string;
  update_frequency: string;
  group: string;
}
