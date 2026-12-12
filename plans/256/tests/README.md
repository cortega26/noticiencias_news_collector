# 256 · Matriz de pruebas

Ampliar las suites existentes. Esta matriz especifica las pruebas que debe implementar el ejecutor.

## Regresión

Reutiliza api_client y db_manager de tests/test_serving_admin_api.py:1050–1089. Crea un artículo publishing sin published_at con audit, publication y error_message identificables. Registra su PR con register_in_flight como en test_published_coverage.py:158. Ejecuta POST /v1/admin/articles/{article_id}/reprocess autenticado. Comprueba 409, igualdad de campos tras recargar en otra sesión y persistencia del DOI antes y después de sincronizar un main con otro post. Conserva 404 para ausente, 200 para completed rechazado y pending repetido, y autenticación obligatoria.

## Comando declarado

`.venv/bin/python -m pytest --no-cov tests/test_serving_admin_api.py tests/unit/logic/workflows/test_published_coverage.py`

Esperar fallo específico antes del cambio y salida 0 después. Registrar conteo y evidencia en todo.md.

## Resultado observable

El reset que pierde la carrera nunca pisa publishing ni borra datos del intento. El caso sin carrera responde 409 dos veces y conserva el DOI. El camino permitido sigue devolviendo updated=1. Ejecuta `make test-contracts && make admin-contracts-check && make docs-check` con salida 0. No simules la base de datos ni cierres PR reales.
