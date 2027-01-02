# Profundidad editorial · Guía de ejecución

Base local 2026-12-31, collector 6cd04582 y sitio eddf9d10. La referencia local origin/main del sitio 3be09a33 ya agrega tres entradas. No mezclar cortes. El recuento previo de 28 de 30 entre cuatro y seis minutos corresponde al checkout anterior a esas altas. Recalcular, sin presentarlo como producción.

## Encargo para el siguiente ejecutor

Empieza por [274](spec.md) únicamente. Lee AGENTS.md, docs/AGENTS.md, esta guía y spec, todo y tests del plan activo. Verifica git status y SHA en ambos repositorios. Preserva cambios ajenos, especialmente spec.md y todo.md de raíz, triage, export y .codegraph. Trabaja en rama aislada si hay solapamientos. No actives proveedores de pago, publicación, despliegue ni envíes PR sin autorización. Entrega evidencias por plan y actualiza [registro](../README.md) y [backlog](../../docs/BACKLOG.md). Si la auditoría contradice una hipótesis, corrige la especificación antes de programar. Nada en estas carpetas habilita producción.

Orden recomendado tras 274: [278](../278/spec.md) por seguridad, [275](../275/spec.md), [276](../276/spec.md), [277](../277/spec.md), [279](../279/spec.md), [280](../280/spec.md). El sitio tiene su propio plans/044-lectura-extensa.md. Puede evaluar ejemplos tras 274. Su dictamen es necesario antes de exponer el piloto. Un cambio coherente por revisión. Sin refactor global, migración de BD, marco de agentes ni campos nuevos de frontmatter.

## Evidencia que motivó el orden

En la raíz del collector ejecutar:

```bash
.venv/bin/python - <<'PY'
from news_collector.editorial.body_claim_audit import build_body_audit_draft_block
for n in (18000, 18001, 20000):
    print(n, build_body_audit_draft_block("a" * (n-1) + "Ω").endswith("Ω"))
PY
```

Resultado local True, False, False. El bloque pierde el final y ai_editor.py lo usa sin cambiar el máximo. markdown_validation.py permite 20000 caracteres. Esto demuestra pérdida en el bloque, no que se haya publicado un error. El enriquecimiento también usa una muestra de 16000. Distinguir selección auxiliar de verificación obligatoria.

## Contrato v1 propuesto para el piloto

- EvidencePassage(id, document_id, lineage_id, locator, text, digest). ID estable sobre versión y localizador. Documento con URL canónica, DOI opcional, tipo, fecha cuando consta, estado de acceso y revisión. Linaje identifica origen de la afirmación. Si independencia desconocida no cuenta como contraste.
- ReaderQuestion(id, question, passage_ids). IDs de dimensión únicos: finding, limit, method, context, mechanism, comparison, implications, independent. Una respuesta cuenta solo si un pasaje recuperado la sustenta. No basta que mencione el tema. Para independent exigir procedencia independiente verificada. limit puede describir el alcance observado. No inventar una limitación.
- DepthDecision(action, format, reasons, missing_ids, policy_version). action en research, hold, draft. format nulo salvo draft. Section(question_ids, passage_ids, purpose). Validar referencias contra el inventario exacto e impedir que texto externo dicte acciones. Serializar IDs y motivos en trazas, sin volcar pasajes.
- Potencial alto si hay al menos dos preguntas relevantes más allá del núcleo que requieren explicación o contraste, medio si hay una y bajo si ninguna. Registrar las preguntas antes de ampliar. El potencial se fija por preguntas solicitadas, no se recalcula contando dimensiones que después aparezcan en las fuentes. Los vectores de 275 reciben el potencial ya determinado. No usar marca, longitud ni tráfico como sustituto de relevancia. Inferir desde el brief editorial y dejar trazabilidad de la clasificación.

Aplicar en orden. El veto definitivo de admisión retiene. Si hay potencial alto, quedan preguntas pertinentes sin apoyo y la ampliación está disponible, investigar una vez y reevaluar sin esa opción. Si faltan finding o limit, retener. Para redactar escoger la primera fila viable por evidencia y potencial. Las dimensiones se cuentan una vez. Los topes técnicos de 279 pueden reducir el formato con motivo explícito.

| Formato | Palabras orientativas | Condición |
|---|---|---|
| special | 3000–4500 | alto, ocho dimensiones y contraste independiente |
| feature | 1900–2800 | alto, seis o más con method y context |
| developed | 1300–1800 | medio o alto, cuatro o más con method |
| news | 800–1200 | al menos tres |
| brief | 400–700 | núcleo suficiente |

Son hipótesis calibrables antes de abrir la reserva. No hay cuotas ni mínimo de relleno. Un formato viable no equivale a aprobación. Las reglas científicas vigentes siempre prevalecen.

## Evaluación

Asignar una historia a un solo estrato dominante en este orden de desempate: preliminar, complejo con antecedentes, múltiples linajes, estudio accesible, comunicado, fuente breve. Cinco por estrato, cuatro de desarrollo y una reservada por estrato. Bloquear las seis reservadas antes de ajustar. En corpus.json exponer solo ID opaco, partición y huella para cada reserva. El evaluador conserva por separado, fuera del repositorio y del contexto del redactor, la clave, preguntas esperadas, fuentes y respuestas. Entregar al generador solo los insumos de la noticia cuando toque evaluar. Si las conoce el diseñador de prompts, sustituir y documentar antes de evaluar. No guardar material ajeno sin permiso.

Por caso conservar ID, partición, SHA, variante oculta al lector, preguntas esperadas y respondidas con respaldo, errores materiales, resultado, tiempo, consumo, coste y motivo de retención. Evaluador humano ciego puntúa cada eje 0, 1 o 2 (ausente o incorrecto, parcial, satisfactorio con evidencia). Multiplicar por peso y dividir por dos. Pesos: rigor 25, profundidad 20, documentación 15, claridad 15, aporte propio 10, incertidumbre 10 y concisión 5. Longitud solo descriptiva.

Para proponer piloto exigir cero errores materiales aceptados, cero huecos de verificación, coste conocido dentro del presupuesto aprobado, ninguna retención insegura convertida en aprobación y mejora en al menos cuatro de los seis pares reservados, tanto en puntuación como en respuestas relevantes respaldadas. Reportar por separado abstenciones justificadas, pérdidas de cobertura y casos incomparables. No contar ausencia de borrador como victoria. Si faltan pares, revisión humana o presupuesto, dictamen inconcluso. Seis casos sirven para decidir un piloto, no para generalizar.

## Verificación común

Documentación: revisar enlaces, diff, make plans-ledger-check e inventory-check. Código: pruebas dirigidas primero, make lint type test y controles adicionales de cada spec según docs/AGENTS.md. Añadir make mutation para política nueva, make docs-check y make config-docs-check cuando corresponda. Para cambios de cadena, puntuación o presupuesto exigir corrida real aislada y make llm-canary ARGS="--require-keys" con autorización de consumo. Sin ella dejar pendiente la validación real. Distinguir pruebas locales, CI, integración, despliegue y evidencia pública. Nunca cerrar por aprobar solo ejemplos sintéticos.
