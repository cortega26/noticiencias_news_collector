# Plan 253 — todo

- [x] Añadir plan y pruebas de regresión para commits de publicación acotados.
- [x] Cambiar el publicador backend para stagear solo Markdown/imagen y restaurar sidecars generados.
- [x] Retirar el formateo de todo el clon frontend durante la validación de una publicación.
- [x] Regenerar sidecars localmente en Content Guard; hacer check-only el workflow sync-manifest.
- [x] Actualizar la documentación activa de ambos repositorios.
- [x] Abrir PRs dependientes en orden: frontend #508 primero; sus checks y despliegue de Pages pasaron.
- [x] Ejecutar las validaciones del backend sobre el PR actualizado y revisar los diffs finales.
- [x] Fusionar el collector #486 como `6ee0d4bc`; CI, Code Quality, contratos,
      seguridad, lock-sync, docs y build de imagen pasaron en `main`.
- [x] Validar el post generado en el PR y confirmar que el merge commit conserva
      exactamente el mismo árbol de fuentes.
- [x] Confirmar Publication Smoke Test manual en `main`: run #177 pasó sobre el
      mismo árbol de fuentes del merge commit `6ee0d4bc`.

## Fila del ledger al archivar (2026-12-12)

| Plan | Trabajo | Prioridad | Esfuerzo | Dependencias | Estado |
| --- | --- | --- | --- | --- | --- |
| 253 | [PR de publicación sin manifiestos compartidos](spec.md) | P1 | S–M | — | DONE — frontend PR #508 merged and Pages deployed; collector [PR #486](https://github.com/cortega26/noticiencias_news_collector/pull/486) merged as `6ee0d4bc`. PR and post-merge CI passed, including Code Quality, lock sync, contracts, integration, Docker build/container smoke, and Publication Smoke Test #177 on `main`. Real-Git regression coverage proves only the article and optional image reach the branch; no production article was published. |
