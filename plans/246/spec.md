# Plan 246: Timeouts acotados en subprocesos, git y fetch del panel

> **Instrucciones para el ejecutor**: sigue el plan paso a paso y ejecuta cada
> verificación. Si ocurre una condición STOP, detente e informa. Al terminar,
> actualiza la fila del plan en `plans/README.md`.
>
> **Drift check**: `git diff --stat 018c230a..HEAD -- news_collector/logic/workflows/frontend_publication_validation.py news_collector/components/publishing/github_publisher.py news_collector/logic/workflows/published_content.py scripts/run_collector_continuous.py apps/admin/src/lib/api.ts apps/admin/src/lib/openapiClient.ts`

## Estado

- **Prioridad**: P1 · **Esfuerzo**: S–M · **Riesgo**: BAJO–MEDIO
- **Depende de**: ninguno · **Categoría**: sad paths / disponibilidad
- **Planificado en**: `018c230a`, 2026-12-07 · [Informe](../audit-2026-12-07.md), hallazgo 6

## Por qué importa

La publicación corre dentro del servicio `noticiencias-admin` (proceso de larga vida,
sin `TimeoutStartSec` por trabajo). Un `npm ci` colgado o un `git push` estancado en la
red bloquean el worker sin límite y sin error. `noticiencias-daily-publish.service`
tiene `TimeoutStartSec=150min`, que solo acota al cliente del timer, no al trabajo.

## Estado actual

- `frontend_publication_validation.py:293`: `subprocess.run(list(command), cwd=..., text=True, capture_output=True, check=False)` sin `timeout`.
- `github_publisher.py:250,262,296,350,378`: `clone_from`, `fetch` y `push` con `env` que
  ya fija `GIT_TERMINAL_PROMPT=0` (`:118`), pero sin `GIT_HTTP_LOW_SPEED_LIMIT/TIME` ni `kill_after_timeout`.
- `published_content.py:373` (`repo.remotes.origin.pull()`) y `:693` (`repo.remotes.origin.push()`): sin entorno ni timeout.
- `scripts/run_collector_continuous.py:60`: `subprocess.run(_build_cycle_command(...), check=False)` sin `timeout`.
- `apps/admin/src/lib/api.ts:94` y `openapiClient.ts:46`: `fetch` sin `AbortSignal`.

## Decisiones

1. Cada comando npm tiene un timeout por paso (por defecto: 15 min para `npm ci`/build y
   5 min para lint), configurable en `config.toml`. Al vencer: `TimeoutExpired` →
   resultado de validación `failed` con la causa `timeout` y el comando en el mensaje.
2. Toda operación git remota pasa por un único `env` que agrega
   `GIT_HTTP_LOW_SPEED_LIMIT=1000` y `GIT_HTTP_LOW_SPEED_TIME=60`, y usa
   `kill_after_timeout` donde la API de GitPython lo admite (`repo.git.*`).
   `published_content.py` deja `repo.remotes.origin.*` y usa `repo.git.pull/push` con ese entorno.
3. El ciclo continuo usa un timeout de ciclo (por defecto 90 min) y registra el vencimiento como `error`.
4. El cliente del panel usa `AbortSignal.timeout` (30 s por defecto). Las rutas que
   lanzan trabajos largos ya responden enseguida con un id de corrida; si alguna no lo
   hace, es STOP.

## Pruebas

- Runner falso que lanza `TimeoutExpired` → validación `failed` con causa `timeout`.
- El `env` de git incluye las variables de baja velocidad (prueba unitaria del helper).
- `run_collector_continuous`: un ciclo que vence se registra y el bucle sigue.
- Vitest del panel: un `fetch` que no responde se aborta y se muestra como `NetworkError`.

## Comandos

| Propósito | Comando | Esperado |
| --- | --- | --- |
| Pruebas backend | `.venv/bin/pytest tests -k "frontend_publication_validation or github_publisher or published_content or continuous" -q` | verde |
| Pruebas del panel | `make admin-test && make admin-lint` | exit 0 |
| Lint y tipos | `make lint && make type` | exit 0 |
| Claves nuevas de `config.toml` | `make config-docs && make config-docs-check` | exit 0 |

## Condiciones STOP

- Un endpoint del panel tarda legítimamente más de 30 s en responder (subir el timeout de esa ruta, no el global, y documentarlo).
- Un build real del frontend tarda más que el timeout por defecto en la máquina de producción (medir primero con `time npm run build`).

## Criterios de cierre

- [ ] `grep -n "subprocess.run" news_collector/logic/workflows/frontend_publication_validation.py scripts/run_collector_continuous.py` → todas las llamadas con `timeout=`.
- [ ] `grep -n "remotes.origin.p" news_collector/logic/workflows/published_content.py` → 0.
- [ ] Pruebas nuevas en verde; `make lint && make type && make admin-test`.
- [ ] Fila del plan actualizada.
