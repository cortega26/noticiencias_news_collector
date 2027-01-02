# 280 · Evaluación ciega y adopción progresiva

P0 · L · Dependencias 279 · [Contrato común y entrega](../274/programa.md)

## Resultado

Extiende el mecanismo de evaluación existente bajo tests/data/editorial_eval y scripts/ con una ejecución aislada por caso y variante. Genera resultados por intento y resumen reproducible bajo reports/. Ningún envío, PR, cambio de producción ni uso de credenciales por defecto. Ver protocolo en programa.md.

## Diseño

Aplica 278 a ambos brazos. Compara control y candidato con idéntica noticia de entrada y fecha de corte. Conserva evidencia adicional como parte del tratamiento. En una submuestra repite con evidencia idéntica para separar investigación de redacción. Alterna orden ciego y registra versión de prompts, modelos, latencia, tokens, coste por intento y por aprobado, rechazos y rúbrica. Separa fallos de proveedor de defectos editoriales.

## Cierre

Entrega dictamen mantener, revisar o ampliar con ejemplos y costes. Antes de piloto visible exige validación de lectura frontend 044, autorización operativa y presupuesto explícito. Progresión propuesta de 5, 25 y 100 por ciento mediante asignación estable por ID, con revisión tras cada lote de 30. Revertir al modo previo ante fallo crítico o exceso de presupuesto, sin desactivar 278 ni reusar borradores incompatibles.

## Verificación

Aplicar controles comunes según alcance y además make test-boundaries quality-gate quality. Ejecutar [casos de aceptación](tests/aceptacion.md). Registrar resultados, comandos, SHA y límites en tests/results.md.

## Integridad de la comparación tras [274](../274/perdidas.md)

Antes de abrir cada caso, el evaluador comprueba la huella congelada, la identidad de investigación y la versión de entrada. Ante discrepancia aislar el caso y documentar sustitución antes de evaluar. No unir por refinery_id solo. Registrar consumo en la frontera del proveedor. Conservar null cuando falten datos y separar tiempo de etapa, uso de caché y latencia del proveedor.
