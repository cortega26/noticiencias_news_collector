# Plan 253 — pruebas

Prueba de regresión prevista:

- `tests/unit/publishing/test_github_publisher_mock.py`: repositorio Git temporal con archivos de artículo, imagen y sidecars rastreados o recién creados; verificar que el commit remoto contiene solo artículo/imagen y que el clon local restaura o elimina cada sidecar generado.
- `tests/decompose_refinery/test_target_repo_publication.py`: verificar que el flujo pasa solo esos paths al publicador.
- `tests/unit/refinery/test_published_content.py`: verificar que la baja declara sus artifacts intencionales y no recurre a stagear todo el checkout.
- `tests/unit/logic/workflows/test_frontend_publication_validation_coverage.py`: verificar que la validación ya no ejecuta Prettier sobre todo el clon.

La comprobación del YAML de frontend se cubre revisando que se mantiene el job `sync-manifest`, tiene permisos de lectura y no incluye pasos de commit/push. Content Guard y su build se verifican con las puertas requeridas de Astro.
