# Plan 246 — todo

- [ ] Drift check contra `018c230a`.
- [ ] Medir la duración real de `npm ci`/build/lint en producción para fijar los timeouts por defecto.
- [ ] Timeout por paso en `_default_command_runner` y causa `timeout` en el resultado.
- [ ] Helper único de entorno git (baja velocidad + `kill_after_timeout`); migrar `published_content.py`.
- [ ] Timeout de ciclo en `run_collector_continuous.py`.
- [ ] `AbortSignal.timeout` en `api.ts` y `openapiClient.ts`.
- [ ] Pruebas, `make lint && make type && make admin-test`; actualizar `plans/README.md`.
