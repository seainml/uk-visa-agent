"""FastAPI 服务：WhatsApp webhook + JSON API。

启动：
    uv run ukva-server [--host 127.0.0.1] [--port 8000] [--provider stub|openai]

环境变量（启用真实 WhatsApp 收发）：
    WHATSAPP_TOKEN / WHATSAPP_PHONE_NUMBER_ID / WHATSAPP_VERIFY_TOKEN
    WHATSAPP_APP_SECRET  # 配置后 webhook POST 强制校验 X-Hub-Signature-256
    UKVA_API_TOKEN       # 可选：配置后 /api/* 需要 Authorization: Bearer <token>
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import secrets
from typing import Any

from fastapi import FastAPI, Request, Response
from starlette.concurrency import run_in_threadpool

from .agent.core import AgentCore, openai_factory, stub_factory
from .channel.whatsapp import SIGNATURE_HEADER, WhatsAppAdapter
from .knowledge.loader import default_knowledge_dir, load_knowledge_base
from .orchestrator.manager import ConversationManager
from .orchestrator.store import SessionStore

logger = logging.getLogger(__name__)


def _process_webhook(payload: dict, manager: ConversationManager, whatsapp: WhatsAppAdapter) -> None:
    """webhook 阻塞处理（跑在线程池，避免阻塞事件循环）。"""
    messages = WhatsAppAdapter.parse_webhook(payload)
    for msg in messages:
        replies = manager.handle_message(msg.contact_id, msg.text, channel="whatsapp")
        for reply in replies:
            whatsapp.send(msg.contact_id, reply)


def create_app(
    provider: str = "stub",
    knowledge_dir: str | None = None,
    db_path: str | None = None,
    api_token: str | None = None,
) -> FastAPI:
    kb = load_knowledge_base(knowledge_dir or default_knowledge_dir())
    store = SessionStore(db_path or os.environ.get("UKVA_DB", "data/sessions.db"))
    factory = stub_factory(kb) if provider == "stub" else openai_factory()
    manager = ConversationManager(AgentCore(provider_factory=factory, knowledge=kb), store=store)
    whatsapp = WhatsAppAdapter()
    api_token = api_token if api_token is not None else os.environ.get("UKVA_API_TOKEN", "")

    app = FastAPI(title="UK Visa Agent", version="0.1.0")
    app.state.manager = manager
    app.state.whatsapp = whatsapp

    @app.middleware("http")
    async def api_auth(request: Request, call_next):
        """/api/* 可选 token 保护（配置 UKVA_API_TOKEN 后生效）。"""
        if request.url.path.startswith("/api") and api_token:
            auth = request.headers.get("Authorization", "")
            provided = auth[len("Bearer "):] if auth.startswith("Bearer ") else ""
            if not secrets.compare_digest(provided, api_token):
                return Response(content="unauthorized", status_code=401)
        return await call_next(request)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "provider": provider}

    # ---------- WhatsApp webhook ----------
    @app.get("/webhook/whatsapp")
    def verify_webhook(
        hub_mode: str = "", hub_token: str = "", hub_challenge: str = ""
    ) -> Response:
        challenge = whatsapp.verify_webhook(hub_mode, hub_token, hub_challenge)
        if challenge is None:
            return Response(content="verification failed", status_code=403)
        return Response(content=challenge)

    @app.post("/webhook/whatsapp")
    async def webhook(request: Request) -> Response:
        raw_body = await request.body()
        if not whatsapp.verify_signature(raw_body, request.headers.get(SIGNATURE_HEADER)):
            return Response(content="invalid signature", status_code=403)
        try:
            payload = json.loads(raw_body or b"{}")
        except json.JSONDecodeError:
            return Response(content="invalid json", status_code=400)
        await run_in_threadpool(_process_webhook, payload, manager, whatsapp)
        return Response(content='{"status":"ok"}', media_type="application/json")

    # ---------- JSON API（演示/测试） ----------
    @app.post("/api/messages")
    def api_message(body: dict[str, Any]) -> dict[str, Any]:
        contact_id = body.get("contact_id")
        if not contact_id:
            from fastapi import HTTPException

            raise HTTPException(status_code=400, detail="contact_id 必填")
        text = str(body.get("text", ""))
        channel = str(body.get("channel", "api"))
        replies = manager.handle_message(str(contact_id), text, channel=channel)
        return {"replies": replies}

    @app.get("/api/cases/{contact_id}")
    def api_case(contact_id: str) -> dict[str, Any]:
        case = manager.get_case(contact_id, channel="api")
        return {"case": case.to_dict() if case else None}

    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ukva-server", description="UK Visa Agent 服务")
    parser.add_argument("--host", default="127.0.0.1", help="默认仅本机；对外暴露需显式指定")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--provider", choices=["stub", "openai"], default="stub")
    parser.add_argument("--knowledge", default=str(default_knowledge_dir()))
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    import uvicorn

    app = create_app(provider=args.provider, knowledge_dir=args.knowledge)
    uvicorn.run(app, host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
