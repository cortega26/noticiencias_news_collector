# Pérdidas y límites por etapa

Cuatro ejecuciones locales con runtime_commit 6cd04582, seleccionadas por coincidencia de historia, fecha, checkpoint y Markdown. workflow_runs.run_metadata, checkpoints por article_id y cachés data/cache/editor del mismo ID con una revisión de traducción por caso. Un checkpoint reutilizado en el resumen no prueba una nueva llamada. Longitudes Unicode, sin contenido fuente. Cachés compatibles por ID y etapa, sin prueba de que cada fichero sea la respuesta consumida.

| Etapa | 359 Roman | 360 SpudCell | 356 tuberculosis | 352 nova roja |
|---|---:|---:|---:|---:|
| ID |12463|12595|12443|8265|
| Resumen / contenido extraído en checkpoint |363 / 29864|82 / 6969|141 / 7709|2000 / 4294|
| primary_evidence por documento |9821 + 4513|6037 + 675|7188|4354|
| Fuente compuesta / verificación reconstruida |34541 / 34541|7782 / 7782|7709 / 7709|4294 / 4294|
| Traducción en caché |16825|4597|6264|4822|
| Adaptación en caché |6367|4210|6397|4804|
| Crítica técnica / editorial (registro) |86 / 858|ausente / 830|86 / 801|ausente / 893|
| Crítica de titular (registro) |289|289|289|289|
| Enriquecimiento (versiones en disco) |3901|3221 y 3648|3831|3380 y 3494|
| Cuerpo tras controles, checkpoint |6313|4300|6487|4880|
| Etiquetas comprobadas / total |6/6|4/4|5/5|4/4|
| Hallazgos de cuerpo registrados |0|0|0|0|
| Markdown sin YAML, con blancos exteriores |6315|4302|6489|4882|

Crítica aprobada y auditoría clean en los cuatro. La atestación identifica gemini / gemini-4-neon para verificación. No acredita el proveedor efectivo de cada llamada. Tras strip, las únicas diferencias con el sitio son sustituciones de asterisco por guion bajo. Los cuatro finales caben en el bloque auditado. No se demostró pérdida material publicada.

Intervalos en segundos entre primeras señales sucesivas de progress_events hasta editor_refinement completed. Incluyen esperas y procesamiento. El 0,00 es redondeo. No usar las señales repetidas como reintentos.

| Run | Trad. | Adapt. | Crítica técnica | Editorial | Titulares | Enriq. | Reparación 6b | Citas | Hechos | Auditoría |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
|359|14.43|19.38|3.06|12.77|26.80|9.13|0.08|5.04|18.27|20.10|
|360|9.30|12.02|2.15|45.75|26.71|8.74|43.12|0.00|1.26|17.48|
|356|16.07|11.96|2.91|14.62|12.52|8.53|0.04|1.12|14.97|22.13|
|352|13.61|11.84|2.82|12.21|11.82|8.15|29.89|0.65|1.43|15.75|

En todas las celdas se consideran desconocidos (null), salvo medida explícita, los bytes de entrada RSS/HTML, caracteres de prompts enviados y salidas intermedias de reparación, tokens, modelo efectivo, reintentos, latencia de proveedor, coste y pasajes semánticos perdidos. workflow_stage_attempts estaba vacía. Ausente indica falta de artefacto. La reducción de caracteres al traducir o editar no identifica un pasaje perdido.

## Contraste y matriz de riesgos en 6cd04582

| Prioridad | Contraste con la implementación | Consecuencia y control |
|---|---|---|
| Alta · 230 y 261 | editorial/primary_sources.py, page_text limita a 12000 y with_primary_evidence a 22000 adicionales. En los cuatro se omite el primer bloque hidratado por longitud relativa, sin demostrar igualdad. En 352 la hidratación es incluso 60 caracteres mayor. | Se puede perder información antes de traducir. Comparar pasajes y registrar descarte en 276. Una segunda URL puede repetir el linaje. |
| Media · 230 | components/editorial/ai_editor.py construye Title + Content para traducir, adapta la traducción con resumen auxiliar de hasta 400. En 352 el resumen original mide 2000. Críticas técnica y editorial toman 32000, titular 24000, enriquecimiento una muestra de 16000. | Conservar el inventario fuera de la traducción. Medir qué recibe cada etapa en 279. La muestra de enriquecimiento no certifica cobertura. |
| Alta · 260 | _repair_output ya no recorta a 1,8 veces la entrada. Rechaza sobre 20000 según markdown_validation.py. | Aceptar longitud compatible con reparación deja 2000 caracteres potencialmente fuera de verificación. Mantener rechazo del exceso. |
| Crítica · 265 | body_claim_audit.py recorta tras strip en 18000 y añade [...]. ai_editor.py líneas 2338, 2678 y 2776 reutilizan el bloque para auditoría, contradicciones residuales y presencia de etiquetas. | Primera pérdida de Ω en el constructor con 18001. Los metadatos se anteponen aparte. Exigir cobertura integral en 278. |
| Crítica · 265 | El parser deduplica por campo y primeros 300 caracteres de la afirmación y para al décimo hallazgo. Diez minor seguidos de un critical dejan cero bloqueantes en la respuesta analizada. | La respuesta puede perder gravedad incluso con un cuerpo corto. Retener desbordes y conflictos antes de aprobar. |
| Alta · 265 | quote_fidelity.py selecciona 12 citas distintas de 20–600 caracteres, mínimo cinco palabras, sin salto de línea. fact_check_policy.py presupuesta 40000 caracteres de fuente con selección por secciones o muestreo. | La cita 13 queda fuera en la prueba. Registrar omisiones y exigir soporte recuperable por cita y afirmación. |
| Alta · identidad | El refinery_id 250 del artículo Piezo1 apunta en la BD local a otra historia (CTE). | No asociar trazas por entero aislado. Verificar URL, versión y estudio. No se atribuye causa a la discrepancia. |

## Captura aislada propuesta

Sobre copia de solo lectura y caché vacía por variante, deshabilitar publicación y colas. En cada frontera registrar caso, SHA, revisión, intento, acierto de caché, modelo solicitado y efectivo, límites, inicio y fin monotónicos, longitudes y huellas antes/después, IDs y rangos de pasaje recibidos, descartados y motivo. Separar transformación de omisión y exigir revisión semántica para traducciones. Conservar por intento tokens reportados y tarifa versionada o null. Reconciliar unión de intervalos contra la revisión final y su Markdown normalizado. No guardar prompts, textos ni claves en trazas. Solo usar proveedores con autorización.
