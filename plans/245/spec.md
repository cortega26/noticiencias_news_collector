# Plan 245: El pipeline de publicación falla en voz alta

> **Instrucciones para el ejecutor**: sigue el plan paso a paso y ejecuta cada
> verificación antes de avanzar. Si ocurre una condición STOP, detente e informa.
> Al terminar, actualiza la fila del plan en `plans/README.md`.
>
> **Drift check (ejecútalo primero)**:
> `git diff --stat 018c230a..HEAD -- news_collector/logic/workflows/publication_pipeline.py news_collector/system/reporting.py news_collector/logic/workflows/target_repo_writer.py news_collector/logic/workflows/published_content.py news_collector/storage/article_repository.py`
> Si algún archivo cambió, compara los extractos de "Estado actual" con el código
> vivo; si no coinciden, trátalo como STOP.

## Estado

- **Prioridad**: P1 · **Esfuerzo**: M · **Riesgo**: MEDIO (toca el camino de publicación diaria)
- **Depende de**: ninguno · **Categoría**: sad paths / integridad de datos
- **Planificado en**: `018c230a`, 2026-12-07 · [Informe](../audit-2026-12-07.md), hallazgos 1–5

## Por qué importa

Cinco caminos de error del pipeline diario terminan en éxito aparente. El más grave:
si el colector falla, la corrida sigue y elige candidatos de un export anterior. La
regla del dueño es que todo fallo suene, salvo justificación escrita.

## Estado actual

- `publication_pipeline.py:584-588` (dentro de `run_collector_script`, llamado en `:824`):

  ```python
      except Exception as e:
          logger.error(f"Error running collector: {e}")
          import traceback

          traceback.print_exc()
  ```

  Después, `run_publication_pipeline` lee `data/exports/latest_articles.json` (`:850-870`).
- `system/reporting.py:138`: `with open(path_obj, "w") as f: json.dump(export_payload, f, ...)`, sin archivo temporal.
- `publication_pipeline.py:301-306`: cualquier error al leer el export → `return []`;
  la corrida termina en `{"status": "noop"}` (`:959`).
- `target_repo_writer.py:178-180`: si el manifiesto no parsea, `self._manifest_cache = {}`;
  `update_manifest` (`:185-207`) persiste esa caché casi vacía encima del archivo real y,
  si la escritura falla, solo registra el error.
- `published_content.py:197`: `_write_refinery_manifest` escribe el mismo manifiesto con `write_text`, sin atomicidad.
- `published_content.py:698-706`: se ignora el retorno de `db_manager.delete_article(...)`;
  `delete_article` devuelve `False` ante la `IntegrityError` de la FK de lifecycle
  (`article_repository.py:1652-1690`). La segunda llamada con `f"{refinery_id}.md"`
  siempre devuelve `False`.
- `publication_pipeline.py:450-452`: `except ValueError: pass` agrega el candidato sin los gates.

## Decisiones

1. Un colector que falla **aborta** la corrida con estado `error` y un mensaje que nombra
   la causa. Los modos con `process_id` o `replay`, que hoy ya omiten el colector, no cambian.
2. El export se escribe con archivo temporal + `os.replace`. `_select_export_articles`
   prueba hoy, en orden, el export preferido, el clonado y el local (`:470-510`), y un `[]`
   es lo que hace pasar al siguiente. Regla nueva: `_load_export_articles` distingue
   "ilegible" de "sin candidatos". Cada export ilegible se registra en `error` con su
   ruta. La corrida es `error` si el export **preferido explícito** es ilegible o si
   **ninguno** de los exports existentes es legible; si un export legible tiene
   candidatos, la corrida sigue. `noop` queda para exports legibles sin candidatos.
3. Un manifiesto ilegible es un error que detiene la escritura: no se sobrescribe. El
   segundo escritor usa el mismo mecanismo atómico.
4. En el reset, un `delete_article` que devuelve `False` se informa como fallo
   explícito de la limpieza (resultado del reset y log `error`) y se borra la llamada `.md`.
5. Un id no numérico se descarta con un warning que lo nombra; no entra como candidato.
6. **Fuera de alcance**: los gates que fallan abiertos (`:239-262`, `:457-467`) quedan
   como están hasta que el dueño decida (informe, "Decisiones del dueño" 1).

## Pruebas (primero en rojo)

- El colector lanza → la corrida devuelve `error` y no lee el export.
- Único export truncado → `error` con la ruta en el mensaje.
- Export clonado corrupto y local válido → la corrida usa el local y registra el corrupto en `error`.
- `os.replace` interrumpido → el export anterior queda intacto.
- Manifiesto corrupto + `update_manifest` → excepción; el archivo no cambia.
- Reset con un artículo que tiene `publication_attempts` → el resultado informa que la limpieza falló.
- Export con `id: "abc"` → no es candidato.

## Comandos

| Propósito | Comando | Esperado |
| --- | --- | --- |
| Pruebas focalizadas | `.venv/bin/pytest tests -k "publication_pipeline or target_repo_writer or published_content or reset" -q` | verde |
| Lint e imports | `make lint && make lint-imports` | exit 0 |
| Tipos y suite | `make type` | exit 0 (o solo la falla conocida de `test_enrich_flow`) |

## Condiciones STOP

- Algún workflow o unidad systemd depende de que una corrida con colector fallido devuelva `success`/`noop`.
- El daily publisher interpreta `error` de forma distinta a `noop` y reintentaría en bucle.
- El cambio del manifiesto obliga a tocar el contrato sellado del frontend.

## Criterios de cierre

- [ ] Las 7 pruebas nuevas pasan y fallaban antes del cambio.
- [ ] `grep -n "traceback.print_exc" news_collector/logic/workflows/publication_pipeline.py` → 0.
- [ ] `make lint && make type` en verde.
- [ ] Fila del plan actualizada en `plans/README.md`.
