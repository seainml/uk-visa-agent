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

from .agent.core import AgentCore
from .channel.whatsapp import SIGNATURE_HEADER, WhatsAppAdapter
from .config import Config, load_config, make_agent_factory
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
    provider: str | None = None,
    knowledge_dir: str | None = None,
    db_path: str | None = None,
    api_token: str | None = None,
    cfg: Config | None = None,
) -> FastAPI:
    """创建 FastAPI 应用。

    优先级：显式参数 > 配置文件（cfg）> 环境变量/默认值。
    """
    if cfg is None:
        cfg = load_config()
    if provider:
        cfg.llm.provider = provider  # 显式参数优先于配置文件
    provider = cfg.llm.provider
    knowledge_dir = knowledge_dir or (cfg.paths.knowledge or None)
    db_path = db_path or (cfg.paths.db or None)
    api_token = api_token if api_token is not None else (cfg.server.api_token or None)

    kb = load_knowledge_base(knowledge_dir or default_knowledge_dir())
    store = SessionStore(db_path or os.environ.get("UKVA_DB", "data/sessions.db"))
    factory = make_agent_factory(cfg, kb)
    manager = ConversationManager(AgentCore(provider_factory=factory, knowledge=kb), store=store)
    whatsapp = WhatsAppAdapter(
        token=cfg.whatsapp.token or None,
        phone_number_id=cfg.whatsapp.phone_number_id or None,
        verify_token=cfg.whatsapp.verify_token or None,
        app_secret=cfg.whatsapp.app_secret or None,
    )
    api_token = api_token or ""

    app = FastAPI(title="UK Visa Agent", version="0.1.0")
    app.state.manager = manager
    app.state.whatsapp = whatsapp

    @app.middleware("http")
    async def api_auth(request: Request, call_next):
        """/api/* 可选 token 保护（配置 UKVA_API_TOKEN 后生效）。

        豁免（客户自助前端 / 本地控制台依赖，浏览器无法携带凭据）：
        - /api/console/*  客服控制台轮询接口
        - /api/messages   客户交互入口（网页聊天）
        - /api/meta       引擎信息
        - /api/cases/*/progress  客户进度查询
        其余 /api/*（如完整 case 数据）仍需 Bearer token。
        """
        path = request.url.path
        exempt = (
            path.startswith("/api/console")
            or path.startswith("/api/messages")
            or path.startswith("/api/meta")
            or (path.startswith("/api/cases/") and path.endswith("/progress"))
        )
        if path.startswith("/api") and not exempt and api_token:
            auth = request.headers.get("Authorization", "")
            provided = auth[len("Bearer "):] if auth.startswith("Bearer ") else ""
            if not secrets.compare_digest(provided, api_token):
                return Response(content="unauthorized", status_code=401)
        return await call_next(request)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "provider": provider}

    @app.get("/api/meta")
    def api_meta() -> dict[str, str]:
        """客户自助页面用：当前顾问引擎信息。"""
        return {"provider": cfg.llm.provider, "version": "0.1.0"}

    # ---------- 客户自助前端 ----------
    @app.get("/app")
    def app_page() -> Response:
        """客户自助页面：网页咨询 + 进度可见（不依赖 WhatsApp）。"""
        from .deliverable.webapp import APP_PAGE

        return Response(content=APP_PAGE, media_type="text/html")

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

    @app.get("/api/cases/{contact_id}/progress")
    def api_progress(contact_id: str) -> dict[str, Any]:
        """办理进度 JSON（分类-阶段-状态，跨通道查找最近会话）。"""
        from .deliverable.progress import build_progress

        case = store.find_by_contact_any_channel(contact_id)
        if case is None:
            return {"progress": None}
        return {"progress": build_progress(case, kb)}

    @app.get("/progress/{contact_id}")
    def progress_page(contact_id: str) -> Response:
        """办理进度可视化 HTML 页面（跨通道查找最近会话）。"""
        from .deliverable.progress import build_progress, render_html

        case = store.find_by_contact_any_channel(contact_id)
        if case is None:
            return Response(content="<h1>未找到该客户的办理记录</h1>", media_type="text/html")
        return Response(content=render_html(build_progress(case, kb)), media_type="text/html")

    # ---------- 本地客服控制台 ----------
    @app.get("/console")
    def console_page() -> Response:
        """本地交互前端：问题核心 / 阶段 / 待匹配信息 / 专家介入。"""
        from .deliverable.console import render_console_page

        return Response(content=render_console_page(), media_type="text/html")

    @app.get("/api/console/cases")
    def console_cases() -> dict[str, Any]:
        from .deliverable.console import case_summaries

        return {
            "provider": cfg.llm.provider,  # 让控制台显示当前对话引擎（stub=确定性 / deepseek=LLM）
            "cases": case_summaries(store.list_cases(200), kb),
        }

    @app.get("/api/console/{contact_id}")
    def console_case(contact_id: str) -> dict[str, Any]:
        from .deliverable.console import console_detail

        case = store.find_by_contact_any_channel(contact_id)
        return {"detail": console_detail(case, kb) if case else None}

    @app.post("/api/console/{contact_id}/handoff")
    def console_handoff(contact_id: str) -> dict[str, Any]:
        """专家介入：标记会话转人工，进度与对话保留。"""
        from .agent.tools import execute_tool
        from .llm.base import ToolCall

        case = store.find_by_contact_any_channel(contact_id)
        if case is None:
            return {"ok": False, "error": "case 不存在"}
        if not case.human_handoff:
            call = ToolCall(
                id="console-handoff",
                name="request_human_handoff",
                arguments={"reason": "客服控制台人工介入"},
            )
            execute_tool(case, kb, call)
            store.save(case)
        return {"ok": True, "human_handoff": case.human_handoff}

    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ukva-server", description="UK Visa Agent 服务")
    parser.add_argument("--config", default=None, help="配置文件路径（优先级最高）")
    parser.add_argument("--host", default=None, help="覆盖配置文件 server.host")
    parser.add_argument("--port", type=int, default=None, help="覆盖配置文件 server.port")
    parser.add_argument("--provider", choices=["stub", "openai", "deepseek"], default=None)
    parser.add_argument("--knowledge", default=None)
    args = parser.parse_args(argv)

    from .config import setup_logging
    setup_logging()
    import uvicorn

    try:
        cfg = load_config(args.config)
    except FileNotFoundError as exc:
        logger.warning("%s（无 --config 时使用默认配置）", exc)
        cfg = load_config(None)
    host = args.host or cfg.server.host
    port = args.port or cfg.server.port
    if args.provider:
        cfg.llm.provider = args.provider
    if args.knowledge:
        cfg.paths.knowledge = args.knowledge

    app = create_app(cfg=cfg)
    logger.info("启动 ukva-server: host=%s port=%s provider=%s", host, port, cfg.llm.provider)
    if cfg.llm.provider in ("stub", ""):
        logger.info("提示：当前为确定性引擎。接入真实 LLM 聊天：uv run ukva-server --config config.yaml")
    logger.info("页面入口：/app（客户） /console（客服） /progress/<contact>（进度）")
    uvicorn.run(app, host=host, port=port)
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
