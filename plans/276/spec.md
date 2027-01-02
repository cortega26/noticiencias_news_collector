# 276 · Inventario de evidencia e investigación acotada

P0 · L · Dependencias 275 · [Contrato común y entrega](../274/programa.md)

## Resultado

Extiende news_collector/enrichment/primary_source_resolver.py y editorial/primary_sources.py aprovechando hidratación y protecciones existentes. El flujo de logic/workflows coordina una única ampliación cuando la política lo pida. Mantén separado lo que se intentó obtener de lo realmente leído.

## Diseño

Prioriza DOI y texto primario accesible, luego contexto y contraste con vínculo verificable. Agrupa copias por linaje y conserva versiones discrepantes. No atribuyas revisión por pares por presencia de DOI. Trata texto remoto como datos no confiables. Conserva pasajes relevantes con ID, localizador y huella. Redactor y controles deben poder recuperar el mismo pasaje. Sin búsqueda web abierta, bypass de acceso ni nuevas credenciales en esta fase.

## Cierre

En piloto, máximo tres documentos adicionales por historia, un salto y un presupuesto total de 20 s incluyendo reintentos, siempre bajo topes existentes más estrictos. Reutiliza caché por identidad y versión. Ante fallo conserva estado y motivo, recalcula una vez con evidencia real y sin más investigación. Sin escritura de textos completos en logs.

## Verificación

Aplicar controles comunes según alcance y además make test-contracts test-boundaries. Ejecutar [casos de aceptación](tests/aceptacion.md). Registrar resultados, comandos, SHA y límites en tests/results.md.

## Regresión de [274](../274/perdidas.md)

Probar dos versiones de longitud similar con un dato exclusivo al final de la hidratada. La heurística de longitud no acredita redundancia. Registrar los pasajes omitidos por los límites de 12000 por página y 22000 adicionales al componer, distinguirlos de duplicados demostrados y excluirlos del respaldo hasta recuperarlos.
