# 279 · Redacción adaptativa en modo aislado

P0 · L · Dependencias 277, 278 · [Contrato común y entrega](../274/programa.md)

## Resultado

En news_collector/components/editorial/ai_editor.py, markdown_validation.py del mismo directorio y config/prompts.yaml introduce la rama experimental solo por invocación local explícita. Mantén el objetivo anterior en modo normal. Revisa traducción, crítica, reparación, enriquecimiento y proveedor alternativo con los límites medidos en 274.

## Diseño

Prefiere una generación completa. Si no cabe, genera por secciones del esquema con vocabulario, cifras y atribuciones compartidas, ensambla y revisa coherencia global. Prohíbe relleno y citas reconstruidas. Si cambia el proveedor recalcula presupuesto. Mantén el máximo de 20000 caracteres en primera entrega. Especiales que no quepan quedan fuera del piloto hasta probar capacidad adicional extremo a extremo.

## Cierre

Nunca cortes el resultado para entrar en presupuesto. Si se anticipa exceso, reduce alcance antes de escribir y deja motivo. Si ya hay exceso o final incompleto, retén. Pasa el texto ensamblado por 278. Sin publicación, persistencia de checkpoints productivos ni consumo de colas. Compara modo normal con snapshots anteriores salvo correcciones explícitas de seguridad.

## Verificación

Aplicar controles comunes según alcance y además make test-boundaries quality-gate quality. Ejecutar [casos de aceptación](tests/aceptacion.md). Registrar resultados, comandos, SHA y límites en tests/results.md.

## Medidas de [274](../274/perdidas.md)

Separar el resumen auxiliar de 400 caracteres y la muestra de enriquecimiento de 16000 del inventario verificable. Probar una traducción que omite una salvedad presente en la fuente. Registrar por intento tamaños reales y cobertura antes y después de reparar, incluyendo aciertos de caché.
