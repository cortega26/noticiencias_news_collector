# 258 · Alinear la prueba de integración de callbacks con el plan 243

Base `771c9bca`. En la línea base, test_corrected_run_delivery_can_complete_only_the_exact_attempt rechazaba un cambio de bytes dentro de un PR único. El contrato del plan 243 registra ambos hashes y permite completar ese intento.

Modificar únicamente tests/integration/test_publication_callback_contract.py. Conservar el caso de compatibilidad v1, rechazar otra referencia de PR, comprobar reentrega idempotente y exigir evidencia de los dos hashes si cambia el contenido. Ningún cambio en callbacks de producción.

Verificar con `.venv/bin/python -m pytest --no-cov tests/integration/test_publication_callback_contract.py` y `make test-integration` usando el frontend hermano real. Exigir cero fallos y que los casos v2 se ejecuten.

## Verificación local · 2026-12-12

El control inicial falló en el caso de bytes distintos. El emisor real pasó los 10 casos, incluidos edición del mismo PR, hashes auditables y PR equivocado. Pasaron 121 pruebas de integración y 200 marcadas e2e. El acceso de red opcional de Scrapling quedó desactivado.

Pendiente de integración y CI remota.
