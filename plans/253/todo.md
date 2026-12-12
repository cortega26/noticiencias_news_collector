# Plan 253 — todo

- [x] Añadir plan y pruebas de regresión para commits de publicación acotados.
- [x] Cambiar el publicador backend para stagear solo Markdown/imagen y restaurar sidecars generados.
- [x] Retirar el formateo de todo el clon frontend durante la validación de una publicación.
- [x] Regenerar sidecars localmente en Content Guard; hacer check-only el workflow sync-manifest.
- [x] Actualizar la documentación activa de ambos repositorios.
- [x] Abrir PRs dependientes en orden: frontend #508 primero; sus checks y despliegue de Pages pasaron.
- [ ] Ejecutar las validaciones del backend sobre el PR actualizado y revisar los diffs finales.
- [ ] Fusionar el collector #486 cuando todos sus gates requeridos pasen; verificar CI posterior y el smoke de publicación.
