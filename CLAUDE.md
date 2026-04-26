# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Chinese Text-to-SQL Agent built on **Vanna 2.0** (not 0.x). Users ask questions in natural language, the agent generates SQL, executes it against PostgreSQL (`alpha_db` — a WorldQuant BRAIN alpha research database), and returns results with Chinese commentary.

## Commands

```bash
uv run main.py cli       # Interactive CLI
uv run main.py web       # FastAPI Web UI → http://localhost:8000
uv run main.py chainlit  # Chainlit Web UI → http://localhost:8000 (recommended)
uv run main.py feishu    # Feishu bot webhook server
uv run main.py train    # Load training data into ChromaDB
uv run main.py eval     # Run evaluation against held-out test cases
uv add <package>        # Add dependency (uses uv, not pip)
```

No automated test suite. Use `uv run main.py eval` for accuracy testing.

## Architecture

### Agent Composition (`agent/core.py`)

All modes share a single `create_agent()` factory that composes:

```
Agent = OpenAILlmService (cloud LLM via OpenAI-compatible API)
      + SmartRunSqlTool + SafePostgresRunner (PostgreSQL with timeout + validation)
      + CosineChromaMemory (local ChromaDB with BGE embeddings, cosine similarity)
      + StaticSystemPromptBuilder (static or slim prompt based on RAG_MODE)
      + DynamicRAGEnhancer (runtime ChromaDB retrieval when RAG_MODE=dynamic)
      + TokenTrackingMiddleware + SlimSummaryMiddleware (token tracking + slim summary prompt)
      + SQLRetryHook (max 2 retries on SQL errors)
      + LangfuseProvider (optional observability)
      + UiFeatures (all features enabled — shows SQL, tool args, errors in Web UI)
```

### Configuration Flow

`.env` → `config/settings.py` (Pydantic BaseSettings) → consumed by `agent/core.py`

Key settings: `LLM_*` (cloud model), `PG_*` (database), `RAG_MODE` (static/dynamic), `SQL_*` (safety), `EMBEDDING_MODEL` (local vector model), `CHROMA_*` (vector store).

### RAG Modes

- **static** (`RAG_MODE=static`): Full DDL + 35 QA pairs + docs injected into system prompt (~9600 chars). Default, no ChromaDB data needed at runtime.
- **dynamic** (`RAG_MODE=dynamic`): Slim prompt with role + rules + table names only (~200 chars). `DynamicRAGEnhancer` retrieves top-k relevant context from ChromaDB per query. Requires `uv run main.py train` first.

### SQL Safety Pipeline

1. `sqlglot` parsing — only single SELECT allowed, rejects DML/DDL/multi-statement
2. Auto-LIMIT — appends `LIMIT 1000` if no LIMIT clause
3. `SafePostgresRunner` — `SET LOCAL statement_timeout` per query (default 30s)
4. Smart truncation — ≤50 rows full, >50 rows → head(20) + tail(5) + describe()

### Error Self-Repair

When SQL fails, the error (with original SQL and fix hints) is fed back to the LLM, which can rewrite and retry. `SQLRetryHook` caps retries at 2 per tool per conversation turn.

### Training Data Pipeline

**Static injection into system prompt** (when `RAG_MODE=static`). `agent/system_prompt.py` reads files at startup:

- `training/data/ddl/*.sql` → table schemas
- `training/data/qa_pairs.json` → question→SQL examples (35 pairs)
- `training/data/docs/*.md` → business context

`uv run main.py train` loads the same data into ChromaDB for dynamic RAG retrieval.

### Key Custom Classes

| Class | File | Purpose |
|-------|------|---------|
| `CosineChromaMemory` | `agent/core.py` | ChromaDB with `hnsw:space: "cosine"` instead of default L2 |
| `StaticSystemPromptBuilder` | `agent/system_prompt.py` | Builds system prompt (full or slim mode) |
| `DynamicRAGEnhancer` | `agent/system_prompt.py` | Runtime ChromaDB retrieval, implements `LlmContextEnhancer` |
| `SmartRunSqlTool` | `agent/sql_tool.py` | SQL validation (sqlglot) + auto-LIMIT + smart truncation |
| `SafePostgresRunner` | `agent/sql_runner.py` | PostgresRunner with statement_timeout |
| `SQLRetryHook` | `agent/hooks.py` | Limits SQL retry to 2 attempts via `LifecycleHook` |
| `TokenTrackingMiddleware` | `agent/middleware.py` | Accumulates token counts, prints per-call |
| `SlimSummaryMiddleware` | `agent/middleware.py` | Slim prompt for summary (2nd LLM call) |
| `ModelSwitchingMiddleware` | `agent/middleware.py` | Different models for SQL vs summary |
| `LangfuseProvider` | `agent/observability.py` | Langfuse integration via `ObservabilityProvider` |
| `SimpleUserResolver` | `agent/user_resolver.py` | Resolves CLI/Web/Feishu users |

## Vanna 2.0 API Notes

This project uses **Vanna 2.0.2**, not the 0.x pattern. Key differences:

- **No `vn.train()`** — Use `agent_memory.save_tool_usage()` and `save_text_memory()`
- **No multiple inheritance** — Agent composes LlmService + ToolRegistry + AgentMemory
- **`Agent.send_message()` takes `RequestContext`**, not `User` directly
- **`ToolContext` requires `agent_memory` field** — must pass `agent.agent_memory`
- **`ToolRegistry.register_local_tool(tool, access_groups=[])`** — empty list = all users

### Extension Points Used

| Vanna Interface | Our Implementation | Purpose |
|----------------|-------------------|---------|
| `SystemPromptBuilder` | `StaticSystemPromptBuilder` | Build system prompt |
| `LlmContextEnhancer` | `DynamicRAGEnhancer` | Runtime RAG retrieval |
| `LlmMiddleware` | `TokenTrackingMiddleware`, `SlimSummaryMiddleware`, `ModelSwitchingMiddleware` | Token tracking, slim prompt, model switching |
| `LifecycleHook` | `SQLRetryHook` | SQL retry limit |
| `ObservabilityProvider` | `LangfuseProvider` | Langfuse tracing |
| `SqlRunner` | `SafePostgresRunner` | Query timeout |

## UI Feature Flags

`UiFeatures` controls what the Web UI shows. All features registered with `[]` (all users):

- `UI_FEATURE_SHOW_TOOL_NAMES` — shows "Execute run_sql" task
- `UI_FEATURE_SHOW_TOOL_ARGUMENTS` — shows the SQL in a StatusCard
- `UI_FEATURE_SHOW_TOOL_ERROR` — shows SQL errors
- `UI_FEATURE_SHOW_TOOL_INVOCATION_MESSAGE_IN_CHAT` — inline tool messages
- `UI_FEATURE_SHOW_MEMORY_DETAILED_RESULTS` — shows memory search results

## Database

PostgreSQL at `${PG_HOST}:${PG_PORT}/alpha_db`. 10 tables: `alphas`, `alpha_pnls`, `alpha_tasks`, `alpha_selections`, `alpha_meta_cache`, `wqb_datasets`, `wqb_fields`, `wqb_operators`, `wqb_operators_history`, `research_progress`. All quant/alpha research data.

Query results are saved as CSV in `data/query_results/`. Full results always saved regardless of LLM truncation.
