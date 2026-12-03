# Plan 230: artículos con profundidad, desde la fuente primaria

## Contexto (2026-12-03)

- El dueño: el último publicado (#464) «más parece una mini nota de prensa
  que un artículo científico interesante». Su cuerpo tenía 437 palabras;
  la mediana de oct-nov fue 587.
- Causa: el redactor solo recibía la nota secundaria (The Decoder, unas 400
  palabras), y los gates de evidencia le impiden, con razón, escribir más de
  lo que esa nota respalda. El comunicado del MIT (6.747 caracteres) y el
  resumen del paper estaban a un clic.
- Los prompts no fijaban ninguna extensión objetivo.

## Cambios

1. El resolvedor del plan 228 trae también el **texto** de las fuentes
   primarias: el cuerpo de la página institucional y el resumen de Crossref
   (JATS limpiado). El tope es de 8.000 caracteres por fuente y 14.000 en
   total. Queda en `article["primary_evidence"]` y se resuelve una vez por
   artículo.
2. `with_primary_evidence()` agrega esos textos, rotulados «Fuente primaria:
   título (URL)», a la evidencia. La misma composición alimenta al redactor
   (`prepare_article`) y a todos los controles (`build_source_text`: grounding
   y gate de evidencia), así que un dato tomado del comunicado está
   respaldado y es comprobable por su URL.
3. Prompt del editor, sección «Profundidad y extensión»:
   - 700–1.100 palabras cuando la evidencia lo permite; con evidencia escasa,
     menos, nunca relleno;
   - atribuir lo que se toma de las fuentes primarias;
   - las analogías son de la voz del artículo y nunca se atribuyen a nadie;
   - citas textuales solo si están en la evidencia;
   - no agregar comparaciones de tiempo, escala o costo que no estén en ella.
4. **Fidelidad de citas** (`editorial/quote_fidelity.py`, etapa 6c): el
   verificador independiente contrasta cada cita textual del cuerpo con la
   evidencia. Una cita no respaldada pasa por la reparación acotada del plan
   226 (se quita la cita y su atribución). Si persiste, el borrador queda
   retenido (`E_EDITORIAL_EVIDENCE`). Si el verificador falla, se retiene
   (`editorial_quotes_unverified`). La traza va a las notas de revisión del PR.

## Evidencia en vivo (artículo 8530, MIT, misma cadena LLM)

| Versión | Palabras | Resultado |
|---|---|---|
| Publicada (#464, solo la nota secundaria) | 437 | «mini nota de prensa» |
| Con el comunicado, primer prompt | 690 | Inventó una cita (analogía de «aprender a conducir» atribuida al autor), «de meses a semanas» y «complejidad intermedia» |
| Con el comunicado + reglas de citas + verificación | 723 | 3 citas verificadas en el comunicado; gate limpio; sin invenciones en la revisión manual |

Borrador final: `plans/230/tests/8530-deep-draft.md`.

## Pendiente

- La verificación afirmación por afirmación de todo el cuerpo (no solo citas,
  cifras y siglas) sigue siendo trabajo de los planes 209 y 212, fase 2.
