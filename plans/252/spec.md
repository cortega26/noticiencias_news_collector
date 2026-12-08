# Plan 252: Un estudio ya publicado no vuelve a la lista de candidatos

## Problema

El PR #497 del frontend (artículo 8534, nota de prensa de Caltech) contaba el
mismo estudio que un artículo ya publicado el 2026-10-29 (artículo 4773,
Scientific American): el meteorito Teghaza 001, Science `10.1126/science.adz5646`
y su artículo compañero. Nada lo impidió:

- La deduplicación de la recolección compara URL, hash de contenido y simhash de
  la misma nota. Dos medios distintos sobre el mismo estudio no coinciden.
- El DOI no ayudó: 4773 no tiene DOI en la base y el de 8534 venía mal formado
  (`adz5646"`; plan 249 ya normaliza la extracción).
- La lista publicable de triage y `daily_publish` solo excluyen el *mismo*
  artículo en curso o publicado.

## Medición (2026-12-08, 76 posts publicados, 50 candidatos en el export)

- DOI: 8534 coincide con el DOI primario del post del 2026-10-29. Ningún par de
  posts publicados comparte DOI (sin duplicados previos). De los candidatos
  actuales, solo 8534 queda bloqueado.
- Ceguera del DOI: 29/76 posts no citan DOI; 11/50 candidatos tienen DOI en la
  base antes del cribado.
- Similitud de títulos (coseno de `utils/similarity`, título del candidato frente
  al máximo entre cada `sources[].title` y el slug de `source_url` del post): 8534 → 0,49 con el post
  del 2026-10-29; el siguiente candidato llega a 0,36 con un post de otra
  historia. Un solo positivo: el umbral (0,45) es provisional.

## Decisiones

1. **Cobertura por DOI = bloqueo duro.** Un candidato cuyo DOI (columna `doi`,
   `source_metadata.doi`, DOIs del cribado o de las fuentes primarias resueltas)
   coincide con el DOI de una fuente `role: primary` de un post publicado, o de
   un artículo con PR abierto, no se publica. Solo `primary`: una nota de prensa
   que enlaza un paper de contexto no debe bloquear un estudio nuevo.
2. **Similitud = retención para una persona.** Un título parecido (≥ 0,45) marca
   `possible_duplicate_of`; triage lo muestra y `daily_publish` lo salta. No se
   rechaza automáticamente.
3. **Dato estable vs. dato vivo.** Los DOIs del candidato son propiedad de su
   página: se guardan en el cribado (`primary_source_screen.dois`). La cobertura
   cambia con cada publicación: se calcula al leer (API) y en el gate, nunca se
   cachea en el cribado.
4. **El gate de la refinería es la autoridad.** Tras resolver fuentes primarias
   y antes de cualquier llamada LLM: DOIs del candidato contra los posts del
   clon objetivo (sincronizado con `main`) más los artículos `publishing`. Si
   coincide, rechazo editorial `already_covered` con el slug que lo cubre, para
   que no vuelva. Cubre triage, `daily_publish`, publicar por id (la API solo
   exige estar en el export) y «Publicar desde URL» (la ingesta manual también
   pasa por la refinería). El guard de contrato elimina `primary_source_screen`
   del payload (clave de ciclo de vida, PR #481), así que el gate lee además
   los DOIs de la fila en la base.
5. **Triage** usa el clon de publicación (`temp/target`), excluyendo el propio
   post del candidato (`refinery_id`; solo el post de bienvenida no lo tiene).
   En la vista «Listos» un candidato cubierto no aparece (filtro SQL, la
   paginación sigue correcta) y `meta.hidden_already_covered` lo cuenta; en
   «Completados» se ve con el motivo. Si no hay clon, no bloquea: el gate
   decide.

## Límites conocidos

- Historias sin DOI solo las detecta la similitud (retención, no bloqueo).
- Preprint y versión publicada tienen DOIs distintos: no se emparejan.
- No hay anulación manual para un seguimiento legítimo del mismo DOI; se agrega
  si aparece el caso.

## Pruebas

- `published_coverage`: DOIs primarios de un post (campo `doi` y URL doi.org),
  roles secundarios ignorados, normalización (`adz5646"`), exclusión del propio
  post, similitud por encima y por debajo del umbral.
- Cribado: guarda `dois` de los enlaces resueltos; un cribado `resolved` sin
  `dois` se repite.
- API: un candidato cubierto sale `publishable=false` con `covered_by`; uno
  parecido sale con `possible_duplicate_of` y sigue publicable.
- `daily_publish`: salta `possible_duplicate_of`.
- Refinería: un candidato cuyo DOI está en un post del clon se rechaza
  (`already_covered`) antes del editor; uno cuyo DOI está en un artículo
  `publishing` también; su propio post no lo bloquea.
- Reproducción con 8534 y el post del 2026-10-29.
