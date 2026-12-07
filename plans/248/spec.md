# Plan 248: Escritura atómica única y configuración que no se degrada en silencio

> **Instrucciones para el ejecutor**: sigue el plan paso a paso. Si ocurre una
> condición STOP, detente e informa. Al terminar, actualiza la fila del plan en
> `plans/README.md`.
>
> **Drift check**: `git diff --stat 018c230a..HEAD -- news_collector/config/sources.py news_collector/enrichment/strategy_lock_manager.py news_collector/components/editorial/ai_editor.py news_collector/logic/workflows/source_catalog_workflow.py`

## Estado

- **Prioridad**: P2 · **Esfuerzo**: M · **Riesgo**: MEDIO (toca la carga de fuentes y prompts)
- **Depende de**: 245 (usa el mismo helper de escritura atómica; si 245 se fusiona antes, reutiliza el suyo)
- **Categoría**: sad paths / duplicación · **Planificado en**: `018c230a`, 2026-12-07
- [Informe](../audit-2026-12-07.md), hallazgos 8 y 9

## Por qué importa

Cuando falta un archivo de configuración o no se puede parsear, el sistema sigue con
valores vacíos o de reserva y lo informa con `print` o con un warning. El resultado
(redactar con un prompt de una línea, recolectar con cero fuentes) es peor que un error.
Además, hay seis implementaciones caseras de escritura atómica y cuatro escritores que
no usan ninguna.

## Estado actual

- `config/sources.py:113-117`: `except Exception as e: print(f"Error loading sources.yaml: {e}")`, ejecutado al importar el módulo; los diccionarios de fuentes quedan vacíos.
- `config/sources.py:122-124`: `save_sources` escribe con `open("w")`, sin lock ni atomicidad. Lo usan `manual_ingest.py:516` y `scripts/audit_sources.py:144,178`. El escritor correcto es `SourceCatalogWorkflow` (`source_catalog_workflow.py:277-296`, con lock y `os.replace`).
- `enrichment/strategy_lock_manager.py:186-193`: el docstring dice "atomically" y escribe directo en `config_path`.
- `components/editorial/ai_editor.py:1037-1053`: si `config/prompts.yaml` falta o no parsea, se usan tres prompts de reserva de una línea; el glosario (`:1270`) y las entidades (`:1325`) caen a vacío.
- Implementaciones de escritura atómica: `image_briefs.py:95`, `source_health_snapshot.py:29`, `target_repo_writer.py:98/206`, `source_catalog_workflow.py:281`, `auditor.py:468/495/540`, `serving/api.py:2797`.

## Decisiones

1. Un único `atomic_write_text(path, text)` / `atomic_write_json(path, obj)` en
   `news_collector/utils/` (archivo temporal en el mismo directorio + `fsync` + `os.replace`).
   Con seis copias, la regla de no crear abstracciones prematuras ya no aplica.
   Se migran las seis copias y los escritores no atómicos.
2. `sources.yaml` ilegible lanza una excepción con la ruta; no se usa `print`.
   `save_sources` delega en `SourceCatalogWorkflow` o se elimina si sus tres llamadas
   pueden usar el workflow directamente.
3. Un `prompts.yaml` ausente o inválido es un error de arranque del editor. Los prompts de
   reserva se eliminan. El glosario y las entidades vacíos siguen permitidos, pero con
   log `error` y una marca en el reporte de corrida (`llm-report`).
4. `strategy_lock_manager` usa el helper.

## Pruebas

- `sources.yaml` corrupto → excepción con la ruta (no `print`).
- `prompts.yaml` ausente → el editor no arranca y el mensaje nombra el archivo.
- El helper deja intacto el archivo original si la escritura falla a mitad (simular con un `json.dumps` que lanza).
- Pruebas existentes de `SourceCatalogWorkflow`, `strategy_lock_manager`, `auditor` e `image_briefs` en verde.

## Comandos

| Propósito | Comando | Esperado |
| --- | --- | --- |
| Pruebas focalizadas | `.venv/bin/pytest tests -k "sources or prompts or strategy_lock or atomic or image_briefs or auditor" -q` | verde |
| Duplicación | `dryer news_collector` (si está instalado) | sin bloques de escritura atómica duplicados |
| Lint, imports, tipos | `make lint && make lint-imports && make type` | exit 0 |
| Config (si cambia el esquema) | `make config-docs-check` | exit 0 |

## Condiciones STOP

- Algún entorno de producción arranca sin `config/prompts.yaml` (revisar `_deploy` y el Dockerfile antes de convertirlo en error).
- `import-linter` impide que alguna capa importe `news_collector/utils/` (elegir la capa permitida y documentarlo).

## Criterios de cierre

- [ ] `grep -rn "os.replace" news_collector | grep -v utils/` → 0 fuera del helper.
- [ ] `grep -n "print(" news_collector/config/sources.py` → 0.
- [ ] Prompts de reserva eliminados.
- [ ] Fila del plan actualizada.
