# Plan 226 — resultados (2026-12-03)

## Corpus

Siete borradores bloqueados por `editorial_unsupported_specifics` entre el 10 y
el 25 de noviembre, reconstruidos desde `data/cache/editor` (cuerpo de la etapa
2 + enriquecimiento de la etapa 4) y la fuente de `articles`.

## Gate determinista (sin LLM)

| Árbol | Bloqueados |
|---|---|
| `origin/main` | 6/7 |
| Plan 226 (magnitudes, «miles de millones», EEUU) | 5/7 (7268 desbloqueado: «miles de usuarios» ↔ «200,000 people») |

## Reparación en vivo (proveedores reales, cadena gratuita actual)

Gate evaluado solo sobre el cuerpo reparado (en producción, titulares y
enriquecimiento se re-derivan y se vuelven a evaluar).

| Artículo | Datos antes → después | ¿Bloquea después? | Longitud | Segundos |
|---|---|---|---|---|
| 5689 | 1 → 1 | no | 1.00 | 127 |
| 6990 | 7 → 0 | no | 0.91 | 137 |
| 7088 | 3 → 2 | sí (introdujo «DNA»: el bucle lo descarta) | 1.00 | 173 |
| 7781 | 1 → 0 | no | 0.99 | 92 |
| 8351 | 3 → 0 | no | 0.72 | 55 |

4 de 5 desbloqueados. En 8351, la reparación eliminó una sección «Contexto del
editor» sin fuente: el apagón de CrowdStrike de 2024 y un párrafo sobre América
Latina. Es correcto según la regla, pero se pierde valor editorial. El
seguimiento es contexto con cita verificable propia (plan posterior).

## Suites

- `tests/unit/editorial/test_evidence_repair.py`: 9 pasan.
- `tests/unit/editorial`, `tests/decompose_refinery` y `tests/unit/logic`:
  1429 pasan, 1 omitido.
