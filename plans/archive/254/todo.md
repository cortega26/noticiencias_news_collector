# Plan 254 — todo

- [x] Añadir `meteorjson` y su extra de imports compatibles; excluir `orjson` de locks y de la instalación.
- [x] Añadir override seguro de `css-what` y actualizar los locks de admin y evaluador editorial para resolver los advisories.
- [x] Alinear Docker, CI y las instrucciones de instalación con los locks hash-pinned.
- [x] Añadir regresiones para el proveedor JSON seguro, la ausencia de `orjson` en locks y la reescritura estricta de metadata de Scrapling.
- [x] Configurar todos los `pip-audit` de locks con `--disable-pip --require-hashes` para auditar los pines completos sin reactivar la resolución vulnerable de `orjson`.
- [x] Ejecutar auditorías, calidad, pruebas de enriquecimiento, build/test de admin y revisar los diffs.
- [x] Verificar Code Quality, auditorías de dependencias, Docker y CI en el PR y en `main`;
      PR #486 quedó fusionado como `6ee0d4bc`.

## Fila del ledger al archivar (2026-12-12)

| Plan | Trabajo | Prioridad | Esfuerzo | Dependencias | Estado |
| --- | --- | --- | --- | --- | --- |
| 254 | [Bloquear dependencias vulnerables en el gate de calidad](spec.md) | P0 | M | — | DONE — [PR #486](https://github.com/cortega26/noticiencias_news_collector/pull/486) replaces vulnerable `orjson`, fixes the `css-what` and editorial-eval audit blockers, and keeps pip/npm security gates enabled; PR and post-merge Code Quality/audit checks passed. `meteorjson` support is announced through 2027-05-31; revalidate the bridge before then. |
