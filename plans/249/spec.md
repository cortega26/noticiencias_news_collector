# Plan 249: Errores LLM tipados, SSRF de imágenes y un solo extractor de DOI

> **Instrucciones para el ejecutor**: sigue el plan paso a paso. Si ocurre una
> condición STOP, detente e informa. Al terminar, actualiza la fila del plan en
> `plans/README.md`.
>
> **Drift check**: `git diff --stat 018c230a..HEAD -- news_collector/infrastructure/llm/ news_collector/logic/parsers/image_extractor.py news_collector/logic/parsers/rss_parser.py news_collector/enrichment/scholarly.py news_collector/editorial/evidence_gate.py news_collector/editorial/source_integrity.py news_collector/editorial/primary_sources.py`

## Estado

- **Prioridad**: P2 · **Esfuerzo**: M · **Riesgo**: MEDIO
- **Depende de**: 232 y 233 (DONE local, sin fusionar). Fusiónalos primero o rebasa sobre ellos; ambos tocan `primary_sources`/`source_integrity` y la validación de URL.
- **Categoría**: seguridad / sad paths / duplicación · **Planificado en**: `018c230a`, 2026-12-07
- [Informe](../audit-2026-12-07.md), hallazgos 10–12

## Estado actual

- `failure_kinds.py:80`: `isinstance(exc, (_NimRateLimitError, _OllamaRateLimitError))` → `RATE_LIMITED`. `gemini_provider.py:20` define su propio `RateLimitError`, que cae en `UNKNOWN`. Gemini está cableado en la factory (`factory.py:697`) y configurado en `config.toml:516`.
- Backoff y circuit breaker copiados: `provider.py:40/189`, `nvidia_provider.py:67/284`, `gemini_provider.py:20/182`.
- `image_extractor.py:249-252`: `self.session.head(candidate.url, timeout=5, allow_redirects=True)` y luego `get(...)` a URLs que vienen del feed, sin `validate_url_safety` (`utils/security.py:6`). Los errores se registran en `debug`.
- Cinco regex de DOI: `evidence_gate.py:44`, `primary_sources.py:102`, `source_integrity.py:34`, `enrichment/scholarly.py:19` (`(10\.\d{4,9}/[-._;()/:a-zA-Z0-9]+)`), `rss_parser.py:252` (`10\.\d{4,}/[-._;()/:\w\[\]]+[^.\s]`). Las dos últimas no pasan por `normalize_doi` (plan 244), así que un DOI con versión o query string puede llegar a la metadata.

## Decisiones

1. Una sola `RateLimitError` base en `infrastructure/llm/provider.py`; las de NIM, Ollama y
   Gemini heredan de ella (o se eliminan) y `classify_exception` reconoce la base.
   El backoff y el circuit breaker se extraen solo si quedan tres copias idénticas tras
   ese cambio; si difieren en comportamiento, se documenta la diferencia y no se unifican.
2. `image_extractor` valida cada URL (y cada salto de redirección) con
   `validate_url_safety`, igual que el resolver del plan 232; reutiliza su helper de
   redirecciones si 232 ya está fusionado.
3. `primary_sources.doi_of` + `normalize_doi` son la única extracción de DOI. Los otros
   cuatro módulos la importan; `source_integrity._doi_of` se elimina.

## Pruebas

- `classify_exception(GeminiRateLimitError(...))` → `RATE_LIMITED`.
- Imagen con URL `http://169.254.169.254/...` o redirección a una IP privada → rechazada sin petición.
- RSS con `https://doi.org/10.1101/2026.01.01.123456v2?rss=1` → metadata `doi: 10.1101/2026.01.01.123456`.
- Las pruebas existentes de `primary_sources`, `source_integrity` y `evidence_gate` en verde.

## Comandos

| Propósito | Comando | Esperado |
| --- | --- | --- |
| Pruebas | `.venv/bin/pytest tests -k "failure_kind or provider_chain or gemini or image_extractor or doi or rss_parser or scholarly or evidence_gate" -q` | verde |
| Lint, imports, tipos | `make lint && make lint-imports && make type` | exit 0 |

## Condiciones STOP

- 232 o 233 no están fusionados y su rama diverge de este plan.
- `evidence_gate` necesita aceptar formas de DOI que `normalize_doi` rechaza (documentar el caso antes de unificar).

## Criterios de cierre

- [ ] `grep -rn "10\\\\.\\\\d{4" news_collector` → una sola definición.
- [ ] Gemini 429 clasificado como `RATE_LIMITED` en el reporte de corrida.
- [ ] Fila del plan actualizada.
