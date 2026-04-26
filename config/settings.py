from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # LLM (OpenAI-compatible API)
    llm_api_key: str = ""
    llm_base_url: str = "https://open.bigmodel.cn/api/paas/v4"
    llm_model: str = "glm-4"

    # PostgreSQL
    pg_host: str = "localhost"
    pg_port: int = 5432
    pg_database: str = "alpha_db"
    pg_user: str = "postgres"
    pg_password: str = ""

    # Embedding model (local)
    embedding_model: str = "BAAI/bge-base-zh-v1.5"
    chroma_persist_dir: str = "data/chroma"
    chroma_collection: str = "vanna_agent_memory"

    # SQL 安全
    sql_query_timeout_ms: int = 30000
    sql_max_limit: int = 1000

    # RAG 模式
    rag_mode: str = "static"  # "static" | "dynamic"

    # 模型分层
    llm_summary_model: str = "glm-4.5-air"

    # Langfuse 可观测性
    langfuse_enabled: bool = False
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "https://cloud.langfuse.com"

    # Web server
    web_host: str = "0.0.0.0"
    web_port: int = 8000

    # Feishu bot (optional)
    feishu_app_id: str = ""
    feishu_app_secret: str = ""
    feishu_verification_token: str = ""
    feishu_encrypt_key: str = ""

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8", "extra": "ignore"}


def get_settings() -> Settings:
    return Settings()
