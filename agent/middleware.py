"""
LLM Middleware — Token 统计、精简总结 Prompt、模型分层。

- TokenTrackingMiddleware: 累计 token 使用量
- SlimSummaryMiddleware: 二次调用（总结阶段）用精简 prompt
- ModelSwitchingMiddleware: SQL 生成和结果总结用不同模型
"""

from vanna.core.middleware.base import LlmMiddleware


class TokenTrackingMiddleware(LlmMiddleware):
    """追踪每次 LLM 调用的 token 使用量（累计）。"""

    def __init__(self):
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.total_tokens = 0
        self.llm_calls = 0

    def reset(self):
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.total_tokens = 0
        self.llm_calls = 0

    async def after_llm_response(self, request, response):
        if response.usage:
            self.prompt_tokens += response.usage.get("prompt_tokens", 0)
            self.completion_tokens += response.usage.get("completion_tokens", 0)
            self.total_tokens += response.usage.get("total_tokens", 0)
            self.llm_calls += 1

            print(
                f"[Token] LLM call #{self.llm_calls}: "
                f"prompt={response.usage.get('prompt_tokens', 0)}, "
                f"completion={response.usage.get('completion_tokens', 0)}, "
                f"total={response.usage.get('total_tokens', 0)} | "
                f"Cumulative: prompt={self.prompt_tokens}, "
                f"completion={self.completion_tokens}, "
                f"total={self.total_tokens}"
            )

        return response


class SlimSummaryMiddleware(LlmMiddleware):
    """二次 LLM 调用（结果总结阶段）时，替换为精简 prompt 以节省 token。"""

    SLIM_PROMPT = (
        "你是一个数据分析助手。请用中文简洁总结 SQL 查询结果，突出关键发现。"
        "不要重复原始数据。使用 markdown 格式。"
    )

    async def before_llm_request(self, request):
        # 检查 messages 中是否有 tool 角色消息（说明 SQL 已执行完，这是总结阶段）
        has_tool_results = any(
            msg.role == "tool" for msg in request.messages
        )
        if has_tool_results:
            request.system_prompt = self.SLIM_PROMPT
        return request


class ModelSwitchingMiddleware(LlmMiddleware):
    """SQL 生成和结果总结用不同模型。

    通过在请求前切换 LlmService 的 model 属性实现。
    Agent 单线程处理消息，不存在并发安全问题。
    """

    def __init__(self, llm_service, summary_model: str):
        self._llm_service = llm_service
        self._sql_model = llm_service.model
        self._summary_model = summary_model

    async def before_llm_request(self, request):
        has_tool_results = any(
            msg.role == "tool" for msg in request.messages
        )
        if has_tool_results:
            self._llm_service.model = self._summary_model
        else:
            self._llm_service.model = self._sql_model
        return request
