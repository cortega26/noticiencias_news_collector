# Plan 253: PR de publicación sin manifiestos compartidos

## Objetivo

Publicaciones simultáneas de artículos distintos deben generar PRs independientes que no compitan por manifiestos JSON compartidos ni incorporen artefactos ajenos. Los chequeos deben reconstruir y validar esos sidecars en su espacio de trabajo.

## Evidencia y causa

- `TargetRepoPublicationWorkflow._commit_and_push` delega a `GitHubPublisher.commit_and_push`, que ejecuta `git add -A`.
- `TargetRepoWriter.write_article` actualiza `src/content/posts/refinery_manifest.json`; la validación también genera `data/image-derivatives-manifest.json`, y otras salidas pueden quedar modificadas en el clon.
- `.github/workflows/sync-image-derivatives-manifest.yml` vuelve a generar y empuja el manifiesto compartido a cada rama `content/update-*`.
- La validación del backend también formatea todo el clon frontend antes de lint, ampliando las modificaciones posibles.

Cada PR cambia un objeto JSON compartido completo. Tras fusionar un artículo, la rama de otro artículo puede entrar en conflicto aunque el contenido sea independiente.

## Decisiones

1. Todos los commits de publicación deben recibir una lista explícita de paths; se elimina el `git add -A` implícito. La publicación de un artículo agrega solo su Markdown y, cuando exista, su imagen nueva.
2. El flujo de baja conserva sus artifacts de dominio explícitos: artículo eliminado, manifiesto Refinery, allowlist de placeholders y smoke check de rutas. La lista impide capturar salidas ajenas del checkout.
3. Después del commit de un artículo nuevo, el publicador restaura los sidecars rastreados y elimina los sidecars generados que no existen en la revisión base, para que la siguiente publicación empiece limpia. Solo limpia las rutas generadas declaradas y opera sobre el clon aislado de Refinery; no descarta cambios del checkout principal del usuario.
4. La validación formatea solo el post nuevo y deja que lint reporte cualquier problema preexistente del frontend; no reescribe el repositorio entero.
5. Content Guard y el check `sync-manifest` regeneran los sidecars y los validan en su propio workspace, sin empujarlos a la rama del artículo.
6. Se conservan los nombres de los checks requeridos y la validación estricta del manifiesto generado.

## Criterios de aceptación

- Un commit de publicación incluye únicamente el archivo Markdown del artículo y su imagen materializada.
- Ninguna llamada de producción al publicador puede stagear archivos sin declarar el allowlist.
- El manifiesto Refinery, el manifiesto de derivados, el allowlist de placeholders y las métricas no aparecen en el commit del artículo.
- El checkout de destino queda limpio tras la publicación, incluidos los sidecars generados rastreados o nuevos que no se commitean.
- `sync-manifest` termina verde sin crear commits en la rama.
- Content Guard regenera los sidecars antes de lint; el build sigue regenerando y consumiendo el manifiesto completo.
- Pruebas de regresión cubren el staging selectivo y la limpieza del checkout.

## Verificación

Backend:

- `pytest tests/unit/publishing/test_github_publisher_mock.py tests/decompose_refinery/test_target_repo_publication.py tests/unit/logic/workflows/test_frontend_publication_validation_coverage.py`
- `make lint`, `make type`, `make test`, `make test-boundaries`, `make quality-gate`
- `make inventory-check` y, solo si detecta nuevos archivos del plan, `make inventory-refresh`

Frontend:

- `npm run lint`
- `npm run typecheck`
- `npm run validate:content`
- `npm run build`
- `npm run test:dist`
- `npm run test:audit`

También se inspeccionarán los diffs de ambos PRs y los checks remotos antes de reportar el resultado.
