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
import logging
import sys
from pathlib import Path

from ..agent.core import AgentCore, openai_factory, stub_factory
from ..knowledge.feedback import audit_feedback, export_feedback, ingest_feedback, load_feedback
from ..knowledge.loader import default_knowledge_dir, load_knowledge_base
from ..orchestrator.manager import ConversationManager
from ..orchestrator.store import SessionStore


def _build_manager(knowledge_dir: str, db_path: str, provider: str) -> ConversationManager:
    kb = load_knowledge_base(knowledge_dir)
    store = SessionStore(db_path)
    factory = openai_factory() if provider == "openai" else stub_factory(kb)
    return ConversationManager(agent=AgentCore(provider_factory=factory, knowledge=kb), store=store)


def _cmd_chat(args: argparse.Namespace) -> int:
    manager = _build_manager(args.knowledge, args.db, args.provider)
    print("=" * 60)
    print("UK Visa Agent — 本地演示（模拟 WhatsApp 对话）")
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
        replies = manager.handle_message(args.contact, text, channel="cli")
        print("顾问 > " + "\n顾问 > ".join(replies))


def _cmd_export_feedback(args: argparse.Namespace) -> int:
    store = SessionStore(args.db)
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
    fb = load_feedback(args.file)
    print(f"反馈: case={fb.case_id} category={fb.category} severity={fb.severity}")
    plan = ingest_feedback(args.file, args.knowledge, apply=args.apply)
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ukva-cli", description="UK Visa Agent 工具")
    sub = parser.add_subparsers(dest="cmd")

    p_chat = sub.add_parser("chat", help="交互式对话演示")
    p_chat.add_argument("--knowledge", default=str(default_knowledge_dir()))
    p_chat.add_argument("--db", default="data/sessions.db")
    p_chat.add_argument("--provider", choices=["stub", "openai"], default="stub")
    p_chat.add_argument("--contact", default="cli-user")

    p_exp = sub.add_parser("export-feedback", help="导出 case 为专家反馈记录")
    p_exp.add_argument("--case", required=True, help="case_id 或 contact_id")
    p_exp.add_argument("--db", default="data/sessions.db")
    p_exp.add_argument("--out", default=str(Path(default_knowledge_dir()) / "feedback"))

    p_ing = sub.add_parser("ingest-feedback", help="将反馈转成知识包变更")
    p_ing.add_argument("--file", required=True, help="反馈 YAML 路径")
    p_ing.add_argument("--knowledge", default=str(default_knowledge_dir()))
    p_ing.add_argument("--apply", action="store_true", help="写入知识包（默认 dry-run）")

    p_aud = sub.add_parser("audit-feedback", help="列出未应用的反馈")
    p_aud.add_argument("--dir", default=str(Path(default_knowledge_dir()) / "feedback"))

    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    handlers = {
        None: _cmd_chat,
        "chat": _cmd_chat,
        "export-feedback": _cmd_export_feedback,
        "ingest-feedback": _cmd_ingest_feedback,
        "audit-feedback": _cmd_audit_feedback,
    }
    return handlers[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
