# 278 · Validación local del 1 de enero de 2027

Backend 6cd04582dbb9169a95d27fac6560634349cc0cff con cambios sin commit en fix/plan-278. Contratos del sitio eddf9d1046f950ed754684697e6bd2d44148f0ca. Dependencia [274](../../274/tests/results.md) auditada. El catálogo histórico sigue ligado a sus dos SHA. Estado parcial por validación real pendiente.

## Aceptación local

- tests/unit/editorial/test_plan278_coverage.py ejercitó Ω al inicio, centro y fin en 15999, 16000, 16001, 17999, 18000, 18001, 20000 y 20001 caracteres. Los 21 casos admisibles reconstruyeron exactamente el texto y conservaron el marcador. Los tres excesos se rechazaron. Esto mide transporte de texto.
- Una cita multilineal sobre el corte pasó completa al segundo bloque. Una unidad indivisible demasiado larga quedó retenida. Faltar un bloque, repetir otro, cambiar la revisión, recibir una respuesta inválida u omitir la revisión global impidió aprobar. El undécimo hallazgo crítico y los prefijos comunes de 300 caracteres conservaron su efecto.
- test_fact_check_verification.py comprobó dos revisiones locales y una global con contradicción entre extremos simulada en la frontera del modelo, además del final en revisión residual y etiquetas. test_quote_fidelity.py cubrió la cita 13, longitudes extremas y respuestas incompletas. Se procesan lotes de hasta 12.
- Las pruebas de borrador, ensamblado y reanudación rechazaron ediciones sin nueva revisión y cambios de evidencia o política. La revisión independiente motivó reforzar el análisis de respuestas, la reserva para reparaciones y el control tras normalización y al ensamblar. Se actualizaron los dobles de fase para incluir la revisión final.

## Reproducción sin generación

Desde el backend ejecutar `PYTHONPATH=. .venv/bin/python plans/278/tests/replay.py data/news_v3.db` sobre la BD local de 274 en modo de solo lectura. Solo casos de desarrollo. Los cuatro conservaron el cuerpo exacto en un bloque y rechazaron la atestación anterior, como se esperaba.

| Ejecución | Artículo | Caracteres cuerpo | Caracteres evidencia | Citas cuerpo |
|---|---|---|---|---|
|359|12463|6313|34541|2|
|360|12595|4300|7782|0|
|356|12443|6487|7709|6|
|352|8265|4880|4294|1|

## Controles

- make lint type test y make quality (incluye type) correctos. 5268 aprobadas, 5 omitidas y 201 excluidas. Cobertura 91,26 % frente a 88,44 %. Se comprobó adicionalmente el umbral sobre cambios sin commit adaptando la comparación de Git en una copia temporal del script. Las pruebas de sockets locales requirieron salir del sandbox por EPERM.
- make test-contracts, 323 aprobadas con los contratos del sitio disponibles. make test-boundaries, 3 aprobadas. make quality-gate, tres instantáneas válidas. make docs-check, 15 documentos tras completar los archivos locales del sitio. make config-docs-check pasó con aviso de importación de config_manager.
- make mutation en copia aislada con NOTICIENCIAS_ALLOW_REPO_WRITES=1 por las estadísticas que genera mutmut. 3161 detectadas, 463 supervivientes y una sin probar en grounding, 87,2 % global. body_claim_audit alcanzó 94,1 %. Tras el fallo inicial se amplió la cobertura y se incluyeron las pruebas existentes de URL pública en la selección de mutación. Sin modificar umbrales ni código de URL.
- make quality terminó con avisos. pip-audit detectó GHSA-rr9w-vmjp-9cg9 en Pillow 13.0.0 sin bloquear el control configurado. Semgrep informó siete hallazgos en migraciones y storage/models.py fuera del cambio. No se modificaron esas dependencias ni archivos.

## Límites

Se retiene si la evidencia supera 40000 caracteres o el mensaje completo con reserva de salida no cabe. La cota UTF-8 puede retener de más. No se han calibrado la capacidad efectiva, precisión, coste ni latencia de las llamadas adicionales. Falta autorización de consumo para una generación real aislada y `make llm-canary ARGS="--require-keys"`. Sin CI, publicación, despliegue ni habilitación del piloto. Puede seguir [275](../../275/spec.md) de forma independiente.
