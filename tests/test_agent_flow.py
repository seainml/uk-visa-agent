"""Agent 端到端测试：StubProvider + AgentCore + ConversationManager（内存库）。

覆盖：类别识别、建档、筛查、材料收集/校验、失败重做、FAQ、状态查询、交付。
"""

from __future__ import annotations

import pytest

from ukvisa_agent.agent.core import AgentCore, stub_factory
from ukvisa_agent.knowledge.loader import default_knowledge_dir, load_knowledge_base
from ukvisa_agent.models import Case, DocStatus, Stage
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


# ---------- P1-8：agentic loop（tool_calls 分支）测试 ----------

class FakeToolProvider:
    """模拟真实 LLM：首轮返回工具调用，下一轮返回最终文本（覆盖 AgentCore 循环）。"""

    def __init__(self):
        self.calls = 0

    def generate(self, system, messages, tools):
        self.calls += 1
        if self.calls == 1:
            from ukvisa_agent.llm.base import LLMResult, ToolCall

            return LLMResult(
                text=None,
                tool_calls=[
                    ToolCall(id="tc-1", name="select_category", arguments={"category_id": "standard_visitor"})
                ],
            )
        # 第二轮：对话中已有 assistant tool_calls 消息与 tool 结果
        assert any(m.get("role") == "tool" for m in messages), "tool 结果应已回填"
        has_tool_calls_msg = any(
            m.get("role") == "assistant" and m.get("tool_calls") for m in messages
        )
        assert has_tool_calls_msg, "assistant tool_calls 应已回填"
        from ukvisa_agent.llm.base import LLMResult

        return LLMResult(text="好的，已为您选择标准访客签证。", tool_calls=None)


def test_agentic_loop_executes_tool_calls():
    """FakeProvider 返回工具调用 → AgentCore 执行并回填 → 二次生成取最终文本。"""

    kb = load_knowledge_base(default_knowledge_dir())
    fake = FakeToolProvider()
    store = SessionStore(":memory:")
    agent = AgentCore(provider_factory=lambda case: fake, knowledge=kb)
    manager = ConversationManager(agent=agent, store=store)

    replies = manager.handle_message(CONTACT, "你好，我想去英国旅游", channel="loop")
    assert fake.calls == 2
    assert any("标准访客" in r for r in replies)
    case = manager.get_case(CONTACT, channel="loop")
    assert case.visa_category == "standard_visitor"
    assert any(e["tool"] == "select_category" for e in case.tool_log)


def test_llm_package_import_no_cycle():
    """llm 包可独立导入（P1-5 循环导入回归）。"""
    import importlib

    import ukvisa_agent.llm  # noqa: F401
    importlib.import_module("ukvisa_agent.llm.base")
    importlib.import_module("ukvisa_agent.llm.stub_provider")


# ---------- P1-1：yes/no 复合词回归 ----------

def test_yes_no_compound_words(manager):
    from ukvisa_agent.llm.stub_provider import StubProvider
    from ukvisa_agent.models import Case

    kb = load_knowledge_base(default_knowledge_dir())
    sp = StubProvider(kb, Case(case_id="x", contact_id="c", channel="t"))
    # "没问题" 语义为肯定
    assert sp._is_yes("没问题") and not sp._is_no("没问题")
    # "无法提供" 语义为否定（含肯定子串"提供"）
    assert sp._is_no("无法提供") and not sp._is_yes("无法提供")
    assert sp._is_no("没有提供") and not sp._is_yes("没有提供")


def test_eligibility_yes_not_flagged_false(manager):
    """P1-1：客户答"没问题"不得把资格筛查记为未通过。"""
    turns = ["去英国旅游", "旅游", "两周", "下个月", "在职", "公司", "两万", "第一次", "没问题", "没问题", "没问题"]
    for t in turns:
        _say(manager, t)
    case = _case(manager)
    assert all(v is True for v in case.eligibility.values()), case.eligibility


def test_refusal_twice_enters_review_with_gaps(manager):
    """P1-7：必填材料连续拒绝 2 次 → 标记暂缺 → 可带缺口进入 review 并交付。"""
    turns = [
        "去英国旅游", "旅游", "两周", "下个月", "在职", "公司", "两万", "第一次",
        "符合", "符合", "符合",
        "没有",  # 护照 拒 1
        "没有",  # 护照 拒 2 → 暂缺，转下一份
        "有", "是",  # 资金
        "是", "足够", "是",
        "有", "有", "相符",
        "有", "有",
    ]
    for t in turns:
        _say(manager, t)
    case = _case(manager)
    assert case.stage == Stage.REVIEW
    assert "暂缺" in (case.get_document("doc-passport").notes or "")
    # 带缺口交付
    _say(manager, "确认")
    case = _case(manager)
    assert case.stage == Stage.DELIVERED
    assert case.report_path
    import pathlib

    report = pathlib.Path(case.report_path).read_text(encoding="utf-8")
    assert "有效护照" in report and "暂缺" in report or "缺口" in report


