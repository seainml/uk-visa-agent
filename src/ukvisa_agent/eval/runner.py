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

from ..agent.core import AgentCore, openai_factory, stub_factory
from ..knowledge.loader import default_knowledge_dir, load_knowledge_base
from ..orchestrator.manager import ConversationManager
from ..orchestrator.store import SessionStore
from .dataset import EvalCase, load_dataset
from .metrics import CaseResult, aggregate


def _run_case(case: EvalCase, factory, kb) -> CaseResult:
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
        if expect:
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ukva-eval", description="UK Visa Agent 评测")
    parser.add_argument("--dataset", default="data/eval", help="数据集目录")
    parser.add_argument("--knowledge", default=str(default_knowledge_dir()))
    parser.add_argument("--provider", choices=["stub", "openai"], default="stub")
    parser.add_argument("--case", default=None, help="只跑指定用例 id")
    parser.add_argument("--output", default="output/eval", help="输出目录")
    args = parser.parse_args(argv)

    kb = load_knowledge_base(args.knowledge)
    factory = stub_factory(kb) if args.provider == "stub" else openai_factory()
    cases = load_dataset(args.dataset)
    if args.case:
        cases = [c for c in cases if c.id == args.case]
        if not cases:
            print(f"未找到用例: {args.case}")
            return 1

    run_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{args.provider}"
    out_dir = Path(args.output) / run_id
    out_dir.mkdir(parents=True, exist_ok=True)

    results = []
    for case in cases:
        result = _run_case(case, factory, kb)
        results.append(result)
        print(f"[{'PASS' if result.passed else 'FAIL'}] {case.id}: {case.description}")
        for f in result.failures:
            print(f"      - {f}")
        # 回放存档
        (out_dir / f"{case.id}.transcript.md").write_text(
            _transcript(case, result), encoding="utf-8"
        )

    summary = aggregate(results)
    print(f"\n===== 评测汇总（provider={args.provider}）=====")
    print(f"用例数: {summary.total}  通过: {summary.passed}  通过率: {summary.pass_rate:.0%}")
    for k, v in summary.metrics.items():
        print(f"  {k}: {v:.2%}")

    (out_dir / "summary.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "provider": args.provider,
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
        f"- run: `{run_id}` · provider: `{args.provider}`",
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
    for i, turn in enumerate(case.script):
        lines.append(f"## Turn {i+1}")
        lines.append(f"**用户**: {turn['user']}")
        for r in result.turn_replies[i]:
            lines.append(f"**顾问**: {r}")
        lines.append("")
    lines.append(f"## 终态: stage={result.final_stage}  passed={result.passed}")
    if result.failures:
        lines.append("### 失败项")
        lines.extend(f"- {f}" for f in result.failures)
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
