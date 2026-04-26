# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Chinese Text-to-SQL Agent built on **Vanna 2.0** (not 0.x). Users ask questions in natural language, the agent generates SQL, executes it against PostgreSQL (`alpha_db` — a WorldQuant BRAIN alpha research database), and returns results with Chinese commentary.

## Commands

```bash
uv run main.py cli      # Interactive CLI
uv run main.py web      # FastAPI Web UI → http://localhost:8000
uv run main.py feishu   # Feishu bot webhook server
uv run main.py train    # Load training data into ChromaDB
uv add <package>        # Add dependency (uses uv, not pip)
```

No test suite exists yet.

## Architecture

### Agent Composition (`agent/core.py`)

All modes share a single `create_agent()` factory that composes:

```
Agent = OpenAILlmService (cloud LLM via OpenAI-compatible API)
      + RunSqlTool + PostgresRunner (PostgreSQL execution)
      + CosineChromaMemory (local ChromaDB with BGE embeddings)
      + RAGSystemPromptBuilder (injects training data into system prompt)
      + TokenTrackingMiddleware (logs token usage per LLM call)
      + UiFeatures (all features enabled — shows SQL, tool args, errors in Web UI)
```

### Configuration Flow

`.env` → `config/settings.py` (Pydantic BaseSettings) → consumed by `agent/core.py`

Key settings: `LLM_*` (cloud model), `PG_*` (database), `EMBEDDING_MODEL` (local vector model), `CHROMA_*` (vector store).

### Training Data Pipeline

**Static injection into system prompt** (not runtime vector retrieval). `agent/system_prompt.py` reads files at startup:

- `training/data/ddl/*.sql` → table schemas
- `training/data/qa_pairs.json` → question→SQL examples (27 pairs)
- `training/data/docs/*.md` → business context

Assembled into ~9600-character system prompt. To add training data, edit these files then restart the server. `uv run main.py train` loads data into ChromaDB for persistent vector memory (separate from the prompt injection).

### Key Custom Classes

| Class | File | Purpose |
|-------|------|---------|
| `CosineChromaMemory` | `agent/core.py` | ChromaDB with `hnsw:space: "cosine"` instead of default L2 |
| `RAGSystemPromptBuilder` | `agent/system_prompt.py` | Injects DDL + QA + docs into system prompt |
| `TokenTrackingMiddleware` | `agent/middleware.py` | Accumulates token counts, prints per-call to console |
| `SimpleUserResolver` | `agent/user_resolver.py` | Resolves CLI/Web/Feishu users |

## Vanna 2.0 API Notes

This project uses **Vanna 2.0.2**, not the 0.x pattern. Key differences:

- **No `vn.train()`** — Use `agent_memory.save_tool_usage()` and `save_text_memory()`
- **No multiple inheritance** — Agent composes LlmService + ToolRegistry + AgentMemory
- **`Agent.send_message()` takes `RequestContext`**, not `User` directly
- **`ToolContext` requires `agent_memory` field** — must pass `agent.agent_memory`
- **`ToolRegistry.register_local_tool(tool, access_groups=[])`** — empty list = all users

The system prompt is built by `SystemPromptBuilder.build_system_prompt(user, tools)`, not by the Agent's memory system.

## UI Feature Flags

`UiFeatures` controls what the Web UI shows. Currently all features are registered with `[]` (all users):

- `UI_FEATURE_SHOW_TOOL_NAMES` — shows "Execute run_sql" task
- `UI_FEATURE_SHOW_TOOL_ARGUMENTS` — shows the SQL in a StatusCard
- `UI_FEATURE_SHOW_TOOL_ERROR` — shows SQL errors
- `UI_FEATURE_SHOW_TOOL_INVOCATION_MESSAGE_IN_CHAT` — inline tool messages

Default Vanna config restricts these to `["admin"]` group only. Our override opens them to everyone.

## Database

PostgreSQL at `192.168.31.137:5432/alpha_db`. 10 tables: `alphas`, `alpha_pnls`, `alpha_tasks`, `alpha_selections`, `alpha_meta_cache`, `wqb_datasets`, `wqb_fields`, `wqb_operators`, `wqb_operators_history`, `research_progress`. All quant/alpha research data.

Query results are saved as CSV in `data/query_results/` (not project root). The `LocalFileSystem(working_directory="data/query_results")` controls this.
