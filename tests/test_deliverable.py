"""交付层测试：报告生成、缺口、风险。"""

from __future__ import annotations

from ukvisa_agent.deliverable.report import build_report
from ukvisa_agent.knowledge.loader import default_knowledge_dir, load_knowledge_base
from ukvisa_agent.models import Case, DocStatus, DocumentItem, Stage


def _kb():
    return load_knowledge_base(default_knowledge_dir())


def test_report_lists_gaps_for_missing_docs():
    kb = _kb()
    case = Case(case_id="c1", contact_id="u1", channel="t", visa_category="standard_visitor", stage=Stage.REVIEW)
    case.ensure_document(DocumentItem(doc_id="doc-passport", name="有效护照", required=True))
    case.ensure_document(DocumentItem(doc_id="doc-finance", name="资金证明", required=True))

    report = build_report(case, kb)
    assert len(report.gaps) == 2
    md = report.to_markdown()
    assert "有效护照" in md and "资金证明" in md
    assert "缺口" in md


def test_report_marks_invalid_doc_with_hint():
    kb = _kb()
    case = Case(case_id="c2", contact_id="u1", channel="t", visa_category="standard_visitor", stage=Stage.DOCUMENTS)
    finance = DocumentItem(doc_id="doc-finance", name="资金证明", required=True, status=DocStatus.INVALID)
    from ukvisa_agent.models import CheckResult

    finance.checks["chk-fin-01"] = CheckResult(check_id="chk-fin-01", passed=False)
    case.ensure_document(finance)

    report = build_report(case, kb)
    gap = report.gaps[0]
    assert gap.doc_id == "doc-finance"
    assert "31 天" in gap.next_step  # fail_hint 被带入行动清单
    md = report.to_markdown()
    assert "不合格需重做" in md


def test_report_no_gaps_when_all_validated():
    kb = _kb()
    case = Case(case_id="c3", contact_id="u1", channel="t", visa_category="standard_visitor", stage=Stage.REVIEW)
    for doc_id, name in (("doc-passport", "有效护照"), ("doc-finance", "资金证明")):
        case.ensure_document(DocumentItem(doc_id=doc_id, name=name, required=True, status=DocStatus.VALIDATED))
    report = build_report(case, kb)
    assert report.gaps == []
    assert "无缺口" in report.to_markdown()


def test_risk_flag_first_time_applicant():
    kb = _kb()
    case = Case(case_id="c4", contact_id="u1", channel="t", visa_category="standard_visitor", stage=Stage.REVIEW)
    case.profile = {"first_time": "是", "duration": "两周"}
    case.ensure_document(
        DocumentItem(doc_id="doc-passport", name="有效护照", required=True, status=DocStatus.VALIDATED)
    )
    report = build_report(case, kb)
    assert any("资产" in r for r in report.risks)
