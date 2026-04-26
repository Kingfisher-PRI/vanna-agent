# Vanna Agent — 中文 Text-to-SQL 数据查询助手

基于 Vanna 2.0 架构，本地 BGE 向量 + 云端 LLM，连接 PostgreSQL 实现自然语言查数据。

## 快速开始

```bash
# 1. 安装依赖
uv sync

# 2. 配置 .env
cp .env.example .env
# 编辑 .env，至少填入 LLM_API_KEY 和数据库连接信息

# 3. 加载训练数据到 ChromaDB（首次或更新训练数据后必须执行）
uv run main.py train

# 4. 启动
uv run main.py chainlit  # Chainlit Web UI（推荐）→ http://localhost:8000
uv run main.py cli       # 命令行交互模式
uv run main.py web       # 原生 FastAPI Web UI
uv run main.py feishu    # 飞书机器人
uv run main.py eval      # 跑评估集，测试准确率
```

## Chainlit Web UI

推荐使用 `chainlit` 模式，提供 ChatGPT 级别的对话体验：

- **对话历史持久化** — 所有对话自动保存到 SQLite，刷新页面、重启服务后均可查看和继续
- **表格展示** — SQL 查询结果以内联表格展示，支持排序、搜索、分页
- **CSV 导出** — 每次查询结果附带 CSV 下载按钮，Excel 兼容编码
- **SQL 可见** — 每次查询展示生成的 SQL 代码块
- **用户认证** — 登录后对话按用户隔离

首次启动需要登录，默认账号 `admin` / `admin`（可在 `chainlit_app.py` 中修改）。

## 配置说明

所有配置在 `.env` 文件中，主要分几组：

### LLM 配置

```bash
LLM_API_KEY=           # 必填，LLM API 密钥
LLM_BASE_URL=          # OpenAI 兼容 API 地址
LLM_MODEL=glm-4.5-air  # SQL 生成用的模型
LLM_SUMMARY_MODEL=     # 结果总结用的模型（留空或与 LLM_MODEL 相同则不分层）
```

### 数据库

```bash
PG_HOST=     # PostgreSQL 地址
PG_PORT=5432
PG_DATABASE=alpha_db
PG_USER=
PG_PASSWORD=
```

建议为 Agent 创建只读账号（只授权 SELECT），避免误操作。

### RAG 模式

```bash
RAG_MODE=static   # static | dynamic
```

| 模式 | 说明 |
|------|------|
| `static` | 全量 DDL/QA/文档塞入 system prompt（~9600字符），简单稳定 |
| `dynamic` | system prompt 只含角色+规则+表名清单，运行时从 ChromaDB 检索相关上下文 |

启用 `dynamic` 前必须先执行 `uv run main.py train` 加载数据到 ChromaDB。动态模式 token 成本更低，QA 库可以扩展到几百条不爆。

### SQL 安全

```bash
SQL_QUERY_TIMEOUT_MS=30000   # 查询超时（毫秒），超时自动中断
SQL_MAX_LIMIT=1000           # 无 LIMIT 的查询自动追加此上限
```

Agent 只允许执行单条 SELECT 查询，DROP/INSERT/UPDATE/DELETE/多语句全部被拦截。

### Chainlit 认证

```bash
CHAINLIT_AUTH_SECRET=       # JWT 签名密钥（已预置，可自行更换）
```

更换方法：运行 `uv run python3 -c "import secrets; print(secrets.token_urlsafe(32))"` 生成新密钥。

### Langfuse 可观测性（可选）

```bash
LANGFUSE_ENABLED=false
LANGFUSE_PUBLIC_KEY=
LANGFUSE_SECRET_KEY=
LANGFUSE_HOST=https://cloud.langfuse.com
```

开启后每次查询的完整链路（用户问题→检索上下文→生成 SQL→执行结果→总结）都会上报 Langfuse。

## 数据流转全景

```mermaid
flowchart TB
    subgraph 用户
        Q["'sharpe最高的alpha'"]
    end

    subgraph "① 构造上下文"
        DDL["DDL 表结构"]
        QA["QA 示例"]
        DOC["业务文档"]
        SP["System Prompt\n角色 + 规则 + 表名清单"]
        SP_STATIC["System Prompt\n角色 + 规则 + 全量上下文\n(~9600字符)"]
    end

    subgraph "② 云端 LLM 生成 SQL"
        LLM_IN["输入\n├─ system: Prompt\n└─ user: 问题"]
        LLM_OUT["输出: tool_call\nrun_sql(sql='SELECT ...')"]
    end

    subgraph "③ SQL 安全执行"
        VALID["sqlglot 校验\n只允许单条 SELECT"]
        LIMIT["自动追加 LIMIT"]
        TIMEOUT["statement_timeout\n30s 超时"]
        SQL["PostgreSQL 执行"]
        TRUNC["智能截断\n≤50行完整 / >50行摘要"]
        VALID --> LIMIT --> TIMEOUT --> SQL --> TRUNC
    end

    subgraph "④ LLM 解读结果"
        LLM2_IN["输入\n├─ system: 精简 prompt\n└─ tool: 查询结果"]
        LLM2_OUT["中文总结"]
        LLM2_IN --> LLM2_OUT
    end

    subgraph "⑤ 动态 RAG（RAG_MODE=dynamic 时）"
        BGE["BGE embedding"]
        CHROMA["ChromaDB\n余弦相似度检索"]
        RETRIEVE["检索 top-k 上下文\n→ 注入 system prompt"]
        BGE --> CHROMA --> RETRIEVE
    end

    Q --> SP
    SP --> LLM_IN
    RETRIEVE -.->|"dynamic 模式\n追加到 prompt"| SP
    LLM_IN -->|"OpenAI API"| LLM_OUT
    LLM_OUT --> SQL
    TRUNC --> LLM2_IN
    LLM2_OUT -->|"最终回复"| Q

    style Q fill:#e1f5fe
    style SP fill:#fff3e0
    style RETRIEVE fill:#f3e5f5
    style LLM2_OUT fill:#e1f5fe
    style VALID fill:#fce4ec
```

