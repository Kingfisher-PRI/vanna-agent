import hashlib
import json
import time
from typing import Optional

import httpx
from fastapi import FastAPI, Request, Response

from agent.core import create_agent, make_request_context
from config.settings import get_settings

# Module-level state
_agent = None
_token_cache: dict = {"token": "", "expires_at": 0}


def _get_agent():
    global _agent
    if _agent is None:
        _agent = create_agent()
    return _agent


async def _get_tenant_token(settings) -> str:
    """Get or refresh feishu tenant_access_token."""
    now = time.time()
    if _token_cache["token"] and _token_cache["expires_at"] > now + 60:
        return _token_cache["token"]

    async with httpx.AsyncClient() as client:
        resp = await client.post(
            "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
            json={
                "app_id": settings.feishu_app_id,
                "app_secret": settings.feishu_app_secret,
            },
        )
        data = resp.json()
        token = data.get("tenant_access_token", "")
        expire = data.get("expire", 7200)
        _token_cache["token"] = token
        _token_cache["expires_at"] = now + expire
        return token


async def _send_feishu_message(
    token: str, chat_id: str, user_id: str, text: str, msg_type: str = "text"
) -> None:
    """Send a message back to feishu user."""
    async with httpx.AsyncClient() as client:
        # Try to reply to user first (P2P), then fall back to chat
        body = {
            "receive_id": user_id or chat_id,
            "msg_type": msg_type,
            "content": json.dumps({"text": text}),
        }
        resp = await client.post(
            "https://open.feishu.cn/open-apis/im/v1/messages"
            + "?receive_id_type="
            + ("user_id" if user_id else "chat_id"),
            headers={"Authorization": f"Bearer {token}"},
            json=body,
        )
        if resp.status_code >= 400:
            # Fallback: try chat_id
            if user_id:
                body["receive_id"] = chat_id
                await client.post(
                    "https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=chat_id",
                    headers={"Authorization": f"Bearer {token}"},
                    json=body,
                )


def _create_feishu_app() -> FastAPI:
    """Create FastAPI app with feishu webhook routes."""
    app = FastAPI(title="Vanna Feishu Bot")

    @app.post("/webhook/feishu")
    async def feishu_webhook(request: Request) -> Response:
        settings = get_settings()
        body = await request.json()

        # Handle URL verification challenge
        if body.get("type") == "url_verification":
            challenge = body.get("challenge", "")
            return Response(
                content=json.dumps({"challenge": challenge}),
                media_type="application/json",
            )

        # Verify token
        token = body.get("token", "")
        if settings.feishu_verification_token and token != settings.feishu_verification_token:
            return Response(status_code=403)

        # Extract message from event
        event = body.get("event", {})
        msg_type = event.get("message", {}).get("message_type", "")

        if msg_type != "text":
            return Response(status_code=200)

        content_str = event.get("message", {}).get("content", "{}")
        try:
            content = json.loads(content_str)
            user_text = content.get("text", "")
        except json.JSONDecodeError:
            return Response(status_code=200)

        if not user_text.strip():
            return Response(status_code=200)

        # Skip bot's own messages
        sender = event.get("sender", {})
        sender_id = sender.get("sender_id", {}).get("user_id", "")
        if event.get("message", {}).get("sender", {}).get("sender_type") == "app":
            return Response(status_code=200)

        chat_id = event.get("message", {}).get("chat_id", "")

        # Process with agent in background
        agent = _get_agent()
        context = make_request_context(
            feishu_user={"user_id": sender_id},
        )

        try:
            # Collect agent response
            response_parts = []
            async for component in agent.send_message(
                request_context=context,
                message=user_text,
            ):
                simple = getattr(component, "simple_component", None)
                if simple and hasattr(simple, "text") and simple.text:
                    response_parts.append(simple.text)
                    continue
                rich = getattr(component, "rich_component", None)
                if rich and hasattr(rich, "content") and rich.content:
                    response_parts.append(rich.content)

            response_text = "\n".join(response_parts) or "Sorry, I couldn't process that."

            # Truncate if too long for feishu
            if len(response_text) > 4000:
                response_text = response_text[:3900] + "\n\n... (truncated)"

        except Exception as e:
            response_text = f"Error processing query: {e}"

        # Send response back to feishu
        feishu_token = await _get_tenant_token(settings)
        await _send_feishu_message(feishu_token, chat_id, sender_id, response_text)

        return Response(status_code=200)

    @app.get("/health")
    async def health():
        return {"status": "healthy", "service": "vanna-feishu"}

    return app


def run_feishu() -> None:
    """Run feishu bot server."""
    import uvicorn

    settings = get_settings()

    print("Initializing feishu bot...")
    _get_agent()  # Pre-initialize agent

    app = _create_feishu_app()
    print(f"Feishu webhook server starting on http://{settings.web_host}:{settings.web_port}")
    print(f"Webhook URL: http://{settings.web_host}:{settings.web_port}/webhook/feishu")
    uvicorn.run(app, host=settings.web_host, port=settings.web_port)
