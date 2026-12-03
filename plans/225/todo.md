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
- [ ] PR, CI verde, merge y despliegue en el checkout canónico (servicio admin
      + unidad de systemd actualizada).
