"""进度可视化测试：三级结构（分类-阶段-状态）。"""

from __future__ import annotations

from ukvisa_agent.deliverable.progress import build_progress, render_html, render_text
from ukvisa_agent.knowledge.loader import default_knowledge_dir, load_knowledge_base
from ukvisa_agent.models import Case, CheckResult, DocStatus, DocumentItem, Stage


def _kb():
    return load_knowledge_base(default_knowledge_dir())


def _partial_case() -> Case:
    case = Case(case_id="c1", contact_id="u1", channel="t", visa_category="standard_visitor", stage=Stage.DOCUMENTS)
    case.profile = {"purpose": "旅游", "duration": "两周"}
    passport = DocumentItem(doc_id="doc-passport", name="有效护照", required=True, status=DocStatus.VALIDATED)
    passport.checks["chk-pass-01"] = CheckResult(check_id="chk-pass-01", passed=True)
    finance = DocumentItem(doc_id="doc-finance", name="资金证明", required=True, status=DocStatus.PENDING)
    case.ensure_document(passport)
    case.ensure_document(finance)
    return case


def test_progress_structure():
    p = build_progress(_partial_case(), _kb())
    assert p["category"]["id"] == "standard_visitor"
    assert p["stage"]["id"] == "documents"
    # 阶段状态：建档/筛查 done，材料 current，其后 pending
    statuses = {s["id"]: s["status"] for s in p["stages"]}
    assert statuses["profile"] == "done"
    assert statuses["screening"] == "done"
    assert statuses["documents"] == "current"
    assert statuses["delivered"] == "pending"
    # 材料状态
    docs = {d["doc_id"]: d["status"] for d in p["documents"]}
    assert docs["doc-passport"] == "validated"
    assert docs["doc-finance"] == "pending"
    assert p["summary"]["gaps"] == 1
    assert p["summary"]["docs_validated"] == 1


def test_progress_renderers():
    p = build_progress(_partial_case(), _kb())
    text = render_text(p)
    assert "材料收集与校验" in text and "还缺 1 份" in text
    html = render_html(p)
    assert "建档" in html and "材料" in html


def test_progress_human_handoff_flag():
    case = _partial_case()
    case.human_handoff = True
    p = build_progress(case, _kb())
    assert p["human_handoff"] is True
    assert "人工顾问" in render_text(p)


def test_progress_no_category():
    case = Case(case_id="c2", contact_id="u1", channel="t")
    p = build_progress(case, _kb())
    assert p["category"]["name"] == "未选择"
    assert p["stage"]["id"] == "profile"  # NEW 视为建档未开始


def test_status_label_stage_aware():
    """状态标注必须阶段感知：建档阶段不得显示"材料已齐"。"""
    kb = _kb()
    # 建档阶段（无材料）
    c1 = Case(case_id="s1", contact_id="u", channel="t", visa_category="standard_visitor", stage=Stage.PROFILE)
    label1 = build_progress(c1, kb)["status_label"]
    assert "尚未开始" in label1 and "已齐" not in label1
    # documents 阶段有缺口
    c2 = Case(case_id="s2", contact_id="u", channel="t", visa_category="standard_visitor", stage=Stage.DOCUMENTS)
    c2.ensure_document(DocumentItem(doc_id="doc-passport", name="有效护照", required=True))
    label2 = build_progress(c2, kb)["status_label"]
    assert "还差 1 份" in label2
    # delivered 带缺口
    c3 = Case(case_id="s3", contact_id="u", channel="t", visa_category="standard_visitor", stage=Stage.DELIVERED)
    c3.ensure_document(DocumentItem(doc_id="doc-passport", name="有效护照", required=True))
    label3 = build_progress(c3, kb)["status_label"]
    assert "已交付报告" in label3 and "待补" in label3
