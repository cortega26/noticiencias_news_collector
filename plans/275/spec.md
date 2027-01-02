# 275 · Contrato y decisión de profundidad

P0 · M · Dependencias 274 · [Contrato común y entrega](../274/programa.md)

## Resultado

En news_collector/contracts/editorial_depth.py define modelos Pydantic internos inmutables con campos extra prohibidos. Mapeo de entradas heredadas en contracts/adapters.py. En editorial/depth.py implementa selección pura según programa.md. Ningún campo nuevo en publicación, almacenamiento o API.

## Diseño

Separa prioridad de investigación y formato viable. Devuelve decisión motivada con códigos estables, preguntas sin respaldo y referencias. Reutiliza el dictamen de sustancia vigente como veto. La política no consulta red, configuración ni reloj. Consume el inventario normalizado, incluso si está vacío. Usa las pruebas vectoriales locales. Documenta el contrato en docs/PIPELINE_CONTRACTS.md.

## Cierre

Con los mismos insumos en distinto orden debe resultar la misma decisión. No conectar aún el flujo en vivo. Comprobar compatibilidad del adaptador y payload publicado con fixtures actuales.

## Verificación

Aplicar controles comunes según alcance y además make test-contracts docs-check. Ejecutar [casos de aceptación](tests/aceptacion.md). Registrar resultados, comandos, SHA y límites en tests/results.md.

## Casos heredados de [274](../274/perdidas.md)

El adaptador debe separar referencia bibliográfica, texto recuperado y pasaje efectivamente disponible. Probar una página de origen hidratada y su copia, un DOI sin pasaje y un ID local reutilizado con otra URL. Ninguno basta para acreditar contraste. Probar los tres potenciales con preguntas de desarrollo fijadas antes de recuperar evidencia.
