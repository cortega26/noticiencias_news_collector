# Plan 244 implementation

## Status

- [x] Evidence: 4 drafts with `doi.org` 404; cause in `doi_of`.
- [x] `normalize_doi` + regexes without `?`/`#` (primary_sources, source_integrity).
- [x] Tests: 6 new; focused editorial suite 70 passed. Full unit suite: 3959 passed. `test_unreviewed_seed_corpus_records_are_excluded_from_evaluation` failed on any fresh checkout (it wrote to `.hypothesis/`, which only exists after a Hypothesis run); it now uses `tmp_path`.
- [x] PR #472 merged (`4fb6a258`), deployed with `deploy_runtime.py --apply` 2026-12-06. Run 244 (PR #484, 2026-12-07) already writes `doi: 10.64898/2026.11.12.766166` from an RSS URL with `v1?rss=1`.
- [x] Frontend: DOIs of #477/#479/#481/#482 corrected (each one verified: `doi.org` 302) and merged. Deploy callbacks completed attempts 52/54/56 via plan 243 `content_drift` (first live use). Live page of #477: `https://doi.org/10.64898/2026.11.18.767653` → 302.

## Fila del ledger al archivar (2026-12-07)

| Plan | Trabajo | Prioridad | Esfuerzo | Dependencias | Estado |
| --- | --- | --- | --- | --- | --- |
| 244 | [DOIs que resuelven (versión de preprint y query string)](spec.md) | P1 | XS | — | DONE — PR #472 (`4fb6a258`), desplegado 2026-12-06; borradores corregidos y publicados. `doi_of` aceptaba `?rss=1` y `v1` en enlaces de bioRxiv; `doi.org` respondía 404 en 4 borradores. `normalize_doi` única. |
