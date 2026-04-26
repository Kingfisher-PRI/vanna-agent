"""
Vanna Agent 核心模块 — 本地 BGE 向量 + 云端 LLM。

架构：
- 向量记忆：ChromaDB + BAAI/bge-base-zh-v1.5（本地 MPS 加速，数据不出本机）
- 大语言模型：OpenAI 兼容 API（云端，可配 base_url/api_key/model）
- SQL 执行：PostgresRunner（直连数据库）
"""

from vanna.core.agent.agent import Agent
from vanna.core.agent.config import AgentConfig, UiFeatures, UiFeature
from vanna.core.registry import ToolRegistry
from vanna.core.user.request_context import RequestContext
from vanna.integrations.openai import OpenAILlmService
from vanna.integrations.chromadb import (
    ChromaAgentMemory,
    create_sentence_transformer_embedding_function,
)
from vanna.integrations.chromadb.agent_memory import NotFoundError
from vanna.integrations.local.file_system_conversation_store import (
    FileSystemConversationStore,
)
from vanna.integrations.local import LocalFileSystem

from agent.user_resolver import SimpleUserResolver
from agent.system_prompt import StaticSystemPromptBuilder, DynamicRAGEnhancer
from agent.middleware import TokenTrackingMiddleware, SlimSummaryMiddleware, ModelSwitchingMiddleware
from agent.sql_tool import SmartRunSqlTool
from agent.sql_runner import SafePostgresRunner
from agent.hooks import SQLRetryHook
from config.settings import get_settings

# 本地向量模型配置（从 .env 读取，有默认值）
EMBEDDING_MODEL_DEFAULT = "BAAI/bge-base-zh-v1.5"
CHROMA_PERSIST_DIR_DEFAULT = "data/chroma"
CHROMA_COLLECTION_DEFAULT = "vanna_agent_memory"


class CosineChromaMemory(ChromaAgentMemory):
    """ChromaDB 记忆，使用余弦相似度（比默认 L2 距离更适合语义检索）。"""

    def _get_collection(self):
        if self._collection is None:
            client = self._get_client()
            try:
                self._collection = client.get_collection(name=self.collection_name)
            except NotFoundError:
                ef = self._get_embedding_function()
                self._collection = client.create_collection(
                    name=self.collection_name,
                    embedding_function=ef,
                    metadata={
                        "hnsw:space": "cosine",
                        "description": "Tool usage memories (cosine similarity)",
                    },
                )
        return self._collection


def _create_embedding_fn(model_name: str):
    """创建本地 BGE embedding function，自动检测 Mac MPS / CUDA / CPU。"""
    print(f"Loading embedding model: {model_name}")
    ef = create_sentence_transformer_embedding_function(
        model_name=model_name,
        device=None,  # 自动检测：M4 用 mps，NVIDIA 用 cuda，其他用 cpu
    )
    print("Embedding model ready.")
    return ef


def create_agent() -> Agent:
    """创建并配置 Vanna Agent（本地向量 + 云端 LLM）。"""
    settings = get_settings()

    embedding_model = settings.embedding_model
    chroma_dir = settings.chroma_persist_dir
    chroma_coll = settings.chroma_collection

    # ---- 云端 LLM（OpenAI 兼容接口）----
    llm = OpenAILlmService(
        model=settings.llm_model,
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
    )

    # ---- PostgreSQL（安全：超时 + 只读账号推荐）----
    pg_runner = SafePostgresRunner(
        query_timeout_ms=settings.sql_query_timeout_ms,
        host=settings.pg_host,
        port=settings.pg_port,
        database=settings.pg_database,
        user=settings.pg_user,
        password=settings.pg_password,
    )

    # ---- 工具注册 ----
    fs = LocalFileSystem(working_directory="data/query_results")
    registry = ToolRegistry()
    registry.register_local_tool(
        SmartRunSqlTool(
            sql_runner=pg_runner, file_system=fs, max_limit=settings.sql_max_limit,
        ),
        access_groups=[],
    )

    # ---- 本地向量记忆（ChromaDB + BGE，余弦相似度）----
    memory = CosineChromaMemory(
        persist_directory=chroma_dir,
        collection_name=chroma_coll,
        embedding_function=_create_embedding_fn(embedding_model),
    )

    # ---- 对话持久化 ----
    conversation_store = FileSystemConversationStore(base_dir="data/conversations")

    # ---- UI 功能：让所有用户都能看到执行的 SQL ----
    ui_features = UiFeatures()
    ui_features.register_feature(UiFeature.UI_FEATURE_SHOW_TOOL_NAMES, [])
    ui_features.register_feature(UiFeature.UI_FEATURE_SHOW_TOOL_ARGUMENTS, [])
    ui_features.register_feature(UiFeature.UI_FEATURE_SHOW_TOOL_ERROR, [])
    ui_features.register_feature(
        UiFeature.UI_FEATURE_SHOW_TOOL_INVOCATION_MESSAGE_IN_CHAT, []
    )
    ui_features.register_feature(UiFeature.UI_FEATURE_SHOW_MEMORY_DETAILED_RESULTS, [])

    # ---- RAG 模式选择 ----
    if settings.rag_mode == "dynamic":
        # 动态模式：system prompt 只含角色+规则+表名清单，运行时从 ChromaDB 检索
        sp_builder = StaticSystemPromptBuilder(full=False)
        context_enhancer = DynamicRAGEnhancer(agent_memory=memory)
        print("[Config] RAG mode: dynamic — context retrieved from ChromaDB per query")
    else:
        # 静态模式：全量注入（原有行为）
        sp_builder = StaticSystemPromptBuilder(full=True)
        context_enhancer = None
        print("[Config] RAG mode: static — all training data in system prompt")

    # ---- 组装 Agent ----
    middlewares = [TokenTrackingMiddleware(), SlimSummaryMiddleware()]
    if settings.llm_summary_model and settings.llm_summary_model != settings.llm_model:
        middlewares.append(ModelSwitchingMiddleware(llm, settings.llm_summary_model))

    # Langfuse 可观测性（可选）
    obs_provider = None
    if settings.langfuse_enabled and settings.langfuse_public_key:
        from agent.observability import LangfuseProvider
        obs_provider = LangfuseProvider(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key,
            host=settings.langfuse_host,
        )
        print("[Config] Langfuse observability: enabled")
    else:
        print("[Config] Langfuse observability: disabled")

    return Agent(
        llm_service=llm,
        tool_registry=registry,
        user_resolver=SimpleUserResolver(),
        agent_memory=memory,
        conversation_store=conversation_store,
        system_prompt_builder=sp_builder,
        llm_context_enhancer=context_enhancer,
        llm_middlewares=middlewares,
        lifecycle_hooks=[SQLRetryHook(max_retries=2)],
        observability_provider=obs_provider,
        config=AgentConfig(
            stream_responses=False,
            max_tool_iterations=10,
            ui_features=ui_features,
        ),
    )


def make_request_context(**metadata) -> RequestContext:
    """创建 CLI 用的 RequestContext。"""
    return RequestContext(metadata=metadata)
