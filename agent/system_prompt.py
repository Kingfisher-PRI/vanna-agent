"""
自定义 SystemPromptBuilder — 把 DDL + 业务文档 + 训练数据注入 system prompt。

这是解决"训练数据没被用上"的核心。
"""

from pathlib import Path
from datetime import datetime
from typing import List, Optional

from vanna.core.system_prompt.base import SystemPromptBuilder

TRAINING_DATA_DIR = Path(__file__).parent.parent / "training" / "data"


class RAGSystemPromptBuilder(SystemPromptBuilder):
    """把 DDL、文档、QA 示例直接注入 system prompt 的 prompt builder。"""

    def __init__(self):
        self._ddl = self._load_ddl()
        self._docs = self._load_docs()
        self._qa_examples = self._load_qa_examples()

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
        import json

        qa_file = TRAINING_DATA_DIR / "qa_pairs.json"
        if not qa_file.exists():
            return ""
        pairs = json.loads(qa_file.read_text(encoding="utf-8"))
        lines = []
        for p in pairs:
            lines.append(f"- 问题: \"{p['question']}\" → SQL: {p['sql']}")
        return "\n".join(lines)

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

        # 注入 DDL
        if self._ddl:
            parts.append("\n## 数据库表结构 (DDL)")
            parts.append("```sql")
            parts.append(self._ddl)
            parts.append("```")

        # 注入业务文档
        if self._docs:
            parts.append("\n## 业务背景知识")
            parts.append(self._docs)

        # 注入 QA 示例
        if self._qa_examples:
            parts.append("\n## 常见问题 → SQL 示例")
            parts.append("当用户问题与以下示例相似时，优先参考对应的 SQL：")
            parts.append(self._qa_examples)

        return "\n".join(parts)