# ---------- 专家介入（human handoff） ----------

def test_human_handoff_request(manager):
    """客户要求转人工 → case.human_handoff=True，回复告知转接。"""
    _say(manager, "你好，我想申请去英国旅游两周")
    reply = _say(manager, "我想转人工，找个真人顾问")
    assert "人工顾问" in reply
    case = _case(manager)
    assert case.human_handoff is True


def test_human_handoff_mid_documents(manager):
    """材料收集阶段中途转人工，进度保留且标记待人工跟进。"""
    turns = ["去英国旅游", "旅游", "两周", "下个月", "在职", "公司", "两万", "第一次",
             "符合", "符合", "符合", "有"]
    for t in turns:
        _say(manager, t)
    case = _case(manager)
    assert case.stage == Stage.DOCUMENTS
    _say(manager, "人工介入")
    case = _case(manager)
    assert case.human_handoff is True
    assert case.visa_category == "standard_visitor"  # 进度保留


# ---------- 学生入境时间风险识别（知识驱动） ----------

def test_entry_gap_risk_detected():
    """9 月入境 + 春季开学：资格筛查识别 el-st-06 未通过，报告含风险文案。"""
    kb = load_knowledge_base(default_knowledge_dir())
    store = SessionStore(":memory:")
    manager = ConversationManager(AgentCore(provider_factory=stub_factory(kb), knowledge=kb), store=store)
    turns = [
        "我想申请去英国读硕士", "伦敦大学学院", "已获得", "硕士",
        "学费加住宿一年四万英镑", "存了四十五万，三个月", "雅思 6.5", "无签证",
        "九月份入境", "春季才开学",
        "符合", "符合", "符合", "符合", "符合",
        "不符合，间隔四个月",  # el-st-06
        "有", "是", "有", "有", "是", "是",
        "有", "是", "够", "是",
        "有", "是", "是",
        "有", "是", "是",
        "有", "是", "是",
        "确认",
    ]
    for t in turns:
        manager.handle_message("entry-gap", t, channel="t")
    case = manager.get_case("entry-gap", channel="t")
    assert case.stage == Stage.DELIVERED
    assert case.eligibility.get("el-st-06") is False
    assert any("eligibility:el-st-06" in r for r in case.risks)
    report = __import__("pathlib").Path(case.report_path).read_text(encoding="utf-8")
    assert "提前入境" in report


# ---------- 纠偏兜底：声称记录但未调工具 → 自动重试 ----------

class ClaimNoToolProvider:
    """模拟 LLM：声称"我记录一下"但从不调用工具（复现用户反馈的 bug）。"""

    def __init__(self, fail_times: int = 1):
        self.calls = 0
        self.fail_times = fail_times

    def generate(self, system, messages, tools):
        self.calls += 1
        from ukvisa_agent.llm.base import LLMResult

        if self.calls <= self.fail_times:
            return LLMResult(text="好的，CAS 已经获得了，让我记录一下。")
        # 纠偏提示后：开始调用工具
        assert "纠偏" in system or self.calls > self.fail_times + 1
        return LLMResult(
            text="好的，CAS 已记录。请问您课程类型是什么？",
            tool_calls=[
                __import__("ukvisa_agent.llm.base", fromlist=["ToolCall"]).ToolCall(
                    id=f"tc-{self.calls}", name="update_profile", arguments={"field": "st-cas", "value": "已获得"}
                )
            ],
        )


def test_correction_guard_retries_when_claiming_record():
    """LLM 声称"记录一下"但未调工具 → AgentCore 纠偏重试并完成状态更新。"""
    kb = load_knowledge_base(default_knowledge_dir())
    provider = ClaimNoToolProvider(fail_times=1)
    agent = AgentCore(provider_factory=lambda case: provider, knowledge=kb)
    case = Case(case_id="cg", contact_id="cg", channel="t", visa_category="student_visa", stage=Stage.PROFILE)
    replies = agent.handle(case, "已获得")
    assert provider.calls >= 2  # 触发了一次纠偏重试
    assert case.profile.get("st-cas") == "已获得"  # 状态最终被记录
    assert any("CAS" in r for r in replies)


# ---------- 时间纠错：过去日期 ----------

