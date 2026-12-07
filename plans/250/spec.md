# Plan 250: Eliminar código muerto verificado

> **Instrucciones para el ejecutor**: antes de borrar cada símbolo, vuelve a probar que
> tiene cero referencias. Si aparece una referencia nueva, deja ese símbolo y anótalo.
> Al terminar, actualiza la fila del plan en `plans/README.md`.
>
> **Drift check**: `git diff --stat 018c230a..HEAD -- news_collector scripts tools`
> (solo para saber qué revisar; los cambios ajenos no bloquean, pero cada símbolo se re-verifica).

## Estado

- **Prioridad**: P3 · **Esfuerzo**: S–M · **Riesgo**: BAJO (con la prueba de referencias)
- **Depende de**: 249, para `source_integrity._doi_of` (se borra allí, no aquí)
- **Categoría**: deuda técnica · **Planificado en**: `018c230a`, 2026-12-07
- [Informe](../audit-2026-12-07.md), hallazgo 13

## Prueba de referencias (obligatoria por símbolo)

```bash
git grep -n "<símbolo>" -- ':!plans' ':!archive' ':!*.md' ':!.coverage-baseline'
```

Solo cuenta como referencia viva el código en `news_collector/`, `scripts/`, `tools/`,
`apps/`, `alembic/`, `Makefile`, `config/systemd/` y `.github/`. Las pruebas que solo
ejercitan el símbolo muerto se borran con él.

## Inventario (verificado en `018c230a`)

| Símbolo o archivo | Referencias vivas | Acción |
| --- | --- | --- |
| `news_collector/exceptions.py` | 0 (ni pruebas) | borrar |
| `collectors/full_text.py` (`fetch_full_article`) | solo `tests/test_full_text.py`, `tests/unit/security/test_full_text_ssrf.py` | borrar con sus pruebas |
| `editorial/council.py` (`EditorialCouncil`) | solo 5 archivos de prueba | borrar con sus pruebas; ajustar `test_explicit_config_editorial_101.py` y `test_registry_consumer_guards.py` si solo lo mencionan |
| `utils/logger.py:354` `CollectionSessionLogger`, `:449` `log_function_calls` | 0 | borrar |
| `system/__init__.py:540` `run_quick_collection` | 0 | borrar |
| `monitoring/common.py:179` `serialize_payload` | 0 | borrar |
| `infrastructure/llm/model_registry.py:163` `is_pinned_mode_enabled` | 0 | borrar |
| `publication_run_workflow.py:1171` `_find_waiting_request` | 0 | borrar |
| `get_completed_articles_for_rescoring` (`article_repository.py:1377`, `database.py:862`) | solo pruebas; el docstring dice "retained for existing tests only" (plan 124) | borrar y migrar esas pruebas a la variante `_page` |
| `rss_collector.py:138` `_create_session` | shim no-op deprecado | borrar si no hay llamadas |
| `config/settings.py:80-110`, mapa de alias deprecados | vivos: `LLM_SYSTEM_AVAILABLE` y `alembic/env.py:14` (`DATABASE_CONFIG`) | migrar los dos usos a `get_runtime_config()` y borrar el mapa; si algún alias tiene más usos, conservar solo ese |
| `config/perf_thresholds.py` | 0 | borrar |
| `fly-serving.toml`, `fly-tunnel.toml` | `.gitleaks.toml`, `audit/00_inventory.json`; `todo-oci-hosting-migration.md:61-64` registra que las apps de Fly se destruyeron | borrar y actualizar `docs/RUNBOOK_LOCAL_DEV.md:207-208` |
| `scripts/debug/*.py` (9), `scripts/train_production.sh`, `scripts/verify_gitleaks_checksum_test.sh` | 0 | borrar y actualizar `scripts/README.md` |
| `scripts/reproduce_scoring_bug.py`, `repair_images.py`, `generate_autonomous_report.py` | solo `scripts/README.md` | borrar (no tocar `verify_fix.py`: es del plan 236) |
| `tools/diagnose_refinery_path.py`, `tools/portability_path_fix.py` | 0 (la segunda solo en `.gitignore`) | borrar |
| `publication_pipeline.py:832-843`, inyector de artículos mock en modo dev; `:82`, `DB_PATH` comentado | — | borrar |
| Comentarios de `config/systemd/noticiencias-{admin,daily-publish,reconcile-publications,webhooks-pull}.service` que citan `scripts/ops/deploy_runtime.sh` | el script ahora es `.py` | corregir el texto |
| `.coverage-baseline:1426` (`utils/full_text.py`, que ya no existe) | — | regenerar la línea base con el target existente |
| `scripts/llm_routing_replay.py:6` "Phase 3 is TODO" | el benchmark se cerró el 2026-09-23 | borrar el comentario |

**No tocar**: `apps/refinery/` ni sus alias por `sys.modules` (`AGENTS.md:68`).

## Comandos

| Propósito | Comando | Esperado |
| --- | --- | --- |
| Suite | `make test` | verde |
| Inventario | `make inventory-check` (si falla: `make inventory-refresh` y repetir) | exit 0 |
| Dependencias | `make deps-check` | sin dependencias nuevas sin uso |
| Lint, tipos, docs | `make lint && make type && make docs-check` | exit 0 |

## Condiciones STOP

- Algún símbolo tiene una referencia dinámica (`getattr`, cadena en `config.toml`, entrada de `pyproject` o unidad systemd).
- Borrar el mapa de `settings.py` rompe `alembic upgrade head` en una base de prueba.

## Criterios de cierre

- [ ] Cada fila de la tabla borrada o anotada con la referencia que la salvó.
- [ ] `make test && make inventory-check && make lint && make type` en verde.
- [ ] Fila del plan actualizada.
