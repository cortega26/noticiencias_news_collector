# Plan 240: Headline regeneration edits the rejected payload; preprints are declared

## Goal

Stop `E_HEADLINE_EVIDENCE` holds caused by the headline writer, not by the
article: the critic asks for one fix, and the writer must apply that fix without
breaking the fields the critic already accepted.

## Evidence (2026-12-06)

- Runs 220, 221, 233 and 237 ended in `E_HEADLINE_EVIDENCE` after three
  attempts. Articles 6173, 5991 and 7558 are bioRxiv preprints
  (`articles.is_preprint = 1`); 9503 is a Wired report on a simulated-account
  experiment.
- Run 237 journal: attempt 1 fixed `direct`; attempt 2, asked to fix `direct`
  again, rewrote everything and broke `question` ("244.000 proteínas"); attempt
  3 dropped the preprint caveat from `excerpt`. Every regeneration received only
  the critic instruction, never the rejected payload, so it wrote from scratch.
- The critic verdicts for the four articles ask for the same thing: say that
  the finding is preliminary (preprint / experiment). `is_preprint` reached the
  writer only if the source text happened to mention it.

## Decisions

- `_generate_headlines(..., rejected_headlines=...)`: on regeneration the prompt
  carries the rejected JSON in an untrusted block
  (`TITULARES_RECHAZADOS_NO_CONFIABLES`) and asks the writer to change only
  what the instruction requests and keep the rest verbatim.
- `_generate_headlines_with_critic` passes each rejected payload to the next
  attempt.
- `_publication_status_note(raw_text)`: when the collector metadata says
  `is_preprint`, `_evidence_context` gains a verified note ("Preprint: estudio
  aún sin revisión por pares…") that the writer, the critic and the enrichment
  prompts all read. Metadata from the collector, not inferred from text.
- No change to the critic, its prompts, the attempt budget or any gate.

## Out of scope

- Escalating the last attempt to a stronger model and persisting every attempt
  (not only the last verdict) in the attempt artifact: follow-up if the replay
  shows that edit-based regeneration is not enough.
- Early `missing_primary_source` gate (plan 239 phase 4 in the parent plan).

## Verification

- `tests/unit/editorial/test_headline_regeneration_edits.py` (5 tests) plus the
  editorial suite.
- Live A/B replay of the headline stage on the four cached stage-2 bodies
  (sha256 equal to the bodies the critic judged), same models, old vs new code.
  Success: at least 3 of 4 approved with the new code.
- Result: met (4/4 on the first attempt; old code 4/4 after 6 critic calls).
  Follow-up signal: the `E_HEADLINE_EVIDENCE` rate of real requests after deploy.
