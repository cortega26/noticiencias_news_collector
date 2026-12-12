# 257 · Matriz de pruebas

Ampliar las suites existentes. Esta matriz especifica las pruebas que debe implementar el ejecutor.

## Regresión

Amplía las pruebas perf con TestClient real, 100 filas deterministas y logs, más un cliente de frontera para respuesta 422 y cursor opaco. Comprueba igualdad exacta del cursor enviado con el recibido, páginas disjuntas y orden contra consulta de referencia. Cubre dataset insuficiente, samples=0, percentil con 30 valores 1…30 y limpieza tras éxito y excepción. Fija el output bajo tmp_path.

## Comando declarado

`.venv/bin/python -m pytest --no-cov --timeout=120 tests/perf/test_serving_api_perf.py tests/test_serving_api.py`

Esperar fallo específico antes del cambio y salida 0 después. Registrar conteo y evidencia en todo.md.

## Resultado observable

Ejecuta dos veces `.venv/bin/python -m scripts.benchmark_serving_api --articles 100 --score-logs-per-article 3 --samples 3 --seed 42 --output "$dir/run.json"` con `dir=$(mktemp -d)` distinto cada vez. Exige seis casos, mismo checksum, bytes y contadores por caso entre corridas, un SELECT, tres huellas no vacías, min ≤ p50 ≤ p95 ≤ max y ruta SQLite ya ausente. La serie 1…30 debe dar p95=29. Un 422 no genera informe exitoso. Ejecuta `make perf` y confirma pruebas recogidas sin SKIPPED global.
