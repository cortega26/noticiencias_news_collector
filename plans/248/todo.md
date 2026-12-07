# Plan 248 — todo

- [ ] Drift check contra `018c230a`; verificar que `_deploy` tiene `config/prompts.yaml`.
- [ ] Helper atómico con pruebas.
- [ ] Migrar las 6 copias y los escritores no atómicos (`sources.py`, `strategy_lock_manager.py`, `published_content.py:197` si 245 no lo hizo).
- [ ] `sources.yaml` ilegible → excepción; `save_sources` vía `SourceCatalogWorkflow`.
- [ ] Prompts: error de arranque; glosario y entidades vacíos con marca en el reporte.
- [ ] `make lint && make lint-imports && make type`; actualizar `plans/README.md`.
