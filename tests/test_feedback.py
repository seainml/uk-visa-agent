"""知识飞轮（反馈回路）测试：导出 → 审查 → dry-run → apply → 版本 bump。"""

from __future__ import annotations

import shutil

import pytest

from ukvisa_agent.knowledge.feedback import (
    audit_feedback,
    export_feedback,
    ingest_feedback,
    load_feedback,
)
from ukvisa_agent.knowledge.loader import load_knowledge_base
from ukvisa_agent.models import Case, Stage


def _make_case() -> Case:
    return Case(
        case_id="case-fb1",
        contact_id="u1",
        channel="cli",
        visa_category="standard_visitor",
        stage=Stage.DELIVERED,
        profile={"purpose": "旅游"},
        report_path="output/case-fb1/readiness_report.md",
    )


def test_export_and_audit(tmp_path):
    fb_path = export_feedback(_make_case(), tmp_path)
    assert fb_path.exists()
    fb = load_feedback(fb_path)
    assert fb.case_id == "case-fb1"
    assert fb.status == "open"
    assert audit_feedback(tmp_path) == [fb_path]


def test_ingest_dry_run_plans_changes(tmp_path, knowledge_tmp):
    fb_path = _write_feedback(tmp_path)
    plan = ingest_feedback(fb_path, knowledge_tmp, apply=False)
    faq_adds = [p for p in plan if p["type"] == "faq_add"]
    check_fixes = [p for p in plan if p["type"] == "check_fix"]
    assert len(faq_adds) == 1
    assert faq_adds[0]["q"] == "外币账户流水可以用吗？"
    assert len(check_fixes) == 1
    assert check_fixes[0]["check_id"] == "chk-fin-03"
    assert "汇率" in check_fixes[0]["new_value"]

    # dry-run 不写文件
    kb = load_knowledge_base(knowledge_tmp)
    assert kb.get("standard_visitor").version == load_knowledge_base(knowledge_tmp).get("standard_visitor").version
    assert load_feedback(fb_path).status == "open"


def test_ingest_apply_bumps_version(tmp_path, knowledge_tmp):
    fb_path = _write_feedback(tmp_path)
    ingest_feedback(fb_path, knowledge_tmp, apply=True)

    kb = load_knowledge_base(knowledge_tmp)
    pkg = kb.get("standard_visitor")
    parts = pkg.version.split(".")
    assert int(parts[2]) >= 1
    assert pkg.changelog[0].version == pkg.version  # bump 后 changelog 首条与版本一致
    # FAQ 已追加
    assert any("外币" in f.q for f in pkg.faq)
    # check 已修正
    chk = next(c for c in kb.merged_checks("standard_visitor", "doc-finance") if c.id == "chk-fin-03")
    assert "汇率" in chk.fail_hint
    # 反馈已标记 applied
    assert load_feedback(fb_path).status == "applied"
    assert audit_feedback(tmp_path) == []


def test_ingest_supports_eligibility_and_risk_fix(tmp_path, knowledge_tmp):
    """P1-9：eligibility_fix / risk_fix 两种 correction 类型可应用。"""
    import yaml

    raw = {
        "schema_version": 1,
        "case_id": "case-fb2",
        "category": "standard_visitor",
        "severity": "rule_error",
        "root_cause": "资格筛查话术需更新",
        "excerpt": "",
        "status": "open",
        "author": "expert-li",
        "corrections": [
            {
                "type": "eligibility_fix",
                "rule_id": "el-02",
                "field": "fail_hint",
                "value": "如目的为工作或长期学习，需申请对应工作/学生签证；商务目的需附邀请函。",
            },
            {
                "type": "risk_fix",
                "risk_id": "rf-01",
                "field": "note",
                "value": "首次申请且无出境记录，建议提供更多资产证明、在职证明与家庭约束力材料。",
            },
        ],
    }
    p = tmp_path / "feedback2.yaml"
    p.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8")

    plan = ingest_feedback(str(p), knowledge_tmp, apply=True)
    assert any(i["type"] == "eligibility_fix" for i in plan)
    assert any(i["type"] == "risk_fix" for i in plan)

    kb = load_knowledge_base(knowledge_tmp)
    pkg = kb.get("standard_visitor")
    el02 = next(r for r in pkg.eligibility if r.id == "el-02")
    assert "商务目的" in el02.fail_hint
    rf01 = next(f for f in pkg.risk_flags if f.id == "rf-01")
    assert "家庭约束力" in rf01.note
    assert load_feedback(p).status == "applied"


def test_ingest_with_errors_keeps_feedback_open(tmp_path, knowledge_tmp):
    """P1-6：correction 引用不存在的 doc 时，反馈保持 open（纠正意见不丢失）。"""
    import yaml

    raw = {
        "schema_version": 1,
        "case_id": "case-fb3",
        "category": "standard_visitor",
        "severity": "rule_error",
        "root_cause": "引用了不存在的材料",
        "excerpt": "",
        "status": "open",
        "author": "expert-wang",
        "corrections": [
            {
                "type": "check_fix",
                "doc_id": "doc-does-not-exist",
                "check_id": "chk-x",
                "field": "fail_hint",
                "value": "x",
            }
        ],
    }
    p = tmp_path / "feedback3.yaml"
    p.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8")

    plan = ingest_feedback(str(p), knowledge_tmp, apply=True)
    assert any(i["type"] == "error" for i in plan)
    assert load_feedback(p).status == "open"  # 未被标记 applied
    assert audit_feedback(tmp_path) == [p]


def _write_feedback(tmp_path) -> str:
    from ukvisa_agent.knowledge.feedback import FEEDBACK_SCHEMA

    raw = {
        "schema_version": FEEDBACK_SCHEMA,
        "case_id": "case-fb1",
        "category": "standard_visitor",
        "severity": "info_missing",
        "root_cause": "客户咨询外币流水，知识库缺少对应指引",
        "excerpt": "客户：美元账户流水可以吗？",
        "status": "open",
        "author": "expert-zhang",
        "corrections": [
            {
                "type": "faq_add",
                "q": "外币账户流水可以用吗？",
                "a": "可以，但需换算为英镑并附汇率说明，流水仍需在 31 天内开具。",
                "keywords": ["外币", "美元", "汇率"],
            },
            {
                "type": "check_fix",
                "doc_id": "doc-finance",
                "check_id": "chk-fin-03",
                "field": "fail_hint",
                "value": "临期大额转入容易被质疑，建议提供 6 个月以上的稳定流水；外币账户请附汇率换算说明。",
            },
        ],
    }
    import yaml

    p = tmp_path / "feedback1.yaml"
    p.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return str(p)


@pytest.fixture()
def knowledge_tmp(tmp_path):
    """把真实知识包复制到临时目录，避免测试污染仓库知识库。"""
    from ukvisa_agent.knowledge.loader import default_knowledge_dir

    src = default_knowledge_dir()
    dst = tmp_path / "knowledge"
    shutil.copytree(src, dst)
    return dst
