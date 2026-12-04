# Plan 235 implementation

## Status

- [x] Read audit plan and confirm exact generated bulk-reset response fields.
- [x] Confirm backend batch cap is five.
- [x] Run clean-base admin tests, lint, Astro check, and build.
- [x] Add and test the collect-poll lifecycle guard.
- [x] Restrict content reset actions and selection to eligible refinery IDs.
- [x] Preserve and display per-item failed/deferred bulk results.
- [x] Make the image upload input keyboard reachable and test focus styling.
- [x] Run all required admin checks and inspect the final diff.
- [x] Obtain the repository-required independent read-only review; all follow-up findings were fixed and the final review approved the diff.
- [x] Commit only plan 235 files in this isolated branch.

## Verification

- Baseline on 6cb1462c: 102/102 tests; lint, check, and build pass.
- Final verification and browser preview evidence are recorded in tests/README.md.
- Canonical WIP, external publishing actions, and deployment are out of scope.
