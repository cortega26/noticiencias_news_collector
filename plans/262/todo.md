# Plan 262 — Checklist

- [x] Author `plans/262/spec.md`, `plans/262/todo.md`, and register Plan 262 in `plans/README.md`.
- [x] Add pure policy module `news_collector/editorial/enrichment_evidence.py` with `>= 90%` line coverage.
- [x] Wire optional Wave 2/3 evidence fields into `ai_editor.py` (`sanitize_enrichment_payload`, `EnrichmentSchema`, `_parse_enrichment_response`) and `editorial_publication_artifact.py` (`_ENRICHMENT_KEYS`).
- [x] Extend `grounding.py` (`_CLAIM_FIELDS`) and `evidence_gate.py` (`gate_markdown`) to inspect `evidence_detail`, `known_points`, and `open_questions`.
- [x] Upgrade `config/prompts.yaml` (`editor.system` and `enrichment.system`) with strict anti-fabrication instructions for Wave 2/3 evidence fields and paper-vs-hype clarity.
- [x] Add regression tests (`tests/unit/editorial/test_enrichment_evidence.py`) and run all backend + cross-repo verification gates.
