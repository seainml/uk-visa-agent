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
    assert kb.get("standard_visitor").version == "1.0.0"
    assert load_feedback(fb_path).status == "open"


def test_ingest_apply_bumps_version(tmp_path, knowledge_tmp):
    fb_path = _write_feedback(tmp_path)
    ingest_feedback(fb_path, knowledge_tmp, apply=True)

    kb = load_knowledge_base(knowledge_tmp)
    pkg = kb.get("standard_visitor")
    assert pkg.version == "1.0.1"
    assert pkg.changelog[0].version == "1.0.1"
    # FAQ 已追加
    assert any("外币" in f.q for f in pkg.faq)
    # check 已修正
    chk = next(c for c in kb.merged_checks("standard_visitor", "doc-finance") if c.id == "chk-fin-03")
    assert "汇率" in chk.fail_hint
    # 反馈已标记 applied
    assert load_feedback(fb_path).status == "applied"
    assert audit_feedback(tmp_path) == []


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
