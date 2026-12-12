# Plan 255 · Conservar la cobertura editorial ante lecturas parciales

## Estado y base

- IN_PROGRESS · P1 · Esfuerzo S · Riesgo Alto · Persistencia
- Dependencias · Ninguna
- Planned at · `771c9bca` · 2026-12-12 · noticiencias_news_collector
- HEAD local al redactar · `645ca9c6`. La evidencia corresponde a la revisión de main indicada arriba.
- Rama sugerida · `advisor/255-cobertura`. Trabajar en una copia aislada. Sin commit, push, PR ni publicación sin autorización.

## Problema

El plan 252 evita volver a proponer el mismo estudio. Si un archivo presente se vuelve ilegible mientras otro sigue siendo válido, la sincronización borra la última cobertura conocida. El DOI queda disponible para una nueva candidatura hasta la siguiente lectura correcta.

## Estado actual y patrón que conservar

En news_collector/logic/workflows/published_coverage.py:119 el slug procede de `path.stem`. Las líneas 129–140 registran errores y omiten archivos. Las líneas 175–194 llaman a `_drop_rows_off_main(session, {record["slug"] for record in records})`. Esa colección solo representa lecturas satisfactorias. tests/unit/logic/workflows/test_published_coverage.py:139–173 usa `_write(tmp_path, "broken", "sources: [unclosed\n")`, la fixture db y load_registry. LAW-B6 exige identificar fallos por elemento.

## Alcance y control de cambios

Ejecutar primero `git merge-base --is-ancestor 771c9bca HEAD` y exigir salida 0. Si la copia está atrasada, usar una base que contenga la revisión auditada y estos planes sin alterar trabajo local.

`git diff --stat 771c9bca..HEAD -- news_collector/logic/workflows/published_coverage.py tests/unit/logic/workflows/test_published_coverage.py docs/PIPELINE_CONTRACTS.md`

Solo se pueden cambiar los archivos enumerados en ese comando, este plan, su todo.md y la matriz de pruebas y la fila correspondiente de `plans/README.md`. Comparar cualquier diferencia con los fragmentos anteriores. Si cambió el comportamiento de partida, detener y registrar la discrepancia.

## Paso 0 · Línea base

Leer AGENTS.md y docs/AGENTS.md. Usar Python 3.13+, SQLite temporal y fixtures locales. Actualizar spec y todo antes de modificar el comportamiento. Ejecutar en orden desde la raíz. Todos los comandos para el ejecutor son declarados, sin ejecución de estas suites durante la planificación.

- `make bootstrap` · declared · salida 0
- `make lint && make type && make test` · declared · salida 0
- `make test-boundaries` · declared · salida 0
- `make docs-check` · declared · salida 0
- `make test-integration` · declared · salida 0
- `.venv/bin/python -m pytest --no-cov tests/unit/logic/workflows/test_published_coverage.py` · declared · salida 0

Confirmar que se recogieron pruebas. Si falla la base, registrar comando y salida, detener sin mezclar reparaciones ajenas.

## Paso 1 · Pruebas de regresión

Con SQLite real y tmp_path, sincroniza dos posts con DOI distintos. Corrompe uno y actualiza el otro. Comprueba que se conserva el DOI, refinery_id y texto anterior del ilegible, se actualiza el sano y se devuelve 1. Repara el primero con DOI nuevo y sincroniza dos veces. Luego bórralo realmente con el segundo aún válido. Cubre además todos ilegibles, directorio vacío, ilegible sin historial y PR cerrado.

Ejecutar `.venv/bin/python -m pytest --no-cov tests/unit/logic/workflows/test_published_coverage.py`. Debe fallar por la condición descrita, con los casos de control todavía verdes. Si la regresión no aparece, revisar la premisa antes de editar producción.

## Paso 2 · Cambio acotado

En una sola enumeración materializa los paths *.md antes del parseo. Separa slugs observados de registros válidos. Comparte el recorrido internamente sin cambiar la interfaz de read_post_records. Solo los registros válidos actualizan datos. Pasa todos los slugs presentes a la poda y conserva el filtro de PR vivos. Sin registros válidos, falla antes de escribir. Mantén el conteo de éxitos y el log individual. Documenta en PIPELINE_CONTRACTS el significado del retorno y la retención temporal.

Ejecutar `.venv/bin/python -m pytest --no-cov tests/unit/logic/workflows/test_published_coverage.py`. Exigir salida 0 con los nuevos casos incluidos.

## Paso 3 · Aceptación y cierre

La secuencia de conteos debe ser 2, 1, 2, 2, 1. En la segunda pasada find_doi_coverage aún identifica el post original. Tras la reparación solo cuenta el DOI nuevo de ese post. Tras borrado real desaparece su fila. Sin lecturas válidas debe producirse ValueError y el registro debe quedar idéntico. Ejecuta también `make docs-check`.

Repetir las pruebas tras cada unidad de trabajo. Adjuntar conteos y resultados de la ejecución aislada con datos de prueba. Repetir los controles del paso 0 salvo instalación. Exigir salida 0, sin pruebas omitidas del flujo afectado.

- [x] Registrar la regresión observada con las pruebas del paso 1.
- [x] Aplicar el cambio del paso 2 y verificar la suite focalizada.
- [x] Adjuntar evidencia del paso 3 y de todos los controles finales.
- [x] Revisar el diff y actualizar el índice con el estado comprobado.

Verificar `git diff --check` sin errores, `git diff --name-only origin/main...HEAD` y `git status --short` dentro del alcance. Registrar evidencia local, CI y despliegue por separado. Mantener TODO hasta iniciar, IN_PROGRESS durante ejecución y DONE solo con los requisitos de cierre del repositorio.

## Límites y mantenimiento

No alterar umbrales, reglas de DOI, identidad, esquema SQL ni política de cierre de PR. Detener si el listado no puede completarse de forma fiable o la fuente deja de ser un checkout completo. Ante un fallo de enumeración, abortar la poda. Revisar esta distinción al añadir extensiones de archivo. Detener si hacen falta cambios fuera del alcance o si la misma verificación falla dos veces tras intentar corregirla.

## Verificación local · 2026-12-12

El caso de lectura parcial falló antes de la corrección. Con SQLite real se conservaron las referencias del archivo ilegible y se retiraron tras una eliminación real. Se agregó una prueba para el directorio ausente tras detectar que Refinery necesita ValueError para conservar el registro anterior. Pasaron 14 pruebas.

Pendiente de integración y CI remota.
