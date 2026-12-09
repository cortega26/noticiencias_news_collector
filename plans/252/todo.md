# Plan 252 — todo

- [x] `published_coverage`: DOIs primarios de posts, DOIs del candidato, cobertura y similitud.
- [x] Registro `published_posts` + migración `a252c0de0001` (incluye reparación de DOIs RSS).
- [x] Sincronización desde `main` (refinería y `make published-registry-sync`); `in_flight` al abrir PR.
- [x] Cribado: guardar `dois`; repetir cribados `resolved` sin `dois`.
- [x] Gate en la refinería (`already_covered`) antes del editor, leyendo el registro.
- [x] Export sin estudios cubiertos.
- [x] API: `covered_by` / `possible_duplicate_of`; «Listos» los oculta y los cuenta.
- [x] Admin GUI: motivo «Ya cubierto», aviso de posible duplicado y de ocultos.
- [x] `daily_publish`: saltar `possible_duplicate_of`.
- [x] Reproducción con datos reales; `make lint`, suite completa, migración sobre copia de producción.
- [ ] Despliegue (en `_deploy`, sin ejecuciones activas): `make deploy-runtime ARGS=--apply` (el `create_all` del código nuevo crea la tabla) → `make migrate` (sella `a252c0de0001` y repara DOIs) → `git pull` del frontend → `make published-registry-sync ARGS="--posts-dir <frontend>/src/content/posts"` (rechaza un checkout que no esté en `origin/main`).
