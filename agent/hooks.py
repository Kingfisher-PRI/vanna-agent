"""
Lifecycle hooks — SQL 重试限制。

当 SQL 执行失败时，Vanna Agent 会自动将错误回喂 LLM，LLM 可能重写 SQL 再试。
SQLRetryHook 限制同一工具在同一会话中的最大重试次数（默认 2 次），
防止 LLM 无限循环重试。
"""

from typing import Any, Optional

from vanna.core.lifecycle.base import LifecycleHook
from vanna.core.tool import Tool, ToolContext, ToolResult
from vanna.core.errors import AgentError


class SQLRetryHook(LifecycleHook):
    """限制 SQL 工具的重试次数。"""

    def __init__(self, max_retries: int = 2):
        self.max_retries = max_retries
        # key: (conversation_id, tool_name), value: attempt count
        self._attempts: dict[tuple[str, str], int] = {}

    def _key(self, context: ToolContext, tool: Tool) -> tuple[str, str]:
        return (context.conversation_id, tool.name)

    async def before_tool(self, tool: Tool, context: ToolContext) -> None:
        key = self._key(context, tool)
        self._attempts[key] = self._attempts.get(key, 0) + 1
        if self._attempts[key] > self.max_retries:
            # 重置计数（下次可以重新开始）
            del self._attempts[key]
            raise AgentError(
                f"Tool '{tool.name}' has failed {self.max_retries} times. "
                f"Stopping retry loop."
            )

    async def after_tool(self, result: ToolResult) -> Optional[ToolResult]:
        # 成功时不重置计数（让 before_tool 继续追踪）
        # 只有显式重置才清理（在 after_message 中）
        return None

    async def after_message(self, result: Any) -> None:
        # 消息处理完成后，清理所有计数
        self._attempts.clear()
