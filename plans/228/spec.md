# Plan 228: resolver la fuente primaria desde el origen

## Contexto (2026-12-03)

- 37 de las 58 fuentes del catálogo son medios (`SCIENCE_MEDIA`), y los
  borradores citaban solo ese medio. El 2-dic el dueño retiró cuatro posts por
  no tener una fuente primaria comprobable. Los dos primeros PR tras
  desbloquear el pipeline (#463 y #464) tenían el mismo defecto.
- En el #464, el comunicado del MIT y el paper de PNAS estaban a un clic,
  enlazados desde la página de The Decoder. Hubo que corregirlo a mano.
- 46 de las 186 fuentes de noviembre no tenían `role`.

## Cambios

1. `editorial/primary_sources.py` (política pura):
   - clasifica las URL en primarias (DOI, revista o preprint, institución:
     .gov/.edu/.int, `ac.uk`, `edu.mx`, `gob.mx`, `gov.ar`…, EurekAlert) y
     secundarias;
   - extrae los enlaces primarios del cuerpo de la página original, sin
     contar navegación, pie, redes, el propio sitio ni portadas;
   - asigna `role` a cada fuente y, si ninguna es primaria, agrega hasta 2
     fuentes primarias resueltas, con su DOI.
2. `enrichment/primary_source_resolver.py` (E/S):
   - un GET de la página original, con protección SSRF y acotado;
   - Crossref para los DOI: solo se cita un DOI si Crossref lo confirma;
   - el título real de las páginas institucionales enlazadas;
   - nunca lanza excepciones: el resultado queda en la etapa
     `primary_sources` de la corrida.
3. `RefineryEngine._attach_primary_sources`: corre una vez por artículo, antes
   del editor. Una instantánea reanudada conserva el resultado. Las fuentes
   de los grupos `INSTITUTIONAL_SOURCES`, `AI_LABS` y `PREPRINT_SOURCES`
   cuentan como primarias propias. El resolvedor solo se inyecta en
   `publication_pipeline`; los tests del motor no hacen red.
4. `editorial_publication_artifact._assign_source_roles`: aplica la política
   después del grounding del plan 211 y nunca toca fuentes manuales.

## Prueba en vivo (páginas reales)

| Fuente | Resultado |
|---|---|
| The Decoder, MIT (#464) | `news.mit.edu`: «New research could lead to faster, trustworthy AI models…» |
| Space.com, Gaia | `esa.int`: «Gaia unveils two-billion-star map of our galaxy and beyond» |
| The Decoder, DeepMind (#463) | `none_found` (correcto: no enlaza ninguna fuente primaria) |

## Fase 2: gate de fuente primaria (#447, rebasado sobre este plan)

- `primary_source_gate` usa la misma clasificación (`link_kind`) que el
  resolvedor: un solo criterio de «fuente primaria» en todo el backend.
- `RefineryEngine._enforce_primary_source` corre en los gates editoriales,
  antes del paso de imagen. Un borrador retenido no gasta una generación de
  portada. Sale del pool de candidatos (escritor de rechazo del plan 205) y
  `daily_publish` prueba el siguiente candidato el mismo día (plan 225). El
  chequeo de `target_repo_publication` queda como respaldo.
- Frontend #465: el link checker excluye los DOI, porque el backend solo cita
  los que Crossref confirma.