## 各步骤详解

### ① System Prompt 构造

`StaticSystemPromptBuilder` 从 `training/data/` 读取训练数据：

| 来源 | 文件 | 内容 | 作用 |
|------|------|------|------|
| DDL | `ddl/alpha_db.sql` | 10张表的建表语句 | 让 LLM 知道有哪些表、哪些列 |
| QA对 | `qa_pairs.json` | 35个中文问题→SQL映射 | LLM 遇到相似问题直接参考 |
| 文档 | `docs/business_context.md` | 业务概念、表关系 | 理解指标含义（sharpe、fitness等） |

**static 模式**：启动时全量拼接进 system prompt。
**dynamic 模式**：只保留角色+规则+表名清单（~200字符），运行时由 `DynamicRAGEnhancer` 根据用户问题从 ChromaDB 检索 top-k 相关上下文动态注入。

### ② LLM 生成 SQL

将 system prompt + 用户问题发给云端 LLM，LLM 返回 `tool_call`（要执行的 SQL）。

### ③ SQL 安全执行

SQL 不会直接丢给数据库，经过三重护栏：
1. **sqlglot 解析校验**：只允许单条 SELECT，拒绝 DROP/INSERT/多语句/注释注入
2. **自动 LIMIT**：检测到无 LIMIT 的查询自动追加 `LIMIT 1000`
3. **超时保护**：每次查询设置 `statement_timeout`（默认 30s），长查询自动中断

### ④ 结果截断 + LLM 解读

查询结果根据行数智能截断：
- ≤50行：完整发送给 LLM
- \>50行：前20行 + 后5行 + `df.describe()` 统计摘要

完整 CSV 始终保存到 `data/query_results/`，Chainlit UI 提供一键下载。

LLM 二次调用时使用精简 prompt（~200字），不再重复注入 DDL/QA/文档，节省 token。

### ⑤ 动态 RAG 检索

当 `RAG_MODE=dynamic` 时，每次用户提问前，`DynamicRAGEnhancer` 会：
1. 用 BGE 将问题向量化
2. 从 ChromaDB 检索 top-5 相关 DDL/文档 + top-5 相似 QA 示例
3. 拼接到 system prompt 末尾

这样 token 成本大幅降低，QA 库扩展到几百条也不会撑爆 prompt。

## 训练数据管理

```bash
# 全量加载训练数据到 ChromaDB（每次都重新写入）
uv run main.py train
```

训练数据文件：
- `training/data/ddl/alpha_db.sql` — 表结构
- `training/data/qa_pairs.json` — 问题→SQL 映射
- `training/data/docs/business_context.md` — 业务背景

修改训练数据后：
- `static` 模式：重启服务即可
- `dynamic` 模式：需要重新执行 `uv run main.py train`

## 评估

```bash
uv run main.py eval
```

跑 `eval_data.json` 中 7 条覆盖不同复杂度的测试用例，输出准确率和失败详情。结果保存到 `data/eval_results.json`。

## 错误自修复

当 SQL 执行失败时，Agent 自动将错误信息（含原始 SQL 和修复提示）回喂 LLM，让 LLM 重写 SQL 重试，最多 2 次。大多数语法错误、字段名错误可以自动修复。

## 项目结构

```
vanna_agent/
├── main.py                  # 入口（cli/web/chainlit/feishu/train/eval）
├── chainlit_app.py          # Chainlit Web UI 适配层
├── .env                     # 所有配置
├── config/settings.py       # Pydantic Settings
├── agent/
│   ├── core.py              # Agent 组装（LLM + DB + RAG + 安全 + 中间件）
│   ├── system_prompt.py     # Prompt 构建器 + 动态 RAG 增强器
│   ├── sql_tool.py          # SQL 工具（校验 + 截断 + 错误处理）
│   ├── sql_runner.py        # 安全 PostgreSQL Runner（超时保护）
│   ├── middleware.py         # Token 统计 / 精简 Prompt / 模型分层
│   ├── hooks.py              # SQL 重试限制
│   ├── observability.py      # Langfuse 可观测性集成
│   └── user_resolver.py      # 用户解析
├── cli/app.py               # CLI 交互
├── web/app.py               # 原生 FastAPI Web UI
├── feishu/bot.py             # 飞书机器人
├── eval.py                   # 评估脚本
├── eval_data.json            # 评估测试用例
├── training/
│   ├── train.py             # 训练数据加载脚本
│   └── data/                # 训练数据（DDL/QA/文档）
│       ├── ddl/
│       ├── qa_pairs.json
│       └── docs/
├── public/files/             # Chainlit 文件下载目录
└── data/                    # 运行时数据（gitignore）
    ├── chainlit.db           # Chainlit 对话持久化（SQLite）
    ├── chroma/               # ChromaDB 向量索引
    ├── conversations/        # 对话历史
    ├── query_results/        # SQL 查询结果 CSV
    └── eval_results.json     # 评估结果
```