def test_past_date_hint_detection():
    import datetime

    from ukvisa_agent.llm.stub_provider import past_date_hint

    today = datetime.date(2026, 8, 15)  # 固定"现在"=2026年8月
    assert past_date_hint("今年7月去", today) is not None      # 7月已过
    assert past_date_hint("2024年7月", today) is not None      # 明确过去
    assert past_date_hint("去年十月", today) is not None        # 去年
    assert past_date_hint("下个月10号", today) is None          # 相对未来
    assert past_date_hint("今年12月", today) is None            # 今年未来
    assert past_date_hint("明年3月", today) is None             # 明年
    assert past_date_hint("两周", today) is None                # 无日期线索


def test_profile_rejects_past_travel_date(manager):
    """客户说"今年7月去英国"（现在 8 月）→ 顾问先纠正，不记录错误日期。"""
    reply = _say(manager, "我想今年7月去英国旅游")
    # 类别选择后，建档先问 purpose；回答后 travel_dates 是日期字段
    _say(manager, "旅游观光")
    _say(manager, "两周")
    reply = _say(manager, "今年7月")  # travel_dates 回答过去日期
    assert "已经过去" in reply
    case = _case(manager)
    assert "travel_dates" not in case.profile  # 未记录错误值
    # 纠正后再记录
    reply = _say(manager, "哦对，改到12月")
    assert "travel_dates" in _case(manager).profile


# ---------- HybridProvider：确定性推进 + LLM 润色 ----------

class FakePolishLLM:
    """模拟润色 LLM：只返回固定润色文本。"""

    def generate(self, system, messages, tools):
        from ukvisa_agent.llm.base import LLMResult

        return LLMResult(text="好的，我们来聊聊您的签证需求。")

    def __init__(self):
        self.calls = 0
        self.last_system = ""

    def generate(self, system, messages, tools):  # noqa: F811
        from ukvisa_agent.llm.base import LLMResult

        self.calls += 1
        self.last_system = system
        return LLMResult(text="好的，我们来聊聊您的签证需求。")


def test_hybrid_provider_progresses_deterministically():
    """Hybrid：stub 保证推进（选类别→建档），LLM 只润色话术。"""
    from ukvisa_agent.llm.hybrid_provider import HybridProvider
    from ukvisa_agent.llm.stub_provider import StubProvider

    kb = load_knowledge_base(default_knowledge_dir())
    case = Case(case_id="hy", contact_id="h", channel="t")
    polish = FakePolishLLM()
    hybrid = HybridProvider(stub=StubProvider(kb, case), llm=polish)

    r1 = hybrid.generate("sys", [{"role": "user", "content": "我想申请去英国旅游两周"}], [])
    assert case.visa_category == "standard_visitor"  # 推进由 stub 保证
    assert case.stage == Stage.PROFILE
    assert r1.text.startswith("好的，我们来聊聊您的签证需求。")  # 话术为 LLM 润色
    assert r1.text.endswith("？")  # 且补回了草稿末尾的推进问题

    hybrid.generate("sys", [{"role": "user", "content": "旅游观光"}], [])
    assert case.profile.get("purpose") == "旅游观光"  # 逐字段推进


def test_hybrid_polish_leak_falls_back_to_draft():
    """润色泄漏元评论（"润色/草稿"等）→ 回退草稿原文，流程不中断。"""
    from ukvisa_agent.llm.hybrid_provider import HybridProvider
    from ukvisa_agent.llm.stub_provider import StubProvider

    class LeakyLLM:
        def generate(self, system, messages, tools):
            from ukvisa_agent.llm.base import LLMResult

            return LLMResult(text="根据您的要求，我润色如下：好的，已记录。")

    kb = load_knowledge_base(default_knowledge_dir())
    case = Case(case_id="hy2", contact_id="h", channel="t")
    hybrid = HybridProvider(stub=StubProvider(kb, case), llm=LeakyLLM())
    r = hybrid.generate("sys", [{"role": "user", "content": "你好"}], [])
    assert "润色" not in r.text  # 已回退草稿
    assert "签证" in r.text


def test_hybrid_keeps_trailing_question():
    """润色丢失草稿末尾问题 → 自动补回，避免客户下条消息错位记录。"""
    from ukvisa_agent.llm.hybrid_provider import _ensure_trailing_question

    draft = "好的，已记录。请问学校什么时候开学（课程开始日期）？"
    out = _ensure_trailing_question(draft, "好的，收到。")
    assert "学校什么时候开学" in out and out.endswith("？")
    # 润色已含问句则不动
    out2 = _ensure_trailing_question(draft, "好的，您这门课几月开学呢？")
    assert out2 == "好的，您这门课几月开学呢？"
