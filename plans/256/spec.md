# Plan 256 · Rechazar el reproceso de artículos en publicación activa

## Estado y base

- IN_PROGRESS · P1 · Esfuerzo M · Riesgo Alto · API y persistencia
- Dependencias · Plan 255 para estabilizar la prueba de sincronización antes de probar el reproceso.
- Planned at · `771c9bca` · 2026-12-12 · noticiencias_news_collector
- HEAD local al redactar · `645ca9c6`. La evidencia corresponde a la revisión de main indicada arriba.
- Rama sugerida · `advisor/256-reproceso`. Trabajar en una copia aislada. Sin commit, push, PR ni publicación sin autorización.

## Problema

Reprocesar desde administración puede borrar la información de un PR aún abierto. Un artículo publishing sin published_at dejaría de contar para la protección por DOI inmediatamente. El estado de procesamiento y la publicación efectiva son distintos según ADR-0005.

## Estado actual y patrón que conservar

news_collector/serving/api.py:2667 delega en `ok = manager.reset_article_for_reprocess(article_id)`. storage/database.py:904–905 bajo news_collector reenvía un bool. En news_collector/storage/article_repository.py:1638–1648 se ejecutan `article.processing_status = PENDING_STATUS` y `metadata.pop("publication", None)`. published_coverage.py:159–163 y 223 cuenta publishing o published_at. El patrón de error de serving/api.py:1461 es `raise HTTPException(status_code=409, detail=result.detail)`. LAW-B4 reserva las escrituras para storage.

## Alcance y control de cambios

Ejecutar primero `git merge-base --is-ancestor 771c9bca HEAD` y exigir salida 0. Si la copia está atrasada, usar una base que contenga la revisión auditada y estos planes sin alterar trabajo local.

`git diff --stat 771c9bca..HEAD -- news_collector/storage/article_repository.py news_collector/storage/database.py news_collector/serving/api.py tests/test_serving_admin_api.py tests/unit/logic/workflows/test_published_coverage.py docs/PIPELINE_CONTRACTS.md`

Solo se pueden cambiar los archivos enumerados en ese comando, este plan, su todo.md y la matriz de pruebas y la fila correspondiente de `plans/README.md`. Comparar cualquier diferencia con los fragmentos anteriores. Si cambió el comportamiento de partida, detener y registrar la discrepancia.

## Paso 0 · Línea base

Leer AGENTS.md y docs/AGENTS.md. Usar Python 3.13+, SQLite temporal y fixtures locales. Actualizar spec y todo antes de modificar el comportamiento. Ejecutar en orden desde la raíz. Todos los comandos para el ejecutor son declarados, sin ejecución de estas suites durante la planificación.

- `make bootstrap` · declared · salida 0
- `make lint && make type && make test` · declared · salida 0
- `make test-boundaries` · declared · salida 0
- `make docs-check` · declared · salida 0
- `make test-integration` · declared · salida 0
- `make test-contracts && make admin-contracts-check` · declared · salida 0
- `.venv/bin/python -m pytest --no-cov tests/test_serving_admin_api.py tests/unit/logic/workflows/test_published_coverage.py` · declared · salida 0

Confirmar que se recogieron pruebas. Si falla la base, registrar comando y salida, detener sin mezclar reparaciones ajenas.

## Paso 1 · Pruebas de regresión

Reutiliza api_client y db_manager de tests/test_serving_admin_api.py:1050–1089. Crea un artículo publishing sin published_at con audit, publication y error_message identificables. Registra su PR con register_in_flight como en test_published_coverage.py:158. Ejecuta POST /v1/admin/articles/{article_id}/reprocess autenticado. Comprueba 409, igualdad de campos tras recargar en otra sesión y persistencia del DOI antes y después de sincronizar un main con otro post. Conserva 404 para ausente, 200 para completed rechazado y pending repetido, y autenticación obligatoria.

Ejecutar `.venv/bin/python -m pytest --no-cov tests/test_serving_admin_api.py tests/unit/logic/workflows/test_published_coverage.py`. Debe fallar por la condición descrita, con los casos de control todavía verdes. Si la regresión no aparece, revisar la premisa antes de editar producción.

## Paso 2 · Cambio acotado

En el repositorio aplica una escritura condicional por id y estado esperado que excluya publishing. Evita el intervalo entre leer y escribir con un UPDATE condicionado dentro de la transacción. Si falla, distingue ausencia de conflicto sin forzar la escritura. Mantén bool para éxito y ausencia, propaga un conflicto de dominio tipado hasta el adaptador HTTP y tradúcelo allí a 409 con detalle estable. Conserva los metadatos ajenos al reinicio. Documenta la respuesta en PIPELINE_CONTRACTS. Con dos sesiones SQLite independientes, ordena que la publicación se confirme después de la lectura y antes del intento de reset. No uses sleeps.

Ejecutar `.venv/bin/python -m pytest --no-cov tests/test_serving_admin_api.py tests/unit/logic/workflows/test_published_coverage.py`. Exigir salida 0 con los nuevos casos incluidos.

## Paso 3 · Aceptación y cierre

El reset que pierde la carrera nunca pisa publishing ni borra datos del intento. El caso sin carrera responde 409 dos veces y conserva el DOI. El camino permitido sigue devolviendo updated=1. Ejecuta `make test-contracts && make admin-contracts-check && make docs-check` con salida 0. No simules la base de datos ni cierres PR reales.

Repetir las pruebas tras cada unidad de trabajo. Adjuntar conteos y resultados de la ejecución aislada con datos de prueba. Repetir los controles del paso 0 salvo instalación. Exigir salida 0, sin pruebas omitidas del flujo afectado.

- [x] Registrar la regresión observada con las pruebas del paso 1.
- [x] Aplicar el cambio del paso 2 y verificar la suite focalizada.
- [x] Adjuntar evidencia del paso 3 y de todos los controles finales.
- [x] Revisar el diff y actualizar el índice con el estado comprobado.

Verificar `git diff --check` sin errores, `git diff --name-only origin/main...HEAD` y `git status --short` dentro del alcance. Registrar evidencia local, CI y despliegue por separado. Mantener TODO hasta iniciar, IN_PROGRESS durante ejecución y DONE solo con los requisitos de cierre del repositorio.

## Límites y mantenimiento

No modificar la regla de cobertura, cancelar intentos, cambiar artículos desplegados, regenerar contratos manualmente ni añadir un desbloqueo automático por antigüedad. Detener si la recuperación de intentos abandonados requiere este mismo reset sin reconciliación, si otro consumidor no admite el conflicto o si el contrato generado exige ampliar alcance. Revisar cada nuevo estado activo frente al predicado de escritura. Detener si hacen falta cambios fuera del alcance o si la misma verificación falla dos veces tras intentar corregirla.

## Verificación local · 2026-12-12

Dos casos devolvieron 200 antes del cambio y 409 después. Se verificaron dos sesiones SQLite, conservación de metadatos y del DOI tras sincronizar, permisos, recurso ausente e idempotencia. Pasaron el contrato OpenAPI y la comprobación de tipos generados del administrador.

Pendiente de integración y CI remota.
