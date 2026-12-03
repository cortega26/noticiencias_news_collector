# Plan 227: cadena LLM editorial — respaldo local real y OpenCode Go

## Contexto (2026-12-03)

- En noviembre, el 100 % de las llamadas de redacción (`purpose=editing`) las
  sirvió `gemini-2.5-flash`, porque NVIDIA (Nemotron Ultra) estaba degradado.
  En la comparación de hoy, Gemini 2.5 Flash fue el redactor más débil: 173
  palabras para un encargo de 450-600.
- El último recurso local apuntaba a `qwen3-next:80b`, que ya no está
  instalado: fallaba en cada llamada. Además enviaba `num_ctx=8192`, que trunca
  los prompts editoriales completos, y no desactivaba el «thinking» de los
  modelos Qwen 3.5+.
- Decisión del dueño: usar modelos locales y, si no alcanza, la API de
  OpenCode Go.

## Comparación (misma fuente y misma consigna, 2026-12-03)

| Modelo | Resultado |
|---|---|
| Nemotron Ultra 550B (NVIDIA, gratis) | Mejor: preciso, con límites y atribución. 38 s |
| qwen3.6:35b local (CPU, ~10,6 tok/s) | Fluido, con relleno promocional y anglicismos; omitió la sección de límites. ~2 min |
| gemini-2.5-flash | 173 palabras: no cumplió el encargo |
| gemini-3.5/3.8-flash (clave gratuita) | 503 persistente |
| Gemini Pro (clave gratuita) | Cuota agotada |
| OpenCode Go | Cuota mensual al 100 % hasta el 2026-12-10 (429); sin comparar aún |

## Cambios

1. `[ollama]`: `qwen3.6:35b` (instalado) y opciones nuevas: `num_ctx` (32768
   por defecto) y `think` (false). `OllamaProvider` y la fábrica las usan.
2. Endpoint `opencode_go` (OpenAI-compatible, clave en `OPENCODE_GO_API_KEY`).
   Se identifica de forma honesta (`User-Agent: noticiencias-editorial/1.0`)
   y envía la cabecera de sesión estable que pide la API. Con la cuota
   agotada responde 429 y la cadena sigue.
3. `[llm.purpose_chains]`: `editing` e `image_brief` = OpenCode Go → Nemotron
   (NVIDIA) → Nemotron (OpenRouter `:free`) → gpt-oss-120b (Cloudflare) →
   Ollama local. Gemini queda fuera de la redacción.

## Pendiente

- 2026-12-10: con la cuota renovada, comparar los modelos de Go (kimi-k3,
  glm-5.4, qwen4-max, gemini-4-argon, deepseek-v4-pro) en la misma tarea y
  fijar el mejor. Vigilar el consumo de cuota (`/v1/usage`).

## Verificación

- Tests: payload de Ollama (`num_ctx`, `think`), configuración publicada
  (modelo local, cadena editorial sin Gemini) y lista de endpoints.
- Llamada en vivo a `qwen3.6:35b` a través de `OllamaProvider`: 37 s, español
  correcto.
