# Plan 251: Ratchet de `except` ciego, errores de admin sin detalles internos e higiene de la raíz

> **Instrucciones para el ejecutor**: sigue el plan paso a paso. Si ocurre una
> condición STOP, detente e informa. Al terminar, actualiza la fila del plan en
> `plans/README.md`.
>
> **Drift check**: `git diff --stat 018c230a..HEAD -- pyproject.toml news_collector/serving/api.py news_collector/serving/admin_images.py .gitignore`

## Estado

- **Prioridad**: P3 · **Esfuerzo**: M (fases A y C: S; fase B: M, por lotes)
- **Depende de**: 245, 246 y 248 (corrigen los `except` más graves antes de fijar la línea base)
- **Categoría**: sad paths / higiene · **Planificado en**: `018c230a`, 2026-12-07
- [Informe](../audit-2026-12-07.md), hallazgos 14 y 15

## Por qué importa

La regla del dueño es que todo fallo suene, salvo una justificación escrita. Hoy hay
237 `except Exception` (`ruff --select BLE001`) y ninguno explica por qué es seguro
capturar todo. Sin un ratchet, cada PR puede agregar otro.

## Estado actual

- `ruff check --select BLE001 --statistics news_collector scripts tools apps` → 237.
  Los archivos con más casos son `apps/refinery/admin_panel.py` (30), `ai_editor.py` (18),
  `publication_pipeline.py`, `rss_collector.py` y `base_collector.py` (13 cada uno).
- `pyproject.toml:87-95` selecciona `E,F,W,B,C4,SIM,S,C90`; `BLE` no está.
- `serving/api.py:2715,2838,2911,2923,2970` y `admin_images.py:154-230` devuelven `detail=str(exc)` en 500/422 (errores de git y rutas de archivo).
- Raíz: 45 archivos `spec-*.md`/`todo-*.md` (22 y 23) + `spec.md`/`todo.md`; varios cerrados
  (`spec-oci-hosting-migration.md`, `todo-llm-routing-benchmark.md`), contra
  `docs/AGENTS.md:20`. Archivos rastreados que son artefactos: `openai_debug.html`,
  `latest-log.txt`, `security_status.txt`, `output/` (8 archivos, incluidos reportes de
  gitleaks con secretos redactados), `logs/archive/debug_headless.html`,
  `scratch/verify_noise_filtering.py`. `temp/` aparece dos veces en `.gitignore` (`:141`, `:180`).

## Decisiones

### Fase A — ratchet (sin cambiar comportamiento)

- **1.** Activar `BLE001` en `pyproject.toml` y fijar los casos actuales con
   `# noqa: BLE001  # TODO(plan-251): clasificar`, generado por script. A partir de ahí,
   un `except Exception` nuevo necesita una razón escrita en el `noqa`.

### Fase B — clasificación por lotes (un PR por paquete: collectors, editorial, workflows, serving, scripts)

- **2.** Cada caso queda como uno de dos: (a) justificado, con `# noqa: BLE001  # <razón concreta>`
   y log `warning`/`error` con `exc_info`; o (b) corregido para capturar excepciones
   concretas o relanzar. El TODO de la fase A desaparece.
- **3.** `apps/refinery/admin_panel.py` (legacy, protegido) solo recibe la fase A.

### Fase C — errores de admin e higiene

- **4.** Los 500 del admin devuelven un mensaje genérico con un `error_id`; el detalle va al log
   con el mismo `error_id`. Los 422 conservan un mensaje de validación sin rutas ni salida de git.
- **5.** Los pares `spec-*/todo-*` cerrados pasan a `plans/archive/` (con `git mv`); los abiertos
   pasan a una carpeta `plans/<NNN>/` si tienen plan, o se listan en `plans/README.md`.
   El par raíz `spec.md`/`todo.md` queda solo si describe una tarea en curso.
- **6.** Los artefactos rastreados se eliminan con `git rm` y se agregan a `.gitignore`; se
   borra la línea duplicada de `temp/`.

## Comandos

| Propósito | Comando | Esperado |
| --- | --- | --- |
| Conteo | `.venv/bin/ruff check --select BLE001 --statistics news_collector scripts tools apps` | 0 violaciones sin `noqa` |
| Pendientes de clasificar | `git grep -c "TODO(plan-251)"` | baja en cada lote de la fase B y llega a 0 (salvo `admin_panel.py`) |
| Lint, tipos, pruebas | `make lint && make type && make test` | exit 0 |
| Ledger e inventario | `make plans-ledger-check && make inventory-check` | exit 0 |

## Condiciones STOP

- Algún spec o todo de la raíz es referenciado por scripts (`check-doc-drift`, `validate_plans_ledger.py`) con ruta fija.
- Algún cliente del panel depende del texto de `detail` en los 500 (buscar en `apps/admin/src`).

## Criterios de cierre

- [ ] `BLE` activo en ruff; `TODO(plan-251)` solo en `apps/refinery/admin_panel.py`.
- [ ] 500 de admin sin texto de excepción; prueba que lo verifica.
- [ ] Raíz sin `spec-*`/`todo-*` cerrados ni artefactos rastreados.
- [ ] Fila del plan actualizada.
