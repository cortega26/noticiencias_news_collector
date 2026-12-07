# Plan 245 — todo

- [ ] Drift check contra `018c230a`.
- [ ] Pruebas en rojo (7 casos de la spec).
- [ ] Colector fallido → `error` (decisión 1).
- [ ] Export atómico; distinguir ilegible de vacío y respetar el orden de fallback (decisión 2).
- [ ] Manifiesto: no sobrescribir si no parsea; segundo escritor atómico (decisión 3).
- [ ] Reset: retorno de `delete_article` verificado; borrar la llamada `.md` (decisión 4).
- [ ] Id no numérico descartado con warning (decisión 5).
- [ ] `make lint && make type`; actualizar `plans/README.md`.
