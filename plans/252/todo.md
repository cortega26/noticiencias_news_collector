# Plan 252 — todo

- [x] `editorial/published_coverage.py`: DOIs primarios de posts, DOIs del candidato, cobertura y similitud.
- [x] Cribado: guardar `dois`; repetir cribados `resolved` sin `dois`.
- [x] Repositorio: DOIs de artículos `publishing`.
- [x] Gate en la refinería (`already_covered`) antes del editor.
- [x] API: `covered_by` / `possible_duplicate_of` en lista y detalle; `publishable=false` si está cubierto.
- [x] Admin GUI: motivo «Ya cubierto» y aviso de posible duplicado.
- [x] `daily_publish`: saltar `possible_duplicate_of`.
- [x] Reproducción con 8534; `make lint && make type && make test`; fila en `plans/README.md`.
