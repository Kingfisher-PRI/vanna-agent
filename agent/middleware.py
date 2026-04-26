"""
Token 统计 middleware — 在每次 LLM 调用后记录 token 消耗。

通过 instance 属性累计，供外部读取。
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
