"""评测 runner 测试：直接跑数据集全部用例。"""

from __future__ import annotations

from ukvisa_agent.agent.core import stub_factory
from ukvisa_agent.eval.dataset import load_dataset
from ukvisa_agent.eval.runner import _run_case
from ukvisa_agent.knowledge.loader import default_knowledge_dir, load_knowledge_base

DATA_EVAL = "data/eval"


def test_all_datasets_pass_with_stub():
    kb = load_knowledge_base(default_knowledge_dir())
    factory = stub_factory(kb)
    cases = load_dataset(DATA_EVAL)
    assert len(cases) >= 4
    for case in cases:
        result = _run_case(case, factory, kb)
        assert result.passed, f"{case.id}: {result.failures}"


def test_metrics_aggregate():
    from ukvisa_agent.eval.metrics import CaseResult, aggregate

    results = [
        CaseResult(case_id="a", passed=True, details={
            "documents": {"d1": "validated"}, "doc_status": {"d1": "validated"},
            "checks": {"c1": True}, "check_results": {"c1": True},
            "hallucinated": False, "turn_ok": 2, "turn_total": 2,
        }),
        CaseResult(case_id="b", passed=False, failures=["x"], details={
            "documents": {"d1": "validated"}, "doc_status": {"d1": "pending"},
            "checks": {}, "check_results": {},
            "hallucinated": True, "turn_ok": 0, "turn_total": 1,
        }),
    ]
    summary = aggregate(results)
    assert summary.passed == 1
    assert summary.metrics["pass_rate"] == 0.5
    assert summary.metrics["doc_recall"] == 0.5
    assert summary.metrics["hallucination_rate"] == 0.5
