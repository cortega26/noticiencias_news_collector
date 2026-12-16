"""
Module role: Typed cache identities for the EditorAgent publication stages.

Owns:
- EditorialStage: the cache-key enum used by `EditorAgent._get_cache_path`

Does NOT own:
- Cache storage/reading (EditorAgent)
- Stage execution, retry policy or provider provenance (future Phase 7c stages)

The enum values are cache-key strings. A versioned key intentionally starts a
new stage checkpoint while leaving earlier artifacts untouched; change a key
only when the stage's behavior must be rerun for cached articles.
"""

from __future__ import annotations

from enum import StrEnum


class EditorialStage(StrEnum):
    """Cache identity of each EditorAgent stage artifact."""

    TRANSLATION = "stage1_translation_evidence_v2"
    EDITORIAL = "stage2_editorial_evidence_v2"
    TECHNICAL_CRITIC_OK = "stage2_5_critic_evidence_v2_ok"
    EDITORIAL_CRITIC_OK = "stage2_6_editorial_critic_evidence_v5_ok"
    HEADLINE_CRITIC_REVIEW = "stage3_headline_critic_evidence_v1_review"
    ENRICHMENT = "stage4_enrichment_evidence_v2"


class EditorProgressStep(StrEnum):
    """Granular live progress step keys emitted during `EditorAgent.prepare_article`.

    Mirrored in `apps/admin/src/lib/publishProgress.ts` (`PUBLICATION_STEPS`)
    so the Admin UI shows the exact editorial stage running inside Phase 2/6
    instead of staying frozen on generic `editor_refinement` for minutes.
    """

    TRANSLATION = "editor_stage_1_translation"
    ADAPTATION = "editor_stage_2_adaptation"
    TECHNICAL_CRITIC = "editor_stage_3_technical_critic"
    EDITORIAL_CRITIC = "editor_stage_4_editorial_critic"
    HEADLINES = "editor_stage_5_headlines"
    ENRICHMENT = "editor_stage_6_enrichment"
    EVIDENCE_REPAIR = "editor_stage_6b_evidence_repair"
    QUOTE_FIDELITY = "editor_stage_6c_quote_fidelity"
    FACT_CHECK = "editor_stage_7_fact_check"
    BODY_AUDIT = "editor_stage_7_body_audit"
    FACT_CHECK_CORRECTION = "editor_stage_7b_fact_check_correction"
