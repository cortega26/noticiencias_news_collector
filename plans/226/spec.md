# Plan 226: una reparación acotada antes de que el gate de evidencia bloquee

## Contexto (evidencia del 2026-12-03)

- Entre el 10 y el 25 de noviembre, el gate de evidencia (plan 212) bloqueó 12
  de 15 publicaciones diarias. Ninguna corrida intentó reparar el borrador:
  cada bloqueo costó el día.
- Corpus real: 7 borradores bloqueados reconstruidos desde la caché del editor
  (`data/cache/editor`). Seis siguen bloqueados en `origin/main`. Los datos no
  respaldados son, casi todos, conocimiento general que agregó el modelo
  redactor: siglas de agencias (ESA, JAXA, LSST), años de contexto, «miles de
  millones». El gate acierta al bloquearlos.
- Dos son falsos positivos demostrables:
  - «miles de usuarios» cuando la fuente dice «200,000 people» (artículo 7268);
  - «EEUU», sin puntos, cuando la fuente dice «United States».

## Cambios

1. `grounding._check_vague`: un cuantificador vago queda respaldado por una
   cifra exacta de su orden de magnitud en la fuente (miles: 10^3–10^5;
   millones: 10^6–10^8; billones: 10^9+; cientos: 10^2; decenas: 10^1).
   «Miles de millones» cuenta como 10^9–10^11, no como miles.
2. `evidence_gate`: equivalencias español–inglés frecuentes (EEUU, OTAN, OCDE,
   EPOC, ELA, TDAH, VPH, VRS, ECG). Nueva función `gate_markdown()`, que arma
   los campos con afirmaciones de un borrador que aún no tiene frontmatter.
3. `components/editorial/evidence_repair.py` (política pura): evalúa el gate
   sobre el borrador derivado. Si bloquearía, hace UNA reparación:
   - el modelo redactor recibe la fuente y la lista de datos, y los quita o
     los ancla a la fuente (prompt `evidence_gate_repair`);
   - titulares y enriquecimiento se re-derivan del cuerpo reparado;
   - se acepta solo si queda estrictamente mejor: menos datos no respaldados
     y ninguno nuevo.

   Si falla, vuelve el original. El gate del motor sigue corriendo después y
   sigue fallando cerrado.
4. `EditorAgent.prepare_article`: etapa 6b, antes de la verificación de
   fact-check (etapa 7). Reescribe la caché de la etapa 2 para que una
   reanudación no recupere el cuerpo sin reparar. La traza queda en las notas
   de revisión del PR.

## Verificación

- `tests/unit/editorial/test_evidence_repair.py`: borrador limpio (sin
  llamada), reparación exitosa, reparación que introduce datos nuevos
  (descartada), fallo del proveedor, mejora parcial, campos del
  `gate_markdown`, magnitudes y EEUU.
- Prueba en vivo con proveedores reales sobre el corpus: resultados en
  `plans/226/tests/results.md`.
- `make lint`, `make test`.
