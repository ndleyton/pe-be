# Langfuse integration

Langfuse is optional. Without both keys, tracing is off and the hardcoded prompts are used.

```bash
LANGFUSE_PUBLIC_KEY=your-langfuse-public-key
LANGFUSE_SECRET_KEY=your-langfuse-secret-key
LANGFUSE_HOST=https://us.cloud.langfuse.com  # must match the region of your keys
```

## What is traced

| Feature | Trace | Langfuse prompt (label `production`) | Code |
| --- | --- | --- | --- |
| Chat | `fitness-chat-conversation` | `fitness-chat-agent` | [`chat/service.py`](src/chat/service.py) |
| Workout parsing | `workout-parsing` | `parser-to-json` | [`workouts/service.py`](src/workouts/service.py) |
| Workout recap | `workout-recap` | None, the prompt is in code | [`workouts/recap.py`](src/workouts/recap.py) |

All three call Gemini. If fetching a managed prompt fails, the feature logs a warning and uses its fallback prompt.

## How it is wired

[`core/llm_tracing.py`](src/core/llm_tracing.py) owns the client and the trace helper (Langfuse SDK v5).

- Langfuse has its own OpenTelemetry provider, so spans containing prompts do not reach the application's OTLP exporter or sampler.
- Each trace gets a fresh ID, making it a Langfuse root rather than a child of the HTTP request span.
- Callers must call `.end()` on the span returned by `start_langfuse_trace`.

Traces contain user messages and workout data. Use a Langfuse project you control.
