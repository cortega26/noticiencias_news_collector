# Plan 229: elegir el artículo del día por interés del público

## Contexto (2026-12-03)

- `final_score` mide la fuente y el texto (credibilidad, actualidad, calidad,
  interacción en abstracto). No mide si un lector de Latinoamérica o España
  lo buscaría, lo entendería o lo compartiría.
- El candidato del 4-dic con la lógica anterior era un preprint de bioRxiv
  sobre zotatifin contra el virus Bundibugyo.
- Search Console: 53 de 67 artículos indexados, unas 300 impresiones al mes
  y casi todo tráfico de marca.

## Cambios

1. `editorial/audience_fit.py` (política pura): rúbrica explícita con cuatro
   criterios de 0 a 10 (relevancia local, utilidad o curiosidad,
   comprensibilidad, potencial de búsqueda). No premia el sensacionalismo y
   pide prudencia en salud. También pide el tema principal en Wikipedia.
   Combinación final:
   - 0,35 `final_score`;
   - 0,40 audiencia;
   - 0,10 demanda en Wikipedia (escala logarítmica, satura en 50.000 visitas
     al mes);
   - 0,15 fuente primaria probable;
   - −0,08 si repite la categoría del último artículo publicado.
2. `enrichment/audience_ranker.py` (E/S):
   - una llamada LLM por día para el *shortlist* (15 candidatos), cadena
     `audience` (la misma que la de redacción);
   - visitas de 30 días en es.wikipedia, resolviendo antes el título con el
     buscador de Wikipedia;
   - bonificación si la fuente pertenece a un grupo propio o la URL es
     primaria.

   Si el LLM falla, vuelve al orden por `final_score` y lo registra como ERROR.
3. `daily_publish.py`: reordena los 15 primeros. La explicación (puntajes,
   tema, visitas y razón) queda en el marcador del día (`selection`).
   `[daily_publish]` suma dos campos: `audience_fit` (activo por defecto) y
   `audience_pool_size` (15).

## Prueba en vivo (pool real, 2026-12-03)

| Orden anterior (`final_score`) | Orden por audiencia |
|---|---|
| 1. Zotatifin contra el virus Bundibugyo (0,910) | 1. Hibridación de levaduras en fermentaciones de agave (México) |
| 2. Agujeros negros primordiales (0,910) | 2. ¿Los modelos multimodales «imaginan»? (Apple ML) |
| 3. Modelos multimodales (0,909) | 3. Envejecimiento y grasa visceral (obesidad) |

El zotatifin queda fuera de los 8 primeros.

## Medición

- 28 días después de cada publicación: impresiones y clics por artículo con
  `npm run analytics:dataset` del frontend, con la señal de audiencia
  registrada en el marcador para comparar.
- Los pesos son una hipótesis inicial. Se recalibran cuando haya datos.

## Fuera de alcance

- Ampliar los temas foco del plan 203 (decisión del dueño; configurable).
