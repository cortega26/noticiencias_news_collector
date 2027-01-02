# 274 · Auditoría y corpus editorial

P0 · M · Dependencias — · [Contrato común y entrega](../274/programa.md)

## Resultado

Trabaja en lectura sobre los dos SHA fijados. Entrega aquí baseline.md, corpus.json y un informe de pérdidas por etapa. Distingue catálogo local, origin/main y despliegue. En src/utils/reading-stats.ts del sitio usa getReadingStats sobre el cuerpo sin YAML y orden estable por fecha y ruta. Compara todos y últimos 30, mediana, percentiles y distribución por origen. No infieras calidad del tiempo.

## Diseño

Traza una muestra desde entrada, extracción, traducción y primary_evidence hasta prompts, salida, crítica, reparación, auditoría y Markdown final. Usa artefactos existentes o copia aislada sin publicar. Registra por caso y etapa caracteres, tokens si constan, pasajes perdidos, modelo efectivo, límites, reintentos, latencia y coste. Separa ausente, truncado, desconocido y cero. Contrasta 230, 260, 261 y 265 con código vigente. Reproduce el corte documentado en programa.md y busca límites posteriores. Compara al menos seis pares externos por DOI o hallazgo y género en tres medios, con URL y fecha, sin copiar artículos. Documenta inaccesibles y sesgo.

## Cierre

Congela antes del ajuste 30 historias distintas, cinco por estrato del protocolo, con identificador, fecha, disciplina, procedencia, huella de insumos, preguntas y referencias esperadas. Usa [el ejemplo sintético](tests/corpus.example.json) como guía del manifiesto público. Conserva el detalle de reserva solo en el expediente privado del evaluador. Separa particiones por investigación, no por URL. Entrega matriz de riesgos y actualiza las specs afectadas antes de 278 y 275. Si faltan trazas, marca el alcance y diseña captura aislada sin inventar medidas.

## Verificación

Aplicar controles comunes según alcance y además repetir el cálculo del catálogo en el mismo SHA y contrastar manualmente tres filas con sus originales. Ejecutar [casos de aceptación](tests/aceptacion.md). Registrar resultados, comandos, SHA y límites en tests/results.md.
