# 274 · Evidencia local · 31 de diciembre de 2026 (Santiago)

Auditoría documental, sin modificar comportamiento. Collector HEAD y origin/main locales 6cd04582dbb9169a95d27fac6560634349cc0cff. Sitio HEAD eddf9d1046f950ed754684697e6bd2d44148f0ca y origin/main local 3be09a33578e5e391240b9b86d61a2085975c117. Sin fetch, CI, integración, publicación ni comprobación del despliegue. Se leyó AGENTS.md de ambos y docs/AGENTS.md del backend. git status -sb y git rev-parse HEAD origin/main confirmaron las bases del programa. Trabajo aislado en audit/plan-274 con copia de planes no versionados, registro y backlog. Sin tocar triage, export, spec/todo raíz ni sitio.

- [Catálogo y seis comparaciones externas](../baseline.md)
- [Trazas, matriz de riesgos y diseño de captura](../perdidas.md)
- [Manifiesto público congelado](../corpus.json) · SHA-256 87770bfbf1caa2bec22df778b554ffd06b3a674b65423e2d1060269aa735d987

## Reproducción desde el collector con datos locales

Node 24.19.0 y Python 3.13.12. Los dos cortes comparten las utilidades de lectura. Usar el checkout del sitio fijado arriba con dependencias instaladas. Los scripts caracterizan la base histórica, incluidos sus defectos, y no son expectativas de comportamiento futuro.

```bash
P="$PWD/plans/274"
T=$(mktemp -d)
(
  cd ../noticiencias || exit 1
  node_modules/.bin/rolldown src/utils/reading-stats.ts --platform node -o "$T/stats.mjs"
  node "$P/tests/catalog.mjs" "$T/stats.mjs" > "$T/a"
  node "$P/tests/catalog.mjs" "$T/stats.mjs" > "$T/b"
  cmp "$T/a" "$T/b" && sha256sum "$T/a"
)
PYTHONPATH=. .venv/bin/python plans/274/tests/check.py
.venv/bin/ruff check plans/274/tests/check.py
.venv/bin/black --check plans/274/tests/check.py
make plans-ledger-check inventory-check
git diff --check
```

Comparación byte a byte idéntica, SHA-256 735896262df309e2f9084ba775c42d26a6464f60187a90e2ee73cae7db45dbef. Una línea JSON por corte, rows en orden. Para cada grupo de filas (todas y primeras 30) se aplicó statistics.quantiles(n=100, method="inclusive") por variable y statistics.median por host. Contraste manual de fecha, apertura, cierre y límites YAML con originales eddf9d10. La relación palabras / 200 redondeada hacia arriba coincide en los tres.

| Original en src/content/posts | Caracteres de cuerpo | Palabras | Minutos |
|---|---:|---:|---:|
| 2026-12-25-se-alimenta-y-divide-con-su-propio-adn-pero-aun-no-esta-viva.md |4302|654|4|
| 2026-12-21-energia-oscura-modelo-lambda-cdm-como-se-mide-expansion-universo.md |12147|1703|9|
| 2026-11-30-como-una-cantera-evito-la-inundacion-de-varias-ciudades-en-indiana.md |2979|434|3|

## Aceptación observada

1. Con 300 palabras de relleno en YAML y cuerpo HTML con enlace, se esperaban dos palabras y un minuto. getReadingStats devolvió 2 y 1.
2. Al simular el paso de SpudCell de noticia a DOI con la misma clave de investigación, se esperaba rechazo. La colección duplicada falló la condición de unicidad. Además el custodio cruzó las reservas con el catálogo por DOI, URL, identificadores y revisión temática. Sin coincidencias detectadas. La igualdad de claves por sí sola no descarta duplicados semánticos.
3. Coste ausente en las cuatro atestaciones, esperado y observado null. Marcador Ω al final, con y sin metadatos, presente a 18000 y ausente a 18001 y 20000 como preveía el programa. Primera pérdida reproducida en build_body_audit_draft_block. Confirmadas también la omisión de la cita 13 y del undécimo hallazgo crítico tras diez menores.

## Congelación previa a cualquier ajuste de política o prompts

24 casos de desarrollo, cuatro por estrato. Fecha y disciplina editoriales del sitio. Huella de entrada sobre JSON compacto UTF-8 sin escapes ASCII de [url,title,campo] de articles según field, contrastando URL e ID. No entregar preguntas o respuestas al generador. El estrato breve usa deliberadamente solo el resumen de origen (173–552 caracteres) más título y URL. En los demás se usa content. Preliminar prioriza trabajo sin revisión, complejo exige contexto histórico o mecanístico, linajes contrasta investigaciones o registros distintos, estudio dispone de texto primario al menos parcial en checkpoint y comunicado parte de una institución sin ese complemento acreditado en la muestra. Clasificación por la pregunta dominante, sin acreditar independencia por número de enlaces. Las referencias son objetivos de comprobación, no pasajes ya validados. Ocho casos con dos dimensiones extra, ocho con una y ocho con solo el núcleo tras revisión independiente. Muestra dirigida de supervivientes con sesgo hacia noticias recientes.

Seis reservas reales barajadas, una por estrato, seleccionadas por un evaluador separado antes de ampliar las preguntas públicas. Solo tres campos públicos por reserva. Expediente privado local fuera de Git con directorio 0700 y archivos 0600. El verificador privado verify.py recibe plans/274/corpus.json desde la raíz del collector. Resultado OK 17 para seis huellas con nonce privado y diecisiete rangos de respuesta comprobados sobre SQLite de solo lectura. Conservar la BD local y la custodia independiente. Si cambian las huellas o se expone la clave al diseñador, aislar y sustituir antes de evaluar. No se efectuó puntuación humana ni se autorizó piloto.

## Controles y continuación

Revisión independiente reprodujo las cuatro trazas y los recuentos. Se incorporó su observación sobre variedad de preguntas. Pruebas locales del plan, Ruff y Black correctos. El inventario inicial divergía únicamente en la descripción de deploy-runtime. Se regeneró con make inventory-refresh usando el entorno existente (-o bootstrap en el worktree después de fallar la instalación por red). Solo cambian fecha y descripción en audit/00_inventory.json. No se ejecutó ese objetivo de despliegue.

Sigue [278](../../278/spec.md) por seguridad. Ajustadas también las especificaciones de [275](../../275/spec.md), [276](../../276/spec.md), [279](../../279/spec.md) y [280](../../280/spec.md). El esquema de 277 ya exige respaldo por pasaje. Ninguno de esos planes fue implementado. La falta de telemetría por intento impide evaluar presupuesto o aprobar un piloto. No hubo llamadas de generación ni cambios de cadena que requirieran canary.

Registro de planes correcto con KEEP por dependencia activa. Inventario final sin deriva. Revisados diff, espacios de archivos sin seguimiento y 44 enlaces relativos del programa, especificaciones, pruebas y entradas de registro.

## Revalidación al reanudar · 1 de enero de 2027

Se mantienen los HEAD de ambos repositorios. La referencia local origin/main del sitio avanzó a dc2ff5ecd7e7c975ef2467002a298f8ca4efacda. Se conservaron los dos cortes fijados por la especificación. Dos ejecuciones idénticas reprodujeron la huella del catálogo indicada arriba, tras repetir fuera del sandbox por EPERM de Node al invocar Git. Coincide también la huella del corpus. Pasaron check.py con las cuatro trazas, Ruff, Black, plans-ledger-check, inventory-check (cero diferencias) y git diff --check. El trabajo experimental de 278 en /tmp/nc278 queda separado del checkout auditado.
