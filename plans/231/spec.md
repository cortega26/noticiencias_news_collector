# Plan 231: enrutamiento Gemini 4 / 3.8 Flash por etapa y nivel de razonamiento

## Contexto (2026-12-03)

- Plan 227 excluyó `gemini` de `editing`, `audience` e `image_brief` porque en noviembre solo existía un modelo global (`gemini-2.5-flash`) en `[gemini]`, sin control de `thinkingLevel` ni separación entre generación larga y crítica en JSON.
- El dueño decidió migrar el pipeline hacia los modelos de Google usando los créditos mensuales de la suscripción (vía `NOTICIENCIAS__GEMINI__API_KEY` con facturación vinculada en Google AI Studio), manteniendo `groq` (`openai/gpt-oss-120b`) en `fact_check` y `scoring` tras verificar en vivo (`2026-12-03`) que responde JSON válido en `0.2s` y preserva independencia total entre verificador y redactor (ADR-0010 / Plan 200 / Plan 206).
- El catálogo `/v1beta/models` confirmó disponibilidad de `gemini-3.8-flash`, `gemini-4-hydrogen`, `gemini-4-neon` y `gemini-4-carbon`.

## Metas

1. Soportar en `GeminiProvider` control de razonamiento (`thinking_level` -> `generationConfig.thinkingConfig.thinkingLevel`) y límite explícito de salida (`max_tokens` -> `generationConfig.maxOutputTokens`), manteniendo compatibilidad hacia atrás con llamadas y pruebas existentes.
2. Permitir configuración por propósito (`[gemini.purposes.<purpose>]` con `model`, `thinking_level`, `max_tokens`) en `noticiencias/config_schema.py` y `news_collector/infrastructure/llm/factory.py` reutilizando la misma clave `NOTICIENCIAS__GEMINI__API_KEY`.
3. Separar en `EditorAgent` los propósitos de traducción (`translation`), redacción/reparación (`editing`), crítica técnica (`technical_critic`), crítica editorial (`editorial_critic`), titulares/crítica (`headlines`, `headline_critic`) y enriquecimiento (`enrichment`), manteniendo `fact_check` independiente y compatibilidad total con inyecciones/monkeypatches de `provider` en tests.
4. Configurar `config.toml` siguiendo la regla costo/calidad:
   - Extracción / clasificación / selección / titulares / enriquecimiento (`prescoring`, `scoring`, `classification`, `technical_critic`, `headlines`, `enrichment`): `gemini-3.8-flash` con `thinking_level = "LOW"`.
   - Traducción y redacción larga (`translation`, `editing`): `gemini-4-hydrogen` con `thinking_level = "LOW"`.
   - Crítica editorial, audiencia e imagen (`editorial_critic`, `headline_critic`, `audience`, `image_brief`): `gemini-4-neon` con `thinking_level = "LOW"`.
   - Verificación factual (`fact_check`): `groq` (`openai/gpt-oss-120b`) primero por independencia y latencia; respaldo `gemini-4-neon` con `thinking_level = "MEDIUM"`, `cloudflare` y `ollama`.
   - `scoring`: `groq` primero; `gemini-3.8-flash` (`LOW`) segundo.

## Detalles de implementación

1. **`noticiencias/config_schema.py`**:
   - Añadir `GeminiPurposeProfile(StrictModel)` (`model: Optional[str]`, `thinking_level: Optional[str]`, `max_tokens: Optional[PositiveInt]`), validando `thinking_level` en `{"MINIMAL", "LOW", "MEDIUM", "HIGH", "XHIGH"}` (normalizado a mayúsculas).
   - Añadir en `GeminiConfig`: `thinking_level: Optional[str] = None`, `max_tokens: Optional[PositiveInt] = None`, `purposes: Dict[str, GeminiPurposeProfile] = Field(default_factory=dict)`.
   - Mantener `GeminiConfig.model` default en `"gemini-2.5-flash"` en el esquema Python para preservar contratos de tests sin `config.toml`.
2. **`news_collector/infrastructure/llm/gemini_provider.py`**:
   - Añadir `thinking_level: Optional[str] = None` y `max_tokens: Optional[int] = None` en `__init__`, `generate_async`, `generate_sync` y `_prepare_payload`.
   - Inyectar `generationConfig.maxOutputTokens` cuando `max_tokens` está definido y `generationConfig.thinkingConfig.thinkingLevel` cuando `thinking_level` está definido y el modelo resuelto es `gemini-*` (no `gemma-*`).
   - Mantener el prefijo `System Instruction: ...` cuando `system` está presente (invariante verificada por `test_prepare_payload_variants`).
3. **`news_collector/infrastructure/llm/factory.py`**:
   - En `get_provider(..., purpose=...)`, resolver `GeminiPurposeProfile` desde `cfg.gemini.purposes.get(purpose)`:
     - Modelo: override explícito Gemini en argumento `model`, si no `profile.model`, si no `cfg.gemini.model`.
     - `thinking_level`: `profile.thinking_level or cfg.gemini.thinking_level`.
     - `max_tokens`: `profile.max_tokens or max_tokens or cfg.gemini.max_tokens`.
4. **`news_collector/components/editorial/ai_editor.py`**:
   - Añadir helper `_provider_for_stage(stage_attr)` que respeta sustituciones externas de `self.provider` en tests.
   - Resolver proveedores dedicados por etapa (`translation`, `technical_critic`, `editorial_critic`, `headlines`, `headline_critic`, `enrichment`) además de `editing` (`self.provider`) y `fact_check` (`self.fact_check_provider`).
   - Actualizar `translator_model`, `editor_model`, `headlines_model`, `enrichment_model` con el modelo efectivo de cada etapa cuando el proveedor es nube (`NvidiaProvider`, `GeminiProvider`, `OpenAICompatProvider`, `FallbackProvider` con primario nube).
5. **`config.toml`, docs y pruebas**:
   - Actualizar `[gemini]` y `[llm.purpose_chains]` en `config.toml`.
   - Regenerar `docs/config_fields.md` (`make config-docs`), actualizar `docs/ARCHITECTURE.md` (regla `make docs-review`), y crear tests en `plans/231/tests/` y `tests/unit/infrastructure/llm/`.

## Verificación

- `make lint`
- `make type`
- `make test`
- `make config-docs-check`
- `make docs-check`
- `make docs-review`
- `make inventory-check`
- Una vez el titular cargue la API key con facturación en `.env`: `make llm-canary ARGS="--require-keys"` y prueba en vivo de `GeminiProvider` con `thinking_level="LOW"`.
