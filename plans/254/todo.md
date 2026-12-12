# Plan 254 — todo

- [x] Añadir `meteorjson` y su extra de imports compatibles; excluir `orjson` de locks y de la instalación.
- [x] Añadir override seguro de `css-what` y actualizar los locks de admin y evaluador editorial para resolver los advisories.
- [x] Alinear Docker, CI y las instrucciones de instalación con los locks hash-pinned.
- [x] Añadir regresiones para el proveedor JSON seguro, la ausencia de `orjson` en locks y la reescritura estricta de metadata de Scrapling.
- [x] Configurar todos los `pip-audit` de locks con `--disable-pip --require-hashes` para auditar los pines completos sin reactivar la resolución vulnerable de `orjson`.
- [ ] Ejecutar auditorías, calidad, pruebas de enriquecimiento, build/test de admin y revisar los diffs.
