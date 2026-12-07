# Plan 250 — todo

- [ ] Re-ejecutar la prueba de referencias para cada fila del inventario.
- [ ] Borrar módulos enteros (`exceptions.py`, `full_text.py`, `council.py`, `perf_thresholds.py`) y sus pruebas.
- [ ] Borrar símbolos sueltos (logger, system, monitoring, model_registry, run workflow, rescoring legacy, shim RSS).
- [ ] Migrar los dos usos vivos del mapa de `settings.py` y borrarlo.
- [ ] Scripts y tools sin referencias; `scripts/README.md`.
- [ ] Fly: borrar `fly-*.toml`; runbook y `.gitleaks.toml`.
- [ ] Comentarios systemd, `.coverage-baseline`, `llm_routing_replay.py`.
- [ ] `make test && make inventory-check && make lint && make type`; actualizar `plans/README.md`.
