"""CLI 入口。

子命令：
    ukva-cli chat                交互式对话演示（默认）
    ukva-cli export-feedback --case <case_id> [--db <path>] [--out <dir>]
                               导出 case 为专家反馈记录
    ukva-cli ingest-feedback --file <feedback.yaml> [--apply]
                               将反馈转成知识包变更（默认 dry-run 打印计划）
    ukva-cli audit-feedback     列出未应用的反馈
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ..agent.core import AgentCore, stub_factory
from ..config import load_config, make_agent_factory
from ..knowledge.feedback import audit_feedback, export_feedback, ingest_feedback, load_feedback
from ..knowledge.loader import default_knowledge_dir, load_knowledge_base
from ..orchestrator.manager import ConversationManager
from ..orchestrator.store import SessionStore


def _maybe_load_config(path: str | None):
    """加载配置文件；不存在时打印友好提示并返回 None（调用方回退默认）。"""
    if not path:
        return None
    try:
        return load_config(path)
    except FileNotFoundError as exc:
        print(f"⚠️ {exc}（已回退到默认配置）")
        return None


def _build_manager(knowledge_dir: str, db_path: str, provider: str) -> ConversationManager:
    kb = load_knowledge_base(knowledge_dir)
    store = SessionStore(db_path)
    if provider == "stub":
        factory = stub_factory(kb)
    else:
        # LLM 路径统一走 Hybrid：确定性状态机推进 + LLM 话术润色
        from ..llm.hybrid_provider import hybrid_factory
        from ..llm.openai_provider import OpenAIProvider

        provider_cfg = {"deepseek": ("https://api.deepseek.com", "deepseek-chat")}
        base_url, model = provider_cfg.get(provider, (None, None))
        llm = OpenAIProvider(base_url=base_url, model=model)
        factory = hybrid_factory(stub_factory(kb), llm)
    return ConversationManager(agent=AgentCore(provider_factory=factory, knowledge=kb), store=store)


def _build_manager_from_config(cfg) -> ConversationManager:
    """按配置构建 manager（provider / db / knowledge 均来自配置文件）。"""
    knowledge_dir = cfg.paths.knowledge or str(default_knowledge_dir())
    kb = load_knowledge_base(knowledge_dir)
    store = SessionStore(cfg.paths.db)
    factory = make_agent_factory(cfg, kb)
    return ConversationManager(agent=AgentCore(provider_factory=factory, knowledge=kb), store=store)


def _cmd_chat(args: argparse.Namespace) -> int:
    cfg = _maybe_load_config(args.config)
    if cfg:
        manager = _build_manager_from_config(cfg)
    else:
        manager = _build_manager(args.knowledge, args.db, args.provider)
    print("=" * 60)
    print("UK Visa Agent — 本地演示（模拟 WhatsApp 对话）")
    if cfg:
        print(f"配置: {cfg.source_file} · provider: {cfg.llm.provider}")
    else:
        print(f"provider: {args.provider}")
    print("输入消息开始；输入 exit 退出；输入 status 查看进度。")
    print("=" * 60)
    while True:
        try:
            text = input("\n你 > ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n再见！")
            return 0
        if not text:
            continue
        if text.lower() in ("exit", "quit", "退出"):
            print("再见！")
            return 0
        # 进度回调：让用户看到"正在处理"，避免长时间无反馈
        def on_step(ev: dict) -> None:
            if ev.get("type") == "llm_start":
                print("  ⏳ 顾问正在思考…")
            elif ev.get("type") == "tool":
                print(f"  ⏳ 正在核对（{ev.get('tool')}）…", end="\r")

        replies = manager.handle_message(args.contact, text, channel="cli", on_step=on_step)
        print("\r" + " " * 40 + "\r", end="")
        print("顾问 > " + "\n顾问 > ".join(replies))


def _cmd_export_feedback(args: argparse.Namespace) -> int:
    cfg = _maybe_load_config(args.config)
    db = cfg.paths.db if cfg else args.db
    store = SessionStore(db)
    case = store.load(args.case) if args.case else None
    if case is None:
        # 按 contact 兜底
        case = store.find_by_contact(args.case, "cli") or store.find_by_contact(args.case, "api")
    if case is None:
        print(f"未找到 case: {args.case}")
        return 1
    report_text = ""
    if case.report_path and Path(case.report_path).exists():
        report_text = Path(case.report_path).read_text(encoding="utf-8")
    out = export_feedback(case, args.out, report_text=report_text)
    print(f"反馈记录已导出: {out}")
    print("请由专家审查并填写 severity / root_cause / corrections 后，运行 ingest-feedback。")
    return 0


def _cmd_ingest_feedback(args: argparse.Namespace) -> int:
    cfg = _maybe_load_config(args.config)
    knowledge_dir = cfg.paths.knowledge if cfg and cfg.paths.knowledge else args.knowledge
    fb = load_feedback(args.file)
    print(f"反馈: case={fb.case_id} category={fb.category} severity={fb.severity}")
    plan = ingest_feedback(args.file, knowledge_dir, apply=args.apply)
    for item in plan:
        if item.get("type") == "error":
            print(f"  [错误] {item['message']}")
        elif item["type"] == "faq_add":
            print(f"  [faq_add] {item['category']}: {item['q']}")
        elif item["type"] == "check_fix":
            print(
                f"  [check_fix] {item['category']}/{item['doc_id']}/{item['check_id']}.{item['field']}: "
                f"{item['old_value']!r} -> {item['new_value']!r}"
            )
        elif item["type"] == "eligibility_fix":
            print(
                f"  [eligibility_fix] {item['category']}/{item['rule_id']}.{item['field']}: "
                f"{item['old_value']!r} -> {item['new_value']!r}"
            )
        elif item["type"] == "risk_fix":
            print(
                f"  [risk_fix] {item['category']}/{item['risk_id']}.{item['field']}: "
                f"{item['old_value']!r} -> {item['new_value']!r}"
            )
    if not args.apply:
        print("\n（dry-run：未写入。加 --apply 应用变更并 bump 知识包版本）")
        return 0

    has_errors = any(item.get("type") == "error" for item in plan)
    if has_errors:
        print("\n⚠️ 存在无法应用的 correction：有效项已写入，但反馈记录保持 open（未标记 applied）。")
        print("   请修正 feedback 文件中的错误项后重新 ingest，避免纠正意见丢失。")
    else:
        print("\n已应用。请检查 git diff 并提交（知识变更走 PR 评审 + eval 回归）。")
    return 0


def _cmd_audit_feedback(args: argparse.Namespace) -> int:
    files = audit_feedback(args.dir)
    if not files:
        print("没有未应用的反馈记录。")
        return 0
    for p in files:
        fb = load_feedback(p)
        print(f"{p}  severity={fb.severity} corrections={len(fb.corrections)}")
    return 0


def _cmd_audit_sources(args: argparse.Namespace) -> int:
    """审计官方来源复审状态（UK 官网条款更新策略）。"""
    from ..knowledge.loader import audit_official_sources

    sources = audit_official_sources(args.knowledge)
    if not sources:
        print("知识包中没有配置官方来源。")
        return 0
    due = [s for s in sources if s["due"]]
    print(f"官方来源共 {len(sources)} 条，其中 {len(due)} 条已到复审期：")
    for s in sorted(sources, key=lambda x: (x["due"], x["package"])):
        mark = "🔴 到期" if s["due"] else "🟢 有效"
        age = f"{s['days_ago']} 天前" if s["days_ago"] is not None else "未记录"
        print(f"  {mark} [{s['package']}] {s['title']}（{age} / 周期 {s['interval_days']} 天）")
        print(f"       {s['url']}")
    if due:
        print("\n请核对 gov.uk 官网最新条款，更新对应知识包并 bump 版本（changelog 记录变更）。")
        return 2
    return 0


def _cmd_progress(args: argparse.Namespace) -> int:
    """可视化客户办理进度（分类-阶段-状态）。"""
    from ..deliverable.progress import build_progress, render_text

    cfg = _maybe_load_config(args.config)
    db = cfg.paths.db if cfg else args.db
    knowledge_dir = (cfg.paths.knowledge if cfg and cfg.paths.knowledge else None) or args.knowledge
    store = SessionStore(db)
    case = store.load(args.case) if args.case else None
    if case is None:
        case = store.find_by_contact_any_channel(args.case)
    if case is None:
        print(f"未找到 case: {args.case}")
        return 1
    kb = load_knowledge_base(knowledge_dir)
    print(render_text(build_progress(case, kb)))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ukva-cli", description="UK Visa Agent 工具")
    sub = parser.add_subparsers(dest="cmd")

    p_chat = sub.add_parser("chat", help="交互式对话演示")
    p_chat.add_argument("--config", default=None, help="配置文件路径（优先级高于 --provider/--db/--knowledge）")
    p_chat.add_argument("--knowledge", default=str(default_knowledge_dir()))
    p_chat.add_argument("--db", default="data/sessions.db")
    p_chat.add_argument("--provider", choices=["stub", "openai", "deepseek"], default="stub")
    p_chat.add_argument("--contact", default="cli-user")

    p_exp = sub.add_parser("export-feedback", help="导出 case 为专家反馈记录")
    p_exp.add_argument("--case", required=True, help="case_id 或 contact_id")
    p_exp.add_argument("--config", default=None, help="配置文件路径（用于 db 路径）")
    p_exp.add_argument("--db", default="data/sessions.db")
    p_exp.add_argument("--out", default=str(Path(default_knowledge_dir()) / "feedback"))

    p_ing = sub.add_parser("ingest-feedback", help="将反馈转成知识包变更")
    p_ing.add_argument("--file", required=True, help="反馈 YAML 路径")
    p_ing.add_argument("--config", default=None, help="配置文件路径（用于 knowledge 目录）")
    p_ing.add_argument("--knowledge", default=str(default_knowledge_dir()))
    p_ing.add_argument("--apply", action="store_true", help="写入知识包（默认 dry-run）")

    p_aud = sub.add_parser("audit-feedback", help="列出未应用的反馈")
    p_aud.add_argument("--dir", default=str(Path(default_knowledge_dir()) / "feedback"))

    p_src = sub.add_parser("audit-official-sources", help="审计 gov.uk 官方来源复审状态")
    p_src.add_argument("--config", default=None)
    p_src.add_argument("--knowledge", default=str(default_knowledge_dir()))

    p_prog = sub.add_parser("progress", help="可视化客户办理进度（分类-阶段-状态）")
    p_prog.add_argument("--case", required=True, help="case_id 或 contact_id")
    p_prog.add_argument("--config", default=None)
    p_prog.add_argument("--db", default="data/sessions.db")
    p_prog.add_argument("--knowledge", default=str(default_knowledge_dir()))

    args = parser.parse_args(argv)
    from ..config import setup_logging
    setup_logging()

    handlers = {
        None: _cmd_chat,
        "chat": _cmd_chat,
        "export-feedback": _cmd_export_feedback,
        "ingest-feedback": _cmd_ingest_feedback,
        "audit-feedback": _cmd_audit_feedback,
        "audit-official-sources": _cmd_audit_sources,
        "progress": _cmd_progress,
    }
    return handlers[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
