# Plan 225: un PR de artículo por día, sin días perdidos en silencio

## Contexto (evidencia del 2026-12-03)

- Entre el 21-nov y el 3-dic no se abrió ningún PR de artículo, aunque el
  temporizador diario (plan 203) corrió todos los días.
- `~/.codex/rules/default.rules` tenía una línea truncada (136). Desde el 26-nov
  cada llamada a `codex exec` fallaba con «Error loading rules». El generador
  de portadas (plan 202) contó esos fallos como intentos del artículo: dos
  fallos agotaron el cupo y los artículos 8527 y 8530 quedaron estacionados en
  `waiting_for_image` para siempre, sin ninguna alerta.
- `daily_publish.py` volvió a elegir el 8527 el 1 y el 2 de diciembre: seguía
  siendo el mejor puntaje «publicable». `POST /publish` devolvió la corrida
  estacionada 201 y el script escribió el marcador del día igual. Esos días se
  dieron por cumplidos sin artículo.
- Cuando una corrida falla (el gate de evidencia bloqueó 12 de 15 entre el 10 y
  el 25 de noviembre), el script no prueba otro candidato: el día se pierde.

## Cambios

1. `scripts/ops/daily_publish.py`
   - Lleva un registro `data/daily-publish/attempts.json` (incorpora los
     marcadores viejos). Nunca vuelve a elegir un artículo estacionado o
     terminado. Un fallo queda en enfriamiento `retry_cooldown_days` (14 por
     defecto).
   - Espera el resultado de cada corrida. Si falla, prueba el siguiente
     candidato, hasta `max_attempts` (3). Si queda esperando imagen, espera
     `image_wait_minutes` (30) a que el generador la dibuje y el reconciliador
     reanude.
   - Una respuesta «ya existe / esperando imagen» de `POST /publish` no gasta
     intento ni cuenta como el artículo del día.
   - El marcador del día se escribe solo cuando hay PR, o cuando el artículo
     queda esperando imagen tras la espera. Un día sin PR escribe
     `ALERT-<día>.json`, deja el error en el journal y sale con código 3 (la
     unidad de systemd queda en «failed»).
   - Presupuesto total `deadline_minutes` (120); la unidad pasa a
     `TimeoutStartSec=150min`.
2. `news_collector/logic/workflows/image_autogen.py`
   - `ImageEnvironmentError`: configuración de Codex rota, cuota agotada, CLI
     sin sesión o ausente. No gasta intentos del artículo, pausa la cola 30 min
     y deja `data/image-autogen/_environment.json` con el error, que se borra al
     primer éxito. Se registra como ERROR.
3. `[daily_publish]`: campos nuevos `max_attempts`, `image_wait_minutes`,
   `deadline_minutes` y `retry_cooldown_days`.

4. Canal de alerta (seguimiento): `GitHubIssueNotifier` mantiene un único
   issue abierto «Publicación diaria: día sin PR de artículo». Comenta cada
   día fallido o cada herramienta de imágenes rota, y se cierra solo con el
   siguiente PR. `[daily_publish].alert_github_issue` (activo por defecto).
5. Una publicación activa a la hora del temporizador se espera hasta
   `deadline_minutes`; si sigue activa, es una alerta, no un día «ok».

## Fuera de alcance

- Reparar el gate de evidencia (plan 226).
- Fusionar PRs de artículos: siguen siendo revisión del propietario.

## Verificación

- `tests/unit/scripts/test_daily_publish.py`: regresiones de los casos reales
  (8527 re-elegido, hold del gate, espera de imagen, tope de intentos, alerta).
- `tests/unit/logic/workflows/test_image_autogen.py`: fallos de entorno no
  gastan intentos, pausa y recuperación; un fallo propio del artículo sí cuenta.
- `make lint`, `make typecheck`, `make test`.
