# Vanna Agent — 中文 Text-to-SQL 数据查询助手

基于 Vanna 2.0 架构，本地 BGE 向量 + 云端 LLM，连接 PostgreSQL 实现自然语言查数据。

## 数据流转全景

```mermaid
flowchart TB
    subgraph 用户
        Q["'sharpe最高的alpha'"]
    end

    subgraph "① 构造上下文 (RAGSystemPromptBuilder)"
        DDL["DDL 表结构\n(training/data/ddl/)"]
        QA["27个 QA 示例\n(training/data/qa_pairs.json)"]
        DOC["业务文档\n(training/data/docs/)"]
        SP["System Prompt\n= 角色设定 + DDL + QA示例 + 文档\n(~9600字符)"]
        DDL & QA & DOC --> SP
    end

    subgraph "② 云端 LLM 推理 (glm-4.5-air)"
        LLM_IN["输入\n├─ system: System Prompt\n└─ user: 'sharpe最高的alpha'"]
        LLM_OUT["输出: tool_call\nrun_sql(sql='SELECT id, name, sharpe\nFROM alphas ORDER BY sharpe DESC LIMIT 10')"]
        LLM_IN -->|"OpenAI 兼容 API\nbase_url + api_key"| LLM_OUT
    end

    subgraph "③ SQL 执行 (PostgresRunner)"
        SQL["SQL → PostgreSQL\n192.168.31.137:5432/alpha_db"]
        CSV["查询结果 CSV\n+ DataFrame"]
        SQL --> CSV
    end

    subgraph "④ 结果解读 (LLM 二次调用)"
        LLM2_IN["输入\n├─ system: System Prompt\n├─ user: 原始问题\n├─ assistant: tool_call\n└─ tool: 查询结果"]
        LLM2_OUT["中文总结\n'以下是夏普比率最高的\n10个Alpha策略...'"]
        LLM2_IN --> LLM2_OUT
    end

    subgraph "⑤ 本地向量记忆 (可选·未启用)"
        BGE["BAAI/bge-base-zh-v1.5\n本地 MPS 加速"]
        CHROMA["ChromaDB\n余弦相似度检索"]
        BGE -->|"768维 embedding"| CHROMA
    end

    Q --> SP
    SP --> LLM_IN
    LLM_OUT --> SQL
    CSV --> LLM2_IN
    LLM2_OUT -->|"最终回复"| Q

    style Q fill:#e1f5fe
    style SP fill:#fff3e0
    style LLM_OUT fill:#e8f5e9
    style CSV fill:#e8f5e9
    style LLM2_OUT fill:#e1f5fe
    style BGE fill:#f3e5f5
    style CHROMA fill:#f3e5f5
```

## 各步骤详解

### ① System Prompt 构造 — 训练数据注入

启动时 `RAGSystemPromptBuilder` 从 `training/data/` 读取所有训练数据，拼接成 system prompt：

| 来源 | 文件 | 内容 | 作用 |
|------|------|------|------|
| DDL | `ddl/alpha_db.sql` | 10张表的建表语句 | 让 LLM 知道有哪些表、哪些列 |
| QA对 | `qa_pairs.json` | 27个中文问题→SQL映射 | LLM 遇到相似问题直接参考 |
| 文档 | `docs/business_context.md` | 业务概念、表关系 | 理解指标含义（sharpe、fitness等） |

**这一步是效果的关键** — 没有这些信息，LLM 会先用 `SHOW TABLES`、`DESCRIBE` 盲猜表结构。

### ② LLM 生成 SQL

将 system prompt + 用户问题发给云端 LLM，LLM 返回 `tool_call`（要执行的 SQL）。

### ③ 执行 SQL

`PostgresRunner` 直连 PostgreSQL 执行 SQL，结果保存为 CSV + 返回 DataFrame。

### ④ LLM 解读结果

将查询结果作为 tool response 回传给 LLM，LLM 生成中文总结。

### ⑤ 向量记忆（当前状态）

BGE 模型 + ChromaDB 已部署，训练数据已持久化。但当前 system prompt 是静态注入，**向量检索尚未接入 Agent 运行时流程**。后续可启用 `DefaultLlmContextEnhancer`，在每次查询前自动从 ChromaDB 检索相似的 QA 示例，动态补充到 prompt 中。

## 能看到中间过程吗？

**Web UI 中可以看到：**
- Step 1：生成的 SQL + 查询结果（原始数据表格）
- Step 2：LLM 的中文解读总结

**如果要看完整的请求/响应细节**（system prompt、tool call 参数、API 往返），设置环境变量：

```bash
# 在 .env 中添加
VANNA_LOG_LEVEL=DEBUG
```

或在启动时：

```bash
VANNA_LOG_LEVEL=DEBUG uv run main.py web
```

## 快速开始

```bash
# 1. 配置 .env（LLM密钥、数据库连接等）
cp .env.example .env
# 编辑 .env 填入真实配置

# 2. 训练（首次或更新训练数据后）
uv run main.py train

# 3. 启动
uv run main.py cli    # 命令行模式
uv run main.py web    # Web UI → http://localhost:8000
uv run main.py feishu # 飞书机器人
```

## 项目结构

```
vanna_agent/
├── main.py                  # 入口
├── .env                     # 所有配置
├── config/settings.py       # Pydantic Settings
├── agent/
│   ├── core.py              # Agent 组装（LLM + DB + ChromaDB）
│   ├── system_prompt.py     # 自定义 prompt builder（注入训练数据）
│   └── user_resolver.py     # 用户解析
├── cli/app.py               # CLI 交互
├── web/app.py               # FastAPI Web UI
├── feishu/bot.py             # 飞书机器人
├── training/
│   ├── train.py             # 训练脚本
│   └── data/                # 训练数据（DDL/QA/文档）
│       ├── ddl/
│       ├── qa_pairs.json
│       └── docs/
└── data/                    # 运行时数据（gitignore）
    ├── chroma/               # ChromaDB 向量索引
    ├── conversations/        # 对话历史
    └── query_results/        # SQL 查询结果 CSV
```
