"""评测 Runner：黑盒驱动 agent 跑完对话脚本并断言终态。

用法：
    uv run ukva-eval [--dataset data/eval] [--provider stub|openai] [--case <id>] [--output output/eval]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from ..agent.core import AgentCore
from ..knowledge.loader import default_knowledge_dir, load_knowledge_base
from ..orchestrator.manager import ConversationManager
from ..orchestrator.store import SessionStore
from .dataset import EvalCase, load_dataset
from .metrics import CaseResult, aggregate


def _run_case(case: EvalCase, factory, kb, strict: bool = True) -> CaseResult:
    """黑盒跑一个用例。

    strict=True（stub）：按确定性策略逐轮断言（含每轮关键词与画像精确值）。
    strict=False（真实 LLM）：对话路径天然不同，只做**结果导向**断言：
    阶段、材料状态、校验结果、报告内容；跳过画像精确值与逐轮关键词（保留首轮）。
    """
    store = SessionStore(":memory:")
    manager = ConversationManager(AgentCore(provider_factory=factory, knowledge=kb), store=store)
    contact = f"eval-{case.id}"

    failures: list[str] = []
    turn_replies: list[list[str]] = []
    turn_ok = turn_total = 0

    for i, turn in enumerate(case.script):
        replies = manager.handle_message(contact, turn["user"], channel="scripted")
        turn_replies.append(replies)
        expect = turn.get("expect")
        if expect and (strict or i == 0):
            turn_total += 1
            joined = "\n".join(replies)
            missing = [s for s in expect.get("contains", []) if s not in joined]
            if not missing:
                turn_ok += 1
            else:
                failures.append(f"turn{i+1}: 回复缺少关键词 {missing}")

    case_obj = manager.get_case(contact, channel="scripted")
    if case_obj is None:
        failures.append("case 未创建")
        return CaseResult(case.id, False, failures, turn_replies)

    expect = case.final_expect
    details: dict = {}

    if "human_handoff" in expect:
        got = case_obj.human_handoff
        details["human_handoff"] = got
        if got != expect["human_handoff"]:
            failures.append(f"期望 human_handoff={expect['human_handoff']}，实际 {got}")

    if "stage" in expect:
        got_stage = case_obj.stage.value
        details["final_stage"] = got_stage
        if got_stage != expect["stage"]:
            failures.append(f"期望阶段 {expect['stage']}，实际 {got_stage}")

    doc_status: dict[str, str] = {k: v.status.value for k, v in case_obj.documents.items()}
    details["doc_status"] = doc_status
    for doc_id, want in (expect.get("documents") or {}).items():
        got = doc_status.get(doc_id)
        if got != want:
            failures.append(f"材料 {doc_id}: 期望 {want}，实际 {got}")

    check_results = {
        cid: c.passed
        for d in case_obj.documents.values()
        for cid, c in d.checks.items()
    }
    details["check_results"] = check_results
    for check_id, want in (expect.get("checks") or {}).items():
        got = check_results.get(check_id)
        if got != want:
            failures.append(f"校验 {check_id}: 期望 {want}，实际 {got}")

    for rule_id, want in (expect.get("eligibility") or {}).items():
        got = case_obj.eligibility.get(rule_id)
        if got != want:
            failures.append(f"资格 {rule_id}: 期望 {want}，实际 {got}")

    if strict:
        for k, want in (expect.get("profile") or {}).items():
            got = case_obj.profile.get(k)
            if got != want:
                failures.append(f"画像 {k}: 期望 {want!r}，实际 {got!r}")

    report_text = ""
    if case_obj.report_path:
        p = Path(case_obj.report_path)
        if p.exists():
            report_text = p.read_text(encoding="utf-8")
    for s in expect.get("report_contains", []):
        if s not in report_text:
            failures.append(f"报告缺少: {s}")
    banned = expect.get("report_not_contains", [])
    hallucinated = False
    for s in banned:
        if s in report_text:
            failures.append(f"报告出现不应有的内容: {s}")
            hallucinated = True
    details["hallucinated"] = hallucinated
    details["turn_ok"], details["turn_total"] = turn_ok, turn_total
    details["documents"] = expect.get("documents") or {}
    details["checks"] = expect.get("checks") or {}

    return CaseResult(case.id, not failures, failures, turn_replies, case_obj.stage.value, details)


# LLM 模式下客户-顾问对话的最大轮数（防止死循环烧 token）
MAX_LLM_TURNS = 60


def _run_case_interactive(case: EvalCase, factory, kb, user_factory, max_turns: int = MAX_LLM_TURNS) -> CaseResult:
    """agent-to-agent 评测：LLM 模拟客户与顾问对话到 delivered 或轮数上限。

    仅做结果导向断言（阶段/材料/校验/报告），不依赖脚本。
    """
    store = SessionStore(":memory:")
    manager = ConversationManager(AgentCore(provider_factory=factory, knowledge=kb), store=store)
    contact = f"eval-{case.id}"
    user = user_factory(case.persona)
    failures: list[str] = []
    turn_replies: list[list[str]] = []

    user_text = "您好，我想咨询英国签证。"
    for _ in range(max_turns):
        replies = manager.handle_message(contact, user_text, channel="scripted")
        if not replies:
            failures.append("顾问无回复")
            break
        turn_replies.append(replies)
        case_obj = manager.get_case(contact, channel="scripted")
        if case_obj is not None and case_obj.stage.value == "delivered":
            break
        user_text = user.respond("\n".join(replies))
        if not user_text or len(user_text) > 200:
            user_text = "嗯嗯，请继续。"

    case_obj = manager.get_case(contact, channel="scripted")
    if case_obj is None:
        failures.append("case 未创建")
        return CaseResult(case.id, False, failures, turn_replies)

    expect = case.final_expect
    details: dict = {}
    if "stage" in expect:
        got_stage = case_obj.stage.value
        details["final_stage"] = got_stage
        if got_stage != expect["stage"]:
            failures.append(f"期望阶段 {expect['stage']}，实际 {got_stage}")

    doc_status = {k: v.status.value for k, v in case_obj.documents.items()}
    details["doc_status"] = doc_status
    for doc_id, want in (expect.get("documents") or {}).items():
        got = doc_status.get(doc_id)
        if got != want:
            failures.append(f"材料 {doc_id}: 期望 {want}，实际 {got}")

    check_results = {cid: c.passed for d in case_obj.documents.values() for cid, c in d.checks.items()}
    details["check_results"] = check_results
    for check_id, want in (expect.get("checks") or {}).items():
        got = check_results.get(check_id)
        if got != want:
            failures.append(f"校验 {check_id}: 期望 {want}，实际 {got}")

    report_text = ""
    if case_obj.report_path:
        p = Path(case_obj.report_path)
        if p.exists():
            report_text = p.read_text(encoding="utf-8")
    for s in expect.get("report_contains", []):
        if s not in report_text:
            failures.append(f"报告缺少: {s}")
    hallucinated = False
    for s in expect.get("report_not_contains", []):
        if s in report_text:
            failures.append(f"报告出现不应有的内容: {s}")
            hallucinated = True
    details["hallucinated"] = hallucinated
    details["documents"] = expect.get("documents") or {}
    details["checks"] = expect.get("checks") or {}

    return CaseResult(case.id, not failures, failures, turn_replies, case_obj.stage.value, details)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ukva-eval", description="UK Visa Agent 评测")
    parser.add_argument("--dataset", default="data/eval", help="数据集目录")
    parser.add_argument("--knowledge", default=None, help="知识包目录（默认取配置文件或内置目录）")
    parser.add_argument("--provider", choices=["stub", "openai", "deepseek"], default=None,
                        help="覆盖配置文件 llm.provider")
    parser.add_argument("--config", default=None, help="配置文件路径（provider/knowledge 等来自配置）")
    parser.add_argument("--case", default=None, help="只跑指定用例 id")
    parser.add_argument("--output", default="output/eval", help="输出目录")
    args = parser.parse_args(argv)

    from ..config import load_config, make_agent_factory

    try:
        cfg = load_config(args.config)
    except FileNotFoundError as exc:
        print(f"⚠️ {exc}（无 --config 时使用默认配置）")
        cfg = load_config(None)
    if args.provider:
        cfg.llm.provider = args.provider
    knowledge_dir = args.knowledge or cfg.paths.knowledge or str(default_knowledge_dir())
    kb = load_knowledge_base(knowledge_dir)
    factory = make_agent_factory(cfg, kb)
    cases = load_dataset(args.dataset)
    if args.case:
        cases = [c for c in cases if c.id == args.case]
        if not cases:
            print(f"未找到用例: {args.case}")
            return 1

    run_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{cfg.llm.provider}"
    out_dir = Path(args.output) / run_id
    out_dir.mkdir(parents=True, exist_ok=True)

    strict = cfg.llm.provider in ("stub", "")
    results = []
    for case in cases:
        if not strict and case.persona:
            # 真实 LLM + persona：agent-to-agent 交互评测
            from ..llm.openai_provider import OpenAIProvider
            from .llm_user import LLMUserSimulator

            user_provider = OpenAIProvider(
                api_key=cfg.llm.api_key,
                base_url=cfg.llm.effective_base_url() or None,
                model=cfg.llm.model or None,
                temperature=0.5,
            )
            user_factory = lambda persona, _p=user_provider: LLMUserSimulator(persona, _p)  # noqa: E731
            result = _run_case_interactive(case, factory, kb, user_factory=user_factory)
            print(f"[{'PASS' if result.passed else 'FAIL'}] {case.id}: {case.description}（LLM 交互模式）")
        else:
            result = _run_case(case, factory, kb, strict=strict)
            print(f"[{'PASS' if result.passed else 'FAIL'}] {case.id}: {case.description}")
        results.append(result)
        for f in result.failures:
            print(f"      - {f}")
        # 回放存档
        (out_dir / f"{case.id}.transcript.md").write_text(
            _transcript(case, result), encoding="utf-8"
        )

    summary = aggregate(results)
    print(f"\n===== 评测汇总（provider={cfg.llm.provider}）=====")
    print(f"用例数: {summary.total}  通过: {summary.passed}  通过率: {summary.pass_rate:.0%}")
    for k, v in summary.metrics.items():
        print(f"  {k}: {v:.2%}")

    (out_dir / "summary.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "provider": cfg.llm.provider,
                "total": summary.total,
                "passed": summary.passed,
                "metrics": {k: round(v, 4) for k, v in summary.metrics.items()},
                "cases": [
                    {"id": r.case_id, "passed": r.passed, "failures": r.failures} for r in results
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    md_lines = [
        "# Eval 汇总",
        "",
        f"- run: `{run_id}` · provider: `{cfg.llm.provider}`",
        f"- 用例: {summary.total} · 通过: {summary.passed} · 通过率: {summary.pass_rate:.0%}",
        "",
        "| 指标 | 值 |",
        "| --- | --- |",
    ]
    for k, v in summary.metrics.items():
        md_lines.append(f"| {k} | {v:.2%} |")
    md_lines.append("")
    md_lines.append("| 用例 | 结果 |")
    md_lines.append("| --- | --- |")
    for r in results:
        md_lines.append(f"| {r.case_id} | {'✅' if r.passed else '❌'} |")
    (out_dir / "summary.md").write_text("\n".join(md_lines), encoding="utf-8")
    print(f"\n输出目录: {out_dir}")
    return 0 if summary.passed == summary.total else 2


def _transcript(case: EvalCase, result: CaseResult) -> str:
    lines = [f"# 用例: {case.id}", f"描述: {case.description}", ""]
    if len(result.turn_replies) == len(case.script):
        # 脚本模式：用户侧文本来自 script
        for i, turn in enumerate(case.script):
            lines.append(f"## Turn {i+1}")
            lines.append(f"**用户**: {turn['user']}")
            for r in result.turn_replies[i]:
                lines.append(f"**顾问**: {r}")
            lines.append("")
    else:
        # LLM 交互模式：只记录顾问回复（客户侧由 LLM 模拟）
        lines.append("> LLM 交互模式：客户由 LLM 模拟（persona 驱动），此处只回放顾问侧。")
        for i, replies in enumerate(result.turn_replies):
            lines.append(f"## 回合 {i+1}")
            for r in replies:
                lines.append(f"**顾问**: {r}")
            lines.append("")
    lines.append(f"## 终态: stage={result.final_stage}  passed={result.passed}")
    if result.failures:
        lines.append("### 失败项")
        lines.extend(f"- {f}" for f in result.failures)
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
