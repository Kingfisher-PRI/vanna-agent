"""
Langfuse 可观测性集成 — 通过 Vanna 的 ObservabilityProvider 接口记录 trace。

用法：
  在 .env 中设置 LANGFUSE_ENABLED=true 和相关 key，
  agent/core.py 会自动创建 LangfuseProvider 并注入 Agent。
"""

import logging
from typing import Any, Dict, Optional

from vanna.core.observability.base import ObservabilityProvider
from vanna.core.observability.models import Span, Metric

logger = logging.getLogger(__name__)


class LangfuseProvider(ObservabilityProvider):
    """Vanna ObservabilityProvider 的 Langfuse 实现。"""

    def __init__(
        self,
        public_key: str,
        secret_key: str,
        host: str = "https://cloud.langfuse.com",
    ):
        try:
            from langfuse import Langfuse
        except ImportError:
            raise ImportError(
                "langfuse package is required. Install with: uv add langfuse"
            )

        self._client = Langfuse(
            public_key=public_key,
            secret_key=secret_key,
            host=host,
        )
        # 映射 Vanna span name → Langfuse trace/span 对象
        self._traces: Dict[str, Any] = {}
        self._spans: Dict[str, Any] = {}
        logger.info(f"[Langfuse] Initialized with host={host}")

    async def create_span(
        self, name: str, attributes: Optional[Dict[str, Any]] = None
    ) -> Span:
        span = Span(name=name, attributes=attributes or {})
        span_id = id(span)

        # 检查是否有 parent
        parent_id = attributes.get("parent_id") if attributes else None

        if parent_id is None or parent_id not in self._spans:
            # 顶层 span → 创建 Langfuse Trace
            trace = self._client.trace(
                name=name,
                metadata=attributes,
            )
            self._traces[span_id] = trace
            self._spans[span_id] = trace
            logger.debug(f"[Langfuse] Created trace: {name}")
        else:
            # 子 span → 在 parent trace 下创建 span
            parent_span = self._spans[parent_id]
            langfuse_span = parent_span.span(
                name=name,
                metadata=attributes,
            )
            self._spans[span_id] = langfuse_span
            # 同时记录到 traces dict 以支持嵌套
            self._traces[span_id] = self._traces.get(parent_id, parent_span)
            logger.debug(f"[Langfuse] Created span: {name} (parent: {parent_id})")

        return span

    async def end_span(self, span: Span) -> None:
        span.end()
        span_id = id(span)

        if span_id in self._spans:
            langfuse_obj = self._spans[span_id]
            try:
                langfuse_obj.end()
            except Exception as e:
                logger.warning(f"[Langfuse] Failed to end span: {e}")
            finally:
                del self._spans[span_id]
                self._traces.pop(span_id, None)

    async def record_metric(
        self,
        name: str,
        value: float,
        unit: str = "",
        tags: Optional[Dict[str, str]] = None,
    ) -> None:
        # Langfuse 没有独立的 metric API，通过 event 记录
        try:
            self._client.event(
                name=name,
                metadata={"value": value, "unit": unit, "tags": tags or {}},
            )
        except Exception as e:
            logger.warning(f"[Langfuse] Failed to record metric: {e}")
