"""Agent 端到端测试：StubProvider + AgentCore + ConversationManager（内存库）。

覆盖：类别识别、建档、筛查、材料收集/校验、失败重做、FAQ、状态查询、交付。
"""

from __future__ import annotations

import pytest

from ukvisa_agent.agent.core import AgentCore, stub_factory
from ukvisa_agent.knowledge.loader import default_knowledge_dir, load_knowledge_base
from ukvisa_agent.models import DocStatus, Stage
from ukvisa_agent.orchestrator.manager import ConversationManager
from ukvisa_agent.orchestrator.store import SessionStore

CONTACT = "test-user"


@pytest.fixture()
def manager():
    kb = load_knowledge_base(default_knowledge_dir())
    store = SessionStore(":memory:")
    agent = AgentCore(provider_factory=stub_factory(kb), knowledge=kb)
    return ConversationManager(agent=agent, store=store)


def _say(manager, text):
    return "\n".join(manager.handle_message(CONTACT, text, channel="test"))


def _case(manager):
    return manager.get_case(CONTACT, channel="test")


def test_category_selection(manager):
    reply = _say(manager, "我想去英国旅游两周")
    assert "签证" in reply and "目的" in reply
    assert _case(manager).visa_category == "standard_visitor"
    assert _case(manager).stage == Stage.PROFILE


def test_full_happy_path_delivers_report(manager):
    turns = [
        "我想去英国旅游两周",
        "旅游观光",
        "两周",
        "下个月10号到24号",
        "在职员工",
        "我在科技公司做工程师",
        "月收入两万左右",
        "第一次申请",
        "符合",  # el-01
        "符合",  # el-02
        "符合",  # el-03
        "有",  # 护照
        "是",  # chk-pass-01
        "有",  # 资金
        "是",  # chk-fin-01
        "足够",  # chk-fin-02
        "是",  # chk-fin-03
        "有",  # 在职
        "有",  # chk-emp-01
        "相符",  # chk-emp-02
        "有",  # 行程
        "有",  # chk-itn-01
        "确认",
    ]
    for t in turns:
        _say(manager, t)

    case = _case(manager)
    assert case.stage == Stage.DELIVERED
    for doc_id in ("doc-passport", "doc-finance", "doc-employment", "doc-itinerary"):
        assert case.get_document(doc_id).status == DocStatus.VALIDATED, doc_id
    assert case.report_path and case.report_path.endswith(".md")


def test_check_failure_triggers_redo(manager):
    turns = [
        "去英国旅游",
        "旅游",
        "一周",
        "下个月",
        "在职",
        "公司",
        "两万",
        "第一次",
        "符合",
        "符合",
        "符合",
        "有",  # 护照
        "是",  # chk-pass-01
        "有",  # 资金
        "不是，流水是一个月前的",  # chk-fin-01 失败 → invalid
        "好的，我重新打印了",  # 重新收集
        "是",  # chk-fin-01 重过
        "够",  # chk-fin-02
        "是",  # chk-fin-03
        "有",  # 在职
        "有",
        "相符",
        "有",
        "有",
        "确认",
    ]
    for t in turns:
        _say(manager, t)

    case = _case(manager)
    assert case.stage == Stage.DELIVERED
    finance = case.get_document("doc-finance")
    assert finance.status == DocStatus.VALIDATED
    assert finance.checks["chk-fin-01"].passed is True
    # 校验失败被工具日志记录（可审计）
    assert any("record_check" in e["tool"] for e in case.tool_log)


def test_faq_mid_conversation(manager):
    _say(manager, "出签要多久？")
    reply = _say(manager, "我想去英国旅游")
    assert "目的" in reply
    _say(manager, "旅游")
    reply = _say(manager, "出签需要多久？")  # 对话中问 FAQ
    assert "3 周" in reply


def test_status_query_shows_gaps(manager):
    turns = [
        "去英国旅游", "旅游", "两周", "下个月", "在职", "公司",
        "两万", "第一次", "符合", "符合", "符合", "有", "是",
    ]
    for t in turns:
        _say(manager, t)
    reply = _say(manager, "还缺什么材料？")
    assert "资金证明" in reply and "在职" in reply


def test_no_eligibility_documents_without_category(manager):
    reply = _say(manager, "你好")
    assert "哪种签证" in reply
    assert _case(manager).visa_category is None


def test_session_persistence(tmp_path):
    """SessionStore 持久化：重开 store 后 case 仍在。"""
    kb = load_knowledge_base(default_knowledge_dir())
    db = str(tmp_path / "sessions.db")
    store1 = SessionStore(db)
    agent = AgentCore(provider_factory=stub_factory(kb), knowledge=kb)
    m1 = ConversationManager(agent=agent, store=store1)
    m1.handle_message(CONTACT, "我想去英国旅游两周", channel="persist")

    store2 = SessionStore(db)
    m2 = ConversationManager(agent=AgentCore(provider_factory=stub_factory(kb), knowledge=kb), store=store2)
    case = m2.get_case(CONTACT, channel="persist")
    assert case is not None and case.visa_category == "standard_visitor"
    # 继续对话
    reply = m2.handle_message(CONTACT, "旅游观光", channel="persist")
    assert any("停留" in r for r in reply)
