"""
System Prompt 构建器 + 动态 RAG 增强器。

- StaticSystemPromptBuilder：静态注入全量 DDL/QA/文档到 system prompt（原有行为）
- DynamicRAGEnhancer：运行时根据用户问题从 ChromaDB 检索 top-k 相关上下文，
  通过 Vanna 的 LlmContextEnhancer 接口注入 system prompt。
"""

import json
import logging
import uuid
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from vanna.core.system_prompt.base import SystemPromptBuilder
from vanna.core.enhancer.base import LlmContextEnhancer
from vanna.core.tool import ToolContext
from vanna.core.user.models import User
from vanna.capabilities.agent_memory import AgentMemory

logger = logging.getLogger(__name__)

TRAINING_DATA_DIR = Path(__file__).parent.parent / "training" / "data"


class StaticSystemPromptBuilder(SystemPromptBuilder):
    """把 DDL、文档、QA 示例直接注入 system prompt 的 prompt builder。"""

    def __init__(self, full: bool = True):
        """
        Args:
            full: True = 全量注入 DDL/QA/文档（原有行为）；
                  False = 只注入角色 + 规则 + 表名清单（配合 DynamicRAGEnhancer 使用）。
        """
        self.full = full
        self._ddl = self._load_ddl()
        self._docs = self._load_docs()
        self._qa_examples = self._load_qa_examples()
        self._table_names = self._extract_table_names()

    def _load_ddl(self) -> str:
        ddl_dir = TRAINING_DATA_DIR / "ddl"
        parts = []
        if ddl_dir.exists():
            for f in sorted(ddl_dir.glob("*.sql")):
                parts.append(f.read_text(encoding="utf-8").strip())
        return "\n\n".join(parts) if parts else ""

    def _load_docs(self) -> str:
        docs_dir = TRAINING_DATA_DIR / "docs"
        parts = []
        if docs_dir.exists():
            for f in sorted(docs_dir.glob("*.md")):
                parts.append(f.read_text(encoding="utf-8").strip())
        return "\n\n".join(parts) if parts else ""

    def _load_qa_examples(self) -> str:
        qa_file = TRAINING_DATA_DIR / "qa_pairs.json"
        if not qa_file.exists():
            return ""
        pairs = json.loads(qa_file.read_text(encoding="utf-8"))
        lines = []
        for p in pairs:
            lines.append(f"- 问题: \"{p['question']}\" → SQL: {p['sql']}")
        return "\n".join(lines)

    def _extract_table_names(self) -> List[str]:
        """从 DDL 中提取表名列表。"""
        import re
        return re.findall(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)", self._ddl, re.IGNORECASE)

    async def build_system_prompt(self, user, tools) -> Optional[str]:
        today = datetime.now().strftime("%Y-%m-%d")
        tool_names = [t.name for t in tools]

        parts = [
            f"你是一个专业的数据分析 AI 助手，帮助用户用自然语言查询 PostgreSQL 数据库。今天是 {today}。",
            "",
            "## 重要规则",
            "- 数据库是 **PostgreSQL**，不要使用 MySQL 语法（如 SHOW TABLES、DESCRIBE）。",
            "- PostgreSQL 查看表结构用：SELECT column_name, data_type FROM information_schema.columns WHERE table_name='表名'",
            "- 优先根据下方提供的表结构和示例 SQL 来生成查询，不要自己猜测。",
            "- 回复使用中文。",
            "- 当查询结果较大时，添加 LIMIT 限制返回行数。",
            "- **一次查询就够了。** run_sql 返回的结果可能被截断（只显示前1000字符），但完整结果已展示给用户。",
            "  不要因为结果被截断就重新执行相同的 SQL。直接根据截断的结果做总结即可。",
            "- 不要多次执行相同或相似的 SQL 查询。",
        ]

        if tool_names:
            parts.append(f"\n可用工具: {', '.join(tool_names)}")

        if self.full:
            # 完整模式：注入所有训练数据到 system prompt
            if self._ddl:
                parts.append("\n## 数据库表结构 (DDL)")
                parts.append("```sql")
                parts.append(self._ddl)
                parts.append("```")

            if self._docs:
                parts.append("\n## 业务背景知识")
                parts.append(self._docs)

            if self._qa_examples:
                parts.append("\n## 常见问题 → SQL 示例")
                parts.append("当用户问题与以下示例相似时，优先参考对应的 SQL：")
                parts.append(self._qa_examples)
        else:
            # 精简模式：只注入表名清单
            if self._table_names:
                parts.append(f"\n## 可用数据表（共 {len(self._table_names)} 张）")
                parts.append(", ".join(self._table_names))
                parts.append("表结构和示例 SQL 将根据你的问题动态检索。")

        return "\n".join(parts)


