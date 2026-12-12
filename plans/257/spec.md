# Plan 257 · Medir solicitudes válidas y paginación real en el benchmark

## Estado y base

- IN_PROGRESS · P2 · Esfuerzo M · Riesgo Medio · Rendimiento y pruebas
- Dependencias · Ninguna
- Planned at · `771c9bca` · 2026-12-12 · noticiencias_news_collector
- HEAD local al redactar · `645ca9c6`. La evidencia corresponde a la revisión de main indicada arriba.
- Rama sugerida · `advisor/257-benchmark`. Trabajar en una copia aislada. Sin commit, push, PR ni publicación sin autorización.

## Problema

La medición reconstruye cursores con menos precisión que el servidor y cronometra incluso errores HTTP. Con semilla 42, 10 000 artículos y páginas de 20, la simulación del redondeo avanza 59 posiciones únicas tras tres páginas. El informe describe caché fría aunque solo mide tras calentar. Esto sesga las comparaciones de rendimiento.

## Estado actual y patrón que conservar

En scripts/benchmark_serving_api.py:237–254 se forma `payload = f"{score:.6f}|{collected}|{last['id']}"`. news_collector/serving/api.py:595 usa precisión completa y :1693–1701 devuelve pagination.next_cursor. En el script :84,101,174 date_from coincide con la fecha más reciente. :181–192 devuelve `return elapsed_ms, len(body)` con anotación de tres valores. :208,326–327 deja la carpeta de mkdtemp. :264–302 calcula p95 truncado y reutiliza el contador de otra consulta. tests/perf/test_serving_api_perf.py:48 usa seed_database y :98–125 exige un SELECT y un máximo de 32 000 bytes. Los tiempos son descriptivos.

## Alcance y control de cambios

Ejecutar primero `git merge-base --is-ancestor 771c9bca HEAD` y exigir salida 0. Si la copia está atrasada, usar una base que contenga la revisión auditada y estos planes sin alterar trabajo local.

`git diff --stat 771c9bca..HEAD -- scripts/benchmark_serving_api.py tests/perf/test_serving_api_perf.py docs/performance_baselines.md`

Solo se pueden cambiar los archivos enumerados en ese comando, este plan, su todo.md y la matriz de pruebas y la fila correspondiente de `plans/README.md`. Comparar cualquier diferencia con los fragmentos anteriores. Si cambió el comportamiento de partida, detener y registrar la discrepancia.

## Paso 0 · Línea base

Leer AGENTS.md y docs/AGENTS.md. Usar Python 3.13+, SQLite temporal y fixtures locales. Actualizar spec y todo antes de modificar el comportamiento. Ejecutar en orden desde la raíz. Todos los comandos para el ejecutor son declarados, sin ejecución de estas suites durante la planificación.

- `make bootstrap` · declared · salida 0
- `make lint && make type && make test` · declared · salida 0
- `make test-boundaries` · declared · salida 0
- `make perf` · declared · salida 0
- `.venv/bin/python -m pytest --no-cov --timeout=120 tests/perf/test_serving_api_perf.py tests/test_serving_api.py` · declared · salida 0

Confirmar que se recogieron pruebas. Si falla la base, registrar comando y salida, detener sin mezclar reparaciones ajenas.

## Paso 1 · Pruebas de regresión

Amplía las pruebas perf con TestClient real, 100 filas deterministas y logs, más un cliente de frontera para respuesta 422 y cursor opaco. Comprueba igualdad exacta del cursor enviado con el recibido, páginas disjuntas y orden contra consulta de referencia. Cubre dataset insuficiente, samples=0, percentil con 30 valores 1…30 y limpieza tras éxito y excepción. Fija el output bajo tmp_path.

Ejecutar `.venv/bin/python -m pytest --no-cov --timeout=120 tests/perf/test_serving_api_perf.py tests/test_serving_api.py`. Debe fallar por la condición descrita, con los casos de control todavía verdes. Si la regresión no aparece, revisar la premisa antes de editar producción.

## Paso 2 · Cambio acotado

Consume pagination.next_cursor y elimina los dos codificadores manuales. Conserva la clave deep_cursor y documenta que mide la cuarta página. Rechaza menos de 80 filas, muestras no positivas y logs negativos antes de crear SQLite. Ajusta date_from al primer cuartil temporal desde el extremo reciente, con al menos 20 filas. Valida HTTP y forma después de detener el reloj en preparación, calentamiento, muestras y EXPLAIN. Corrige el tipo de retorno. Calcula p95 por rango superior ceil(0.95*n), conserva la mediana, separa recuentos por muestra del sondeo EXPLAIN y falla si varían. Usa TemporaryDirectory y cierra cliente y manager antes de salir. Actualiza docstring y guía para describir únicamente latencia caliente, bytes, recuentos y los tres casos con huella. Identifica el cambio de protocolo sin sobrescribir el histórico.

Ejecutar `.venv/bin/python -m pytest --no-cov --timeout=120 tests/perf/test_serving_api_perf.py tests/test_serving_api.py`. Exigir salida 0 con los nuevos casos incluidos.

## Paso 3 · Aceptación y cierre

Ejecuta dos veces `.venv/bin/python -m scripts.benchmark_serving_api --articles 100 --score-logs-per-article 3 --samples 3 --seed 42 --output "$dir/run.json"` con `dir=$(mktemp -d)` distinto cada vez. Exige seis casos, mismo checksum, bytes y contadores por caso entre corridas, un SELECT, tres huellas no vacías, min ≤ p50 ≤ p95 ≤ max y ruta SQLite ya ausente. La serie 1…30 debe dar p95=29. Un 422 no genera informe exitoso. Ejecuta `make perf` y confirma pruebas recogidas sin SKIPPED global.

Repetir las pruebas tras cada unidad de trabajo. Adjuntar conteos y resultados de la ejecución aislada con datos de prueba. Repetir los controles del paso 0 salvo instalación. Exigir salida 0, sin pruebas omitidas del flujo afectado.

- [x] Registrar la regresión observada con las pruebas del paso 1.
- [x] Aplicar el cambio del paso 2 y verificar la suite focalizada.
- [x] Adjuntar evidencia del paso 3 y de todos los controles finales.
- [x] Revisar el diff y actualizar el índice con el estado comprobado.

Verificar `git diff --check` sin errores, `git diff --name-only origin/main...HEAD` y `git status --short` dentro del alcance. Registrar evidencia local, CI y despliegue por separado. Mantener TODO hasta iniciar, IN_PROGRESS durante ejecución y DONE solo con los requisitos de cierre del repositorio.

## Límites y mantenimiento

No cambiar la API, el esquema, los índices SQL ni el archivo histórico reports/perf/serving_api.json. Detener si hay consumidores que requieran conservar datasets pequeños o dependan de la persistencia de db_path. Comparar solo corridas con el mismo protocolo, corpus y entorno. No derivar un SLO de producción de SQLite. Detener si hacen falta cambios fuera del alcance o si la misma verificación falla dos veces tras intentar corregirla.

## Verificación local · 2026-12-12

Ocho regresiones fallaron antes de implementar sus correcciones. Pasaron 39 pruebas de rendimiento y API. Dos corridas con 100 artículos, tres logs, tres muestras y semilla 42 dieron el mismo checksum 51c2d3fde795cbac, seis casos con un SELECT por solicitud y tres huellas idénticas entre corridas. Sin --output se imprime el informe sin escribir el histórico.

Pendiente de integración y CI remota.
