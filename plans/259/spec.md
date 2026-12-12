# 259 · Copia fiel del frontend para el pipeline E2E

La copia desreferencia los enlaces de herramientas del frontend. En un checkout sin submódulo falla al copiar. Con el submódulo inicializado Prettier ve 72 archivos de terceros como fuentes locales.

Conservar los enlaces de la copia de fuentes en news_collector/logic/workflows/pipeline_e2e.py. Mantener separados node_modules y los archivos especiales. Probar enlaces relativos existentes y colgantes en tests/e2e_pipeline/test_pipeline_e2e.py. Verificar con `make test-e2e` y el frontend hermano. No modificar la validación de producción ni excluir controles.

## Verificación local · 2026-12-12

Ambas variantes de la prueba de enlaces fallaron antes y pasaron después. El pipeline aislado en la configuración de CI pasó los 16 escenarios. El frontend también excluye de ESLint el submódulo externo Impeccable, igual que TypeScript y Prettier.

Pendiente de integración y CI remota.
