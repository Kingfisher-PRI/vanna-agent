"""
Chainlit Web UI — 把 Vanna Agent 的 UiComponent 流翻译为 Chainlit UI 元素。

启动方式: uv run main.py chainlit
"""

import os
import uuid
from typing import Any, Dict, Union

import chainlit as cl
import pandas as pd

from agent.core import create_agent, make_request_context
from vanna.components import (
    UiComponent,
    DataFrameComponent,
    NotificationComponent,
    RichTextComponent,
    StatusCardComponent,
)

# 模块级单例，避免每次聊天重新加载 embedding 模型
_agent = None


def _get_agent():
    global _agent
    if _agent is None:
        _agent = create_agent()
    return _agent


# ---- 本地文件 Storage Client（让 cl.File 元素持久化）----

class LocalStorageClient:
    """最简本地文件存储，保存到 public/files/ 供 Chainlit 前端下载。"""

    def __init__(self, base_dir: str = "public/files"):
        self.base_dir = base_dir
        os.makedirs(base_dir, exist_ok=True)

    async def upload_file(
        self,
        object_key: str,
        data: Union[bytes, str],
        mime: str = "application/octet-stream",
        overwrite: bool = True,
        content_disposition: str | None = None,
    ) -> Dict[str, Any]:
        path = os.path.join(self.base_dir, object_key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if isinstance(data, str):
            data = data.encode("utf-8")
        with open(path, "wb") as f:
            f.write(data)
        return {"object_key": object_key, "size": len(data)}

    async def delete_file(self, object_key: str) -> bool:
        path = os.path.join(self.base_dir, object_key)
        if os.path.exists(path):
            os.remove(path)
            return True
        return False

    async def get_read_url(self, object_key: str) -> str:
        return f"/public/files/{object_key}"

    async def close(self) -> None:
        pass


# ---- 数据持久化：SQLite + 本地文件存储 ----

_SQLITE_DDL = """
CREATE TABLE IF NOT EXISTS users (
    "id" TEXT PRIMARY KEY,
    "identifier" TEXT NOT NULL UNIQUE,
    "metadata" TEXT NOT NULL DEFAULT '{}',
    "createdAt" TEXT
);
CREATE TABLE IF NOT EXISTS threads (
    "id" TEXT PRIMARY KEY,
    "createdAt" TEXT,
    "name" TEXT,
    "userId" TEXT,
    "userIdentifier" TEXT,
    "tags" TEXT,
    "metadata" TEXT,
    FOREIGN KEY ("userId") REFERENCES users("id") ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS steps (
    "id" TEXT PRIMARY KEY,
    "name" TEXT NOT NULL,
    "type" TEXT NOT NULL,
    "threadId" TEXT NOT NULL,
    "parentId" TEXT,
    "streaming" INTEGER NOT NULL DEFAULT 0,
    "waitForAnswer" INTEGER,
    "isError" INTEGER,
    "metadata" TEXT,
    "tags" TEXT,
    "input" TEXT,
    "output" TEXT,
    "createdAt" TEXT,
    "command" TEXT,
    "start" TEXT,
    "end" TEXT,
    "generation" TEXT,
    "showInput" TEXT,
    "language" TEXT,
    "indent" INTEGER,
    "defaultOpen" INTEGER,
    FOREIGN KEY ("threadId") REFERENCES threads("id") ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS elements (
    "id" TEXT PRIMARY KEY,
    "threadId" TEXT,
    "type" TEXT,
    "url" TEXT,
    "chainlitKey" TEXT,
    "name" TEXT NOT NULL,
    "display" TEXT,
    "objectKey" TEXT,
    "size" TEXT,
    "page" INTEGER,
    "language" TEXT,
    "forId" TEXT,
    "mime" TEXT,
    "props" TEXT,
    FOREIGN KEY ("threadId") REFERENCES threads("id") ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS feedbacks (
    "id" TEXT PRIMARY KEY,
    "forId" TEXT NOT NULL,
    "threadId" TEXT NOT NULL,
    "value" INTEGER NOT NULL,
    "comment" TEXT,
    FOREIGN KEY ("threadId") REFERENCES threads("id") ON DELETE CASCADE
);
"""


def _init_sqlite_db(db_path: str):
    """用同步 SQLite 建表（Chainlit 用异步，但建表只需一次）。"""
    import sqlite3
    if os.path.exists(db_path):
        return
    conn = sqlite3.connect(db_path)
    conn.executescript(_SQLITE_DDL)
    conn.close()


@cl.data_layer
def get_data_layer():
    from chainlit.data.sql_alchemy import SQLAlchemyDataLayer
    db_path = os.path.join(os.path.dirname(__file__), "data", "chainlit.db")
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    _init_sqlite_db(db_path)
    return SQLAlchemyDataLayer(
        conninfo=f"sqlite+aiosqlite:///{db_path}",
        storage_provider=LocalStorageClient(),
    )


# ---- 用户认证：简单密码登录 ----

@cl.password_auth_callback
async def auth_callback(username: str, password: str):
    if (username, password) == ("admin", "admin"):
        return cl.User(identifier="admin", metadata={"role": "admin"})
    return None


# ---- 辅助函数 ----

def _get_thread_id() -> str:
    """获取当前 Chainlit thread_id，用作 Vanna conversation_id。"""
    from chainlit.context import context
    return context.session.thread_id


def _make_msg(content: str, parent_id: str, **kwargs) -> cl.Message:
    """创建消息并在 __post_init__ 之后再设置 parent_id（否则会被覆盖）。"""
    msg = cl.Message(content=content, **kwargs)
    msg.parent_id = parent_id
    return msg


# ---- 事件处理 ----

@cl.on_chat_start
async def on_chat_start():
    """初始化会话：预加载 agent，用 thread_id 作为 conversation_id。"""
    _get_agent()  # 确保单例已初始化
    thread_id = _get_thread_id()
    cl.user_session.set("conversation_id", thread_id)
    await _make_msg(
        "你好！我是数据分析助手，可以用中文提问数据库查询问题。",
        parent_id="",  # 欢迎消息无 parent
    ).send()


@cl.on_message
async def on_message(message: cl.Message):
    """处理用户消息：调用 Vanna Agent，将 UiComponent 流映射为 Chainlit UI。"""
    agent = _get_agent()
    # 用 thread_id 作为 conversation_id，保证刷新/切回旧对话时上下文不丢
    conversation_id = _get_thread_id()
    context = make_request_context(chainlit_mode=True)
    user_msg_id = message.id

    # 累积最终回复内容
    final_text = ""
    elements = []
    result_df = None  # 保留最后的 DataFrame 用于 CSV 导出

    try:
        async for component in agent.send_message(
            request_context=context,
            message=message.content,
            conversation_id=conversation_id,
        ):
            rich = getattr(component, "rich_component", None)
            if rich is None:
                continue

            # ---- DataFrame: 内联表格 ----
            if isinstance(rich, DataFrameComponent):
                if rich.rows:
                    df = pd.DataFrame(rich.rows, columns=rich.columns or None)
                    result_df = df
                    elements.append(
                        cl.Dataframe(
                            name=rich.title or "Query Results",
                            data=df,
                            display="inline",
                        )
                    )
                else:
                    await _make_msg("查询执行成功，但未返回数据。", user_msg_id).send()

            # ---- StatusCard: 提取 SQL 显示为代码块 ----
            elif isinstance(rich, StatusCardComponent):
                if rich.status == "running" and rich.metadata and "sql" in rich.metadata:
                    sql = rich.metadata["sql"]
                    await _make_msg(
                        f"**执行 SQL：**\n```sql\n{sql}\n```", user_msg_id
                    ).send()
                elif rich.status == "error" and rich.description:
                    await _make_msg(
                        f"**执行出错：** {rich.description}", user_msg_id
                    ).send()

            # ---- Notification: 错误/警告 ----
            elif isinstance(rich, NotificationComponent):
                level = rich.level or "info"
                prefix = "**错误**" if level == "error" else f"**{level.title()}**"
                parts = [prefix]
                if rich.title:
                    parts.append(f"{rich.title} —")
                parts.append(rich.message)
                await _make_msg(" ".join(parts), user_msg_id).send()

            # ---- RichText: LLM 分析文本（累积到最后一起发）----
            elif isinstance(rich, RichTextComponent):
                if rich.content:
                    final_text = rich.content

            # StatusBar / TaskTracker / ChatInput 等：跳过

    except Exception as e:
        await _make_msg(f"**意外错误：** {e}", user_msg_id).send()
        return

    # CSV 导出按钮
    if result_df is not None:
        csv_bytes = result_df.to_csv(index=False).encode("utf-8-sig")
        file_id = uuid.uuid4().hex[:8]
        elements.append(
            cl.File(
                name=f"query_results_{file_id}.csv",
                content=csv_bytes,
                display="inline",
                mime="text/csv",
            )
        )

    # 发送最终回复（LLM 分析 + 表格 + CSV 下载）
    if final_text or elements:
        await _make_msg(final_text, user_msg_id, elements=elements).send()


def run_chainlit() -> None:
    """启动 Chainlit 服务器（被 main.py 调用）。"""
    from chainlit.cli import run_chainlit as _run
    from config.settings import get_settings

    settings = get_settings()
    print(f"Starting Chainlit UI on http://{settings.web_host}:{settings.web_port}")

    import sys
    sys.argv = [
        "chainlit",
        "run",
        __file__,
        "--host", settings.web_host,
        "--port", str(settings.web_port),
        "--headless",
    ]
    _run(__file__)


if __name__ == "__main__":
    run_chainlit()
