# 278 · Cobertura integral antes de ampliar textos

P0 · L · Dependencias 274 · [Contrato común y entrega](../274/programa.md)

## Resultado

En news_collector/editorial/body_claim_audit.py y components/editorial/ai_editor.py corrige primero la pérdida del final. Cubre auditoría inicial, comprobación residual, corrección, citas y reanudación. Revisa markdown_validation.py, quote_fidelity.py y la atestación de EditorialDraft. Prioridad independiente de la activación de formatos.

## Diseño

Primera entrega segura si un texto excede capacidad: retener explícitamente sin aprobar una muestra. Después divide por párrafos y oraciones bajo presupuesto real de cada modelo descontando instrucciones, evidencia, metadatos y salida. Cada bloque lleva offsets Unicode [inicio,fin), huella del cuerpo final y pasajes completos. Valida unión exacta sin huecos y respuesta válida por bloque. Incluye titulares, campos enriquecidos y citas completas. Contrasta contradicciones entre bloques en revisión global. Si una unidad indivisible no cabe, retén.

## Cierre

Fusiona hallazgos por posición e identidad. Una comprobación perdida, inválida o sin evidencia invalida el conjunto. Toda edición invalida atestación previa y exige reverificación del resultado final, incluida fidelidad de citas. Reanudar solo con las mismas huellas de texto, metadatos, evidencia y política. Distingue cobertura de entrada de exactitud semántica. Nunca uses un indicador de cobertura como garantía de verdad.

## Verificación

Aplicar controles comunes según alcance y además make test-contracts test-boundaries quality-gate quality. Ejecutar [casos de aceptación](tests/aceptacion.md). Registrar resultados, comandos, SHA y límites en tests/results.md.

## Regresiones identificadas en [274](../274/perdidas.md)

Probar también presencia de etiquetas y contradicciones residuales con el dato decisivo al final. Una cita 13, multilineal o fuera de 20–600 caracteres no puede desaparecer sin clasificación. Incluir diez hallazgos menores y un undécimo crítico, y dos afirmaciones con prefijo común de 300 caracteres. Procesar todos o retener, sin degradar severidad al deduplicar. Exigir el pasaje pertinente incluso si cae fuera de la selección de 40000 caracteres de fuente.

## Decisiones de ejecución

Conservar el máximo editorial de 20000. Los bloques locales de hasta 18000 se cortan en límites de párrafo u oración sin romper citas. Si hay varios, exigir además una pasada global con el texto íntegro. Si el contexto completo o la evidencia no caben, retener. Medir el mensaje ya serializado con una cota conservadora UTF-8 y reserva de salida por proveedor. Comprobar de nuevo el artefacto normalizado antes de vincular la atestación. Las pruebas locales no acreditan precisión ni capacidad real de una llamada remota.
