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

## Causa raíz

El backend nunca registraba **qué estudio** había publicado. El DOI se resuelve
al publicar y queda solo en el markdown del frontend; la fila de `articles` no
lo guarda (11/48 publicados tienen DOI, 50 filas lo tenían mal formado) y su
estado no es fiable (9 posts en `main` con la fila sin `published_at`, uno en
`publishing`). Sin ese dato, ninguna lista de candidatos podía saber que un
estudio ya estaba cubierto.

## Decisiones

1. **Registro `published_posts` (migración `a252c0de0001`).** Una fila por post:
   slug, `refinery_id`, `article_id`, estado (`published` | `in_flight`), DOIs de
   las fuentes `role: primary` y textos de las fuentes (para similitud). Tabla
   propia, no una clave de `article_metadata` (el contrato es `extra="forbid"`
   y el guard S1 elimina claves de ciclo de vida, PR #481). La misma migración
   repara los DOIs con comilla o puntuación final del extractor RSS anterior.
2. **Quién lo escribe.**
   - `sync_published_posts`: el registro refleja `main`. Cada post en `main` es
     `published`; una fila `published` que ya no está en `main` se borra; una
     `in_flight` cuyo artículo ya no está vivo (PR cerrado o rechazado) también.
     Un checkout sin posts es una ruta equivocada: lanza error y deja el
     registro intacto. Corre en la refinería sobre el clon recién reseteado a
     `origin/main` (una vez por ejecución) y a mano con
     `make published-registry-sync` (backfill en el despliegue; rechaza un
     checkout cuyo HEAD no es `origin/main`).
   - `register_in_flight`: al abrir el PR, el post propuesto entra como
     `in_flight`. Nunca baja una fila `published`.
3. **Quién lo lee.** `load_registry` devuelve los `published` más los
   `in_flight` cuyo artículo está vivo (`publishing` o con `published_at`).
   Lo leen:
   - el export (`latest_articles.json`): un candidato cubierto no entra; si el
     registro no se puede leer, el export sigue y lo registra como error (el
     gate igual bloquea);
   - la API de triage: en «Listos» un candidato cubierto no aparece (filtro
     SQL, paginación correcta) y `meta.hidden_already_covered` lo cuenta; en
     «Completados» y en el detalle se ve con `covered_by`/`covered_doi`;
   - `daily_publish`: salta los `possible_duplicate_of`;
   - el gate de la refinería.
4. **Cobertura por DOI = bloqueo duro; solo DOIs `primary`.** Una nota que
   enlaza un paper de contexto no debe bloquear un estudio nuevo.
5. **Similitud = retención para una persona.** Un título parecido (≥ 0,45,
   máximo entre los textos del post) marca `possible_duplicate_of`; triage lo
   muestra y `daily_publish` lo salta. No se rechaza automáticamente.
6. **Los DOIs del candidato son propiedad de su página** y se guardan en el
   cribado (`primary_source_screen.dois`); un cribado `resolved` sin `dois` se
   repite una vez. La cobertura no se cachea en el artículo: se calcula contra
   el registro al leer.
7. **El gate de la refinería es la autoridad.** Tras resolver fuentes
   primarias y antes de cualquier llamada LLM, une los DOIs del payload con los
   de la fila (el guard de contrato elimina el cribado del payload) y los
   compara con el registro, excluyendo el propio post del candidato. Si
   coincide: rechazo editorial `already_covered` con el slug que lo cubre, para
   que no vuelva. Cubre triage, `daily_publish`, publicar por id y «Publicar
   desde URL».

## Límites conocidos

- Historias sin DOI solo las detecta la similitud (retención, no bloqueo).
- Preprint y versión publicada tienen DOIs distintos: no se emparejan.
- No hay anulación manual para un seguimiento legítimo del mismo DOI; se agrega
  si aparece el caso.
- La ruta de recuperación de un PR existente no registra `in_flight`; el post
  entra al registro en la siguiente sincronización desde `main`.
- Entre una ejecución de publicación y la siguiente, el registro de `main`
  queda al estado de la última sincronización; los PR abiertos en ese lapso
  sí están cubiertos por su fila `in_flight`.

## Pruebas

- `published_coverage`: DOIs primarios de un post (campo `doi` y URL doi.org),
  roles secundarios ignorados, normalización (`adz5646"`), exclusión del propio
  post, similitud por encima y por debajo del umbral, archivo ilegible omitido.
- Registro: sincronización (incluye `refinery_id` heredados), el registro
  refleja `main` y rechaza un checkout vacío, ciclo `in_flight` (cuenta
  mientras el artículo vive; se borra al cerrarse el PR; uno desplegado cuenta
  hasta la siguiente sincronización), `register_in_flight` no degrada.
- Migración: historia lineal, upgrade/downgrade; sobre copia de producción
  repara los DOIs (0 restantes; 8534 queda `10.1126/science.adz5646`).
- Export: el candidato cubierto queda fuera; registro ilegible → error en el
  log y export sin filtro.
- API, cribado, `daily_publish`, refinería (post en `main`, PR abierto vía
  `in_flight`, DOI conocido solo por el cribado guardado, propio post) y
  comando de backfill.
- Reproducción (copia de `news_v3.db` + 76 posts reales): 42 con DOI primario;
  de 6590 candidatos solo 8534 queda cubierto, por el post del 2026-10-29
  (similitud 0,486).
