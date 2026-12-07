# Plan 244 implementation

## Status

- [x] Evidence: 4 drafts with `doi.org` 404; cause in `doi_of`.
- [x] `normalize_doi` + regexes without `?`/`#` (primary_sources, source_integrity).
- [x] Tests: 6 new; focused editorial suite 70 passed. Full unit suite: 3959 passed. `test_unreviewed_seed_corpus_records_are_excluded_from_evaluation` failed on any fresh checkout (it wrote to `.hypothesis/`, which only exists after a Hypothesis run); it now uses `tmp_path`.
- [ ] PR, CI green, merge and deploy (`make deploy-runtime ARGS=--apply`).
- [ ] Frontend: DOIs of #477/#479/#481/#482 corrected before their merge.
