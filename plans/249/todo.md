# Plan 249 — todo

- [x] Confirmar el estado de fusión de 232/233; rebasar si hace falta. (Ambos en `main`, 14d831eb; rama creada desde `origin/main`.)
- [x] Jerarquía única de `RateLimitError` + `classify_exception`. (Desviación: la clase vive en `infrastructure/llm/errors.py` y `provider.py` la reexporta; así NIM y Gemini no dependen del módulo de Ollama.)
- [x] Comparar backoff/circuit breaker de los tres proveedores; unificar solo si son idénticos. (El backoff exponencial era idéntico salvo `cap`/`jitter`: ahora es `rate_limiter.exponential_backoff`. El circuit breaker ya era compartido (`rate_limiter.breaker_for`); los bucles de reintento difieren —Gemini propaga `retry_after` y corta con `<` en vez de `<=`—, así que no se fusionan.)
- [x] `validate_url_safety` en `image_extractor` (también en redirecciones). (Redirecciones manuales, máximo `MAX_IMAGE_REDIRECTS`; `Content-Length` ilegible falla cerrado.)
- [x] Un solo extractor de DOI; borrar `source_integrity._doi_of`. (`primary_sources.DOI_RE`/`doi_of`/`normalize_doi` en `source_integrity`, `evidence_gate`, `scholarly` y `rss_parser`. El patrón de `frontend_schema` es de validación del contrato sellado y se mantiene.)
- [x] Pruebas, `make lint && make lint-imports && make type`; actualizar `plans/README.md`.
