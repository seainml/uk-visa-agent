"""知识层测试：加载、治理校验、引用合并、FAQ 检索。"""

from __future__ import annotations

import pytest

from ukvisa_agent.knowledge.loader import KnowledgeError, load_knowledge_base
from ukvisa_agent.knowledge.schema import KnowledgePackage, parse_package


@pytest.fixture(scope="module")
def kb():
    from ukvisa_agent.knowledge.loader import default_knowledge_dir

    return load_knowledge_base(default_knowledge_dir())


def test_all_packages_loaded(kb):
    assert set(kb.packages.keys()) == {
        "standard_visitor",
        "skilled_worker",
        "student_visa",
        "spouse_visa",
    }
    assert kb.common_rules is not None


def test_package_metadata(kb):
    pkg = kb.get("standard_visitor")
    assert pkg.changelog[0].version == pkg.version  # 版本与 changelog 一致
    assert pkg.review_status == "reviewed"
    assert pkg.changelog[0].version == pkg.version  # changelog 与版本一致
    assert pkg.summary


def test_required_documents_have_checks(kb):
    for cid in kb.packages:
        pkg = kb.get(cid)
        assert pkg.required_documents, f"{cid} 缺少材料清单"
        for doc in pkg.required_documents:
            if doc.required:
                # 必填材料要么有本地 checks，要么引用通用规则
                assert doc.checks or doc.refs, f"{cid}/{doc.id} 必填材料缺少校验项"


def test_merged_checks_resolves_refs(kb):
    checks = kb.merged_checks("skilled_worker", "doc-sw-finance")
    ids = [c.id for c in checks]
    # 本地 checks + 通用翻译规则被合并
    assert any("tr" in cid for cid in ids), f"应包含通用翻译规则, got {ids}"


def test_duplicate_check_id_rejected(tmp_path):
    from ukvisa_agent.knowledge.loader import _validate

    pkg = KnowledgePackage(
        id="x", name="x", version="1.0.0", last_reviewed="2025-01-01", review_status="reviewed"
    )
    from ukvisa_agent.knowledge.schema import KnowledgeCheck, KnowledgeDocument

    doc = KnowledgeDocument(
        id="d1",
        name="d1",
        checks=[KnowledgeCheck(id="dup", label="a", ask="a?"), KnowledgeCheck(id="dup", label="b", ask="b?")],
    )
    pkg.required_documents.append(doc)
    with pytest.raises(KnowledgeError, match="check id 重复"):
        _validate({"x": pkg})


def test_changelog_version_mismatch_rejected(tmp_path):
    from ukvisa_agent.knowledge.loader import _validate
    from ukvisa_agent.knowledge.schema import ChangelogEntry

    pkg = KnowledgePackage(
        id="y", name="y", version="2.0.0", last_reviewed="2025-01-01", review_status="reviewed"
    )
    pkg.changelog.append(ChangelogEntry(version="1.0.0", date="2025-01-01", change="old"))
    with pytest.raises(KnowledgeError, match="changelog"):
        _validate({"y": pkg})


def test_search_faq_chinese(kb):
    hits = kb.search_faq("出签要多久？", top_k=1)
    assert hits and "3 周" in hits[0].a


def test_search_faq_category_scoped(kb):
    hits = kb.search_faq("可以打工吗", category_id="student_visa", top_k=1)
    assert hits and "小时" in hits[0].a


def test_parse_package_missing_fields():
    with pytest.raises(KnowledgeError):
        parse_package("z", "z", "1.0.0", "2025-01-01", "invalid-status", {})
