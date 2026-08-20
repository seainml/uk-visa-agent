"""FastAPI 服务：WhatsApp webhook + JSON API。

启动：
    uv run ukva-server [--host 0.0.0.0] [--port 8000] [--provider stub|openai]

环境变量（启用真实 WhatsApp 收发）：
    WHATSAPP_TOKEN / WHATSAPP_PHONE_NUMBER_ID / WHATSAPP_VERIFY_TOKEN
"""

from __future__ import annotations

import argparse
import logging
import os
from typing import Any

from fastapi import FastAPI, Request, Response
from starlette.concurrency import run_in_threadpool

from .agent.core import AgentCore, openai_factory, stub_factory
from .channel.whatsapp import WhatsAppAdapter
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
) -> FastAPI:
    kb = load_knowledge_base(knowledge_dir or default_knowledge_dir())
    store = SessionStore(db_path or os.environ.get("UKVA_DB", "data/sessions.db"))
    factory = stub_factory(kb) if provider == "stub" else openai_factory()
    manager = ConversationManager(AgentCore(provider_factory=factory, knowledge=kb), store=store)
    whatsapp = WhatsAppAdapter()

    app = FastAPI(title="UK Visa Agent", version="0.1.0")
    app.state.manager = manager
    app.state.whatsapp = whatsapp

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
    async def webhook(request: Request) -> dict[str, str]:
        payload = await request.json()
        await run_in_threadpool(_process_webhook, payload, manager, whatsapp)
        return {"status": "ok"}

    # ---------- JSON API（演示/测试） ----------
    @app.post("/api/messages")
    def api_message(body: dict[str, Any]) -> dict[str, Any]:
        contact_id = str(body["contact_id"])
        text = str(body.get("text", ""))
        channel = str(body.get("channel", "api"))
        replies = manager.handle_message(contact_id, text, channel=channel)
        return {"replies": replies}

    @app.get("/api/cases/{contact_id}")
    def api_case(contact_id: str) -> dict[str, Any]:
        case = manager.get_case(contact_id, channel="api")
        return {"case": case.to_dict() if case else None}

    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ukva-server", description="UK Visa Agent 服务")
    parser.add_argument("--host", default="0.0.0.0")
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