# 保留旧名称作为别名，兼容已有代码
RAGSystemPromptBuilder = StaticSystemPromptBuilder


class DynamicRAGEnhancer(LlmContextEnhancer):
    """运行时根据用户问题从 ChromaDB 检索相关上下文，注入 system prompt。"""

    def __init__(
        self,
        agent_memory: AgentMemory,
        text_top_k: int = 5,
        qa_top_k: int = 5,
        similarity_threshold: float = 0.3,
    ):
        """
        Args:
            agent_memory: ChromaDB 记忆实例
            text_top_k: 检索 DDL/文档的最大条数
            qa_top_k: 检索 QA 示例的最大条数
            similarity_threshold: 最低相似度阈值（BGE-base-zh 较小，设低一点以召回更多）
        """
        self.agent_memory = agent_memory
        self.text_top_k = text_top_k
        self.qa_top_k = qa_top_k
        self.similarity_threshold = similarity_threshold

    async def enhance_system_prompt(
        self, system_prompt: str, user_message: str, user: User
    ) -> str:
        """根据用户问题检索相关上下文，追加到 system prompt。"""
        if not self.agent_memory:
            return system_prompt

        try:
            # 创建临时 ToolContext 用于检索
            context = ToolContext(
                user=user,
                conversation_id="rag_retrieval",
                request_id=str(uuid.uuid4()),
                agent_memory=self.agent_memory,
            )

            sections = []

            # ---- 检索 DDL + 文档（text memories）----
            text_results = await self.agent_memory.search_text_memories(
                query=user_message,
                context=context,
                limit=self.text_top_k,
                similarity_threshold=self.similarity_threshold,
            )
            if text_results:
                text_section = "\n## 检索到的相关上下文（表结构 / 文档）\n"
                for result in text_results:
                    content = result.memory.content
                    text_section += f"\n---\n{content}\n"
                sections.append(text_section)
                logger.info(f"[RAG] Retrieved {len(text_results)} text memories for: {user_message[:50]}")

            # ---- 检索 QA 示例（tool usage memories）----
            qa_results = await self.agent_memory.search_similar_usage(
                question=user_message,
                context=context,
                limit=self.qa_top_k,
                similarity_threshold=self.similarity_threshold,
                tool_name_filter="run_sql",
            )
            if qa_results:
                qa_section = "\n## 检索到的相似 QA 示例\n"
                qa_section += "当用户问题与以下示例相似时，优先参考对应的 SQL：\n"
                for result in qa_results:
                    memory = result.memory
                    sql = memory.args.get("sql", "")
                    qa_section += f"- 问题: \"{memory.question}\" → SQL: {sql}\n"
                sections.append(qa_section)
                logger.info(f"[RAG] Retrieved {len(qa_results)} QA examples for: {user_message[:50]}")

            if not sections:
                logger.info(f"[RAG] No relevant context found for: {user_message[:50]}")
                return system_prompt

            return system_prompt + "\n".join(sections)

        except Exception as e:
            logger.warning(f"[RAG] Failed to enhance system prompt: {e}")
            return system_prompt

    async def enhance_user_messages(
        self, messages: list, user: User
    ) -> list:
        return messages
