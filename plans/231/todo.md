# Plan 231 TODO

- [x] Definir `GeminiPurposeProfile` y campos de razonamiento/salida en `noticiencias/config_schema.py`.
- [x] Soportar `thinking_level` (`thinkingConfig.thinkingLevel`) y `maxOutputTokens` en `GeminiProvider`.
- [x] Resolver perfil por propósito en `factory.py` (`get_provider`).
- [x] Separar propósitos por etapa en `EditorAgent` manteniendo compatibilidad con mocks/sustituciones de `self.provider`.
- [x] Configurar `config.toml` con Gemini 4 / 3.8 Flash y `groq` en `fact_check` / `scoring`.
- [x] Actualizar documentación (`docs/config_fields.md`, `docs/ARCHITECTURE.md`) y pruebas unitarias.
- [x] Ejecutar `make lint`, `mypy`, `make lint-imports`, `make config-docs-check`, `make docs-check`, `make docs-review`, `make inventory-check` y suite unitaria (`4771 passed` en sandbox + `69 passed` fuera de sandbox; único pendiente ajeno al cambio: timeout >10s en `test_healthy_stack_is_reused`).
- [x] Con la API key con créditos cargada en `.env`, ejecutar `make llm-canary ARGS="--require-keys"` y prueba en vivo (`CANARY OK: 20/20 items by LLM (100%) in 2.9s`; 7 modelos Gemini `4-*`/`3.x`/`2.5` y enrutamiento por propósito `translation`/`editorial_critic`/`headlines` en vivo `OK`).
