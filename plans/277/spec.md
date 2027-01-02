# 277 · Plan editorial vinculado a pasajes

P0 · M · Dependencias 276 · [Contrato común y entrega](../274/programa.md)

## Resultado

En news_collector/editorial/depth.py valida el esquema de secciones del contrato y en components/editorial/ai_editor.py prepara el contexto. Reutiliza el brief de config/prompts.yaml. Para breve y noticia basta un esquema en memoria. Para formatos mayores pide el esquema en una etapa de planificación existente si cabe. Si no cabe, una sola solicitud adicional acotada en el piloto.

## Diseño

Cada sección aporta una respuesta distinta a una pregunta del lector y cita IDs de pasaje disponibles. Orden narrativo libre. Exige hallazgo y límite desde la apertura. Incluye método y contexto cuando sustentados. No conviertas opiniones derivadas del comunicado en voces independientes. Desacuerdo material sin resolver se atribuye explícitamente o retiene.

## Cierre

Valida referencias y cobertura antes de redactar. Elimina apartados opcionales sin sustento y recalcula formato. Si falta el núcleo, retén. Registra razones y versión del esquema. Una respuesta malformada no autoriza improvisar. Verifica el plan con los casos de 274 sin abrir la reserva.

## Verificación

Aplicar controles comunes según alcance y además make test-contracts test-boundaries quality-gate. Ejecutar [casos de aceptación](tests/aceptacion.md). Registrar resultados, comandos, SHA y límites en tests/results.md.
