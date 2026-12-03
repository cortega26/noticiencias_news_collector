# Plan 225 TODO

- [x] Diagnosticar en la base y el journal por qué no hubo PR desde el 21-nov.
- [x] Reparar `~/.codex/rules/default.rules` (fuera del repo; respaldo
      `default.rules.bak-20261203`) y reiniciar los ledgers de 8527/8530.
- [x] Confirmar en producción que ambas portadas se generan y 8527 reanuda.
- [x] Registro de intentos, reintento con el siguiente candidato y espera del
      resultado en `daily_publish.py`.
- [x] Alerta ruidosa y código 3 cuando un día termina sin PR.
- [x] Fallos de entorno del generador sin gastar intentos, con pausa y estado.
- [x] Tests de regresión.
- [x] Lint, typecheck y suite unitaria (4658 passed, 41 skipped).
- [x] PR #452, CI verde (Codacy menor no bloqueante), merge y despliegue en el
      checkout canónico (db0e62a6) con la unidad de systemd actualizada. Gotcha:
      el admin no arrancó hasta `make admin-install` (lockfile npm nuevo), ~2 min
      caído. Antes de reiniciar, comparar `apps/admin/package-lock.json`.
- [x] Seguimiento: el canal de alerta era solo archivos y journal, que nadie
      lee. Ahora un único issue de GitHub (`gh`) se abre, se comenta en cada
      repetición y se cierra al recuperar. También alerta si la herramienta de
      imágenes está rota (`_environment.json`), aunque el día tenga PR.
- [x] Seguimiento: una publicación activa a las 07:30 terminaba el día con
      exit 0 y sin alerta. Ahora se espera hasta el plazo y, si sigue activa,
      se alerta.
