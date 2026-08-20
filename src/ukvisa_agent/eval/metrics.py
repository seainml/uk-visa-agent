"""评测指标。

指标定义见 docs/eval.md §3：流程完成率 / 材料召回率 / 状态准确率 / 校验识别率 / 幻觉率 / FAQ 命中率。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class CaseResult:
    case_id: str
    passed: bool
    failures: list[str] = field(default_factory=list)
    turn_replies: list[list[str]] = field(default_factory=list)
    final_stage: str = ""
    details: dict = field(default_factory=dict)


@dataclass
class EvalSummary:
    total: int
    passed: int
    metrics: dict[str, float] = field(default_factory=dict)
    results: list[CaseResult] = field(default_factory=list)

    @property
    def pass_rate(self) -> float:
        return self.passed / self.total if self.total else 0.0


def aggregate(results: list[CaseResult]) -> EvalSummary:
    total = len(results)
    passed = sum(1 for r in results if r.passed)

    # 材料召回率：期望 validated 的材料实际 validated 的比例
    recalled = total_validated = 0
    # 状态准确率
    status_ok = status_total = 0
    # 校验识别率
    check_ok = check_total = 0
    # 幻觉率（违反 report_not_contains 的用例数）
    hallucinated = 0
    # FAQ/话术命中（含 expect.contains 的轮次）
    turn_ok = turn_total = 0

    for r in results:
        d = r.details
        for doc_id, want in (d.get("documents") or {}).items():
            status_total += 1
            got = d.get("doc_status", {}).get(doc_id)
            if got == want:
                status_ok += 1
            if want == "validated":
                total_validated += 1
                if got == "validated":
                    recalled += 1
        for check_id, want in (d.get("checks") or {}).items():
            check_total += 1
            if d.get("check_results", {}).get(check_id) == want:
                check_ok += 1
        if d.get("hallucinated"):
            hallucinated += 1
        turn_ok += d.get("turn_ok", 0)
        turn_total += d.get("turn_total", 0)

    metrics = {
        "pass_rate": passed / total if total else 0.0,
        "doc_recall": recalled / total_validated if total_validated else 0.0,
        "doc_status_accuracy": status_ok / status_total if status_total else 0.0,
        "check_accuracy": check_ok / check_total if check_total else 0.0,
        "hallucination_rate": hallucinated / total if total else 0.0,
        "turn_contains_hit_rate": turn_ok / turn_total if turn_total else 0.0,
    }
    return EvalSummary(total=total, passed=passed, metrics=metrics, results=results)
