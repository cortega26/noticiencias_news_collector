# 255 · Matriz de pruebas

Ampliar las suites existentes. Esta matriz especifica las pruebas que debe implementar el ejecutor.

## Regresión

Con SQLite real y tmp_path, sincroniza dos posts con DOI distintos. Corrompe uno y actualiza el otro. Comprueba que se conserva el DOI, refinery_id y texto anterior del ilegible, se actualiza el sano y se devuelve 1. Repara el primero con DOI nuevo y sincroniza dos veces. Luego bórralo realmente con el segundo aún válido. Cubre además todos ilegibles, directorio vacío, ilegible sin historial y PR cerrado.

## Comando declarado

`.venv/bin/python -m pytest --no-cov tests/unit/logic/workflows/test_published_coverage.py`

Esperar fallo específico antes del cambio y salida 0 después. Registrar conteo y evidencia en todo.md.

## Resultado observable

La secuencia de conteos debe ser 2, 1, 2, 2, 1. En la segunda pasada find_doi_coverage aún identifica el post original. Tras la reparación solo cuenta el DOI nuevo de ese post. Tras borrado real desaparece su fila. Sin lecturas válidas debe producirse ValueError y el registro debe quedar idéntico. Ejecuta también `make docs-check`.
