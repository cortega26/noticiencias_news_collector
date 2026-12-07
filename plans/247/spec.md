# Plan 247: Las pruebas no escriben fuera de `tmp_path`

> **Instrucciones para el ejecutor**: sigue el plan paso a paso. Si ocurre una
> condición STOP, detente e informa. Al terminar, actualiza la fila del plan en
> `plans/README.md`.
>
> **Drift check**: `git diff --stat 018c230a..HEAD -- news_collector/logic/workflows/refinery_engine.py news_collector/logic/workflows/publication_pipeline.py news_collector/collectors/headless_collector.py tests/conftest.py tests/unit/logic/workflows/test_refinery_engine.py`

## Estado

- **Prioridad**: P1 · **Esfuerzo**: S–M · **Riesgo**: BAJO
- **Depende de**: ninguno · **Categoría**: pruebas / higiene
- **Planificado en**: `018c230a`, 2026-12-07 · [Informe](../audit-2026-12-07.md), hallazgo 7

## Por qué importa

Cada corrida de la suite agrega directorios bajo `MagicMock/mock.paths.data_dir/<id>/`
en la raíz del repo (333 MB, unos 14 800 directorios, el más reciente del 2026-12-06).
`.gitignore:142` lo oculta, así que nadie lo nota. Además, el estado escrito allí
puede filtrarse entre pruebas y el código de producción acepta una ruta que no es ruta.

## Estado actual

- `refinery_engine.py:335-341`:

  ```python
        if not isinstance(data_dir, (str, os.PathLike)):
            data_dir = "./data"
        self.data_dir = Path(data_dir)
        runtime_dir = self.data_dir / "runtime"
        runtime_dir.mkdir(parents=True, exist_ok=True)
  ```

  `MagicMock` implementa `__fspath__`, así que pasa el guard y `Path()` produce
  `MagicMock/mock.paths.data_dir/<id>`.
- Pruebas que construyen el motor con `MagicMock()` sin `paths`:
  `tests/unit/logic/workflows/test_refinery_engine.py:24` (la principal),
  `tests/test_editorial_policy_enforcement.py:21`,
  `tests/integration/test_refinery_canonical.py:21`, `tests/test_refinery_slug_security.py:15`,
  `tests/integration/test_pipeline_flow.py:77`,
  `tests/integration/test_publishing_state_recovery.py:30`,
  `tests/decompose_refinery/test_publication_identity.py:528`,
  `tests/unit/logic/workflows/test_refinery_publication_identity.py:19`.
- `publication_pipeline.py:79`: `TEMP_DIR = Path("temp")`, relativo al directorio de trabajo.
- `headless_collector.py:131-132`: `open("debug_headless.html", "w")` en el directorio de trabajo.

## Decisiones

1. `RefineryEngine` exige que `data_dir` sea `str` o `Path` reales
   (`isinstance(x, (str, Path))`); cualquier otro tipo es `TypeError`. Así, un mock sin
   configurar falla. El valor por defecto `"./data"` (relativo al CWD) se reemplaza por la
   ruta de datos de la configuración de runtime, para que una prueba con `paths={}` no
   escriba en el `data/runtime/` real.
2. Las 8 pruebas configuran `config.paths.data_dir = tmp_path` (o un fixture compartido
   en `tests/conftest.py`, que ya existe; no se crea uno nuevo por archivo).
3. `tests/conftest.py` agrega un fixture `autouse` de sesión que crea un archivo marcador
   al inicio y, al final, falla si `find <repo> -newer <marcador>` encuentra archivos
   fuera de `.venv`, `node_modules`, `.pytest_cache`, `.mypy_cache`, `.hypothesis`,
   `.coverage*` y `__pycache__`. Así también detecta escrituras en directorios que ya
   existen (`data/`, `logs/`, `temp/`).
4. `TEMP_DIR` sale de la configuración (ruta de trabajo del pipeline), con valor por
   defecto `project_root / "temp"`; las pruebas lo apuntan a `tmp_path`. En producción no
   cambia nada, porque las unidades ya corren desde la raíz de `_deploy`.
5. El HTML de depuración del colector headless se escribe en el directorio de logs
   configurado, con el `source_id` en el nombre; no en el CWD.
6. **Fuera de alcance**: borrar `MagicMock/` y `temp/` existentes. Es una acción de
   operador que requiere confirmación explícita (informe, "Decisiones del dueño" 3).

## Pruebas

- `RefineryEngine(config=MagicMock())` → `TypeError`.
- El fixture de sesión falla si una prueba escribe en `data/` o crea `./algo` en la raíz (prueba con `pytester` o de humo manual).
- Correr la suite completa en un checkout limpio no crea entradas nuevas en la raíz.

## Comandos

| Propósito | Comando | Esperado |
| --- | --- | --- |
| Suite | `make test` | verde |
| Raíz limpia | `touch /tmp/marcador && make test && find . -newer /tmp/marcador -type f -not -path './.venv/*' -not -path '*/__pycache__/*' -not -path './.pytest_cache/*'` | sin archivos nuevos fuera de las cachés |
| Lint | `make lint` | exit 0 |
| Config | `make config-docs-check` (si se agrega la clave de `TEMP_DIR`: `make config-docs`) | exit 0 |

## Condiciones STOP

- Código de producción (no pruebas) construye `RefineryEngine` con un objeto de configuración cuyo `data_dir` no es `str`/`Path`.
- Algún flujo operativo depende de `debug_headless.html` en el CWD (buscar en `docs/` y runbooks).

## Criterios de cierre

- [ ] `make test` en un worktree limpio no crea `MagicMock/`, `temp/` ni `debug_headless.html`.
- [ ] Las 8 pruebas usan `tmp_path`.
- [ ] Fixture de guardia de la raíz activo.
- [ ] Fila del plan actualizada.
