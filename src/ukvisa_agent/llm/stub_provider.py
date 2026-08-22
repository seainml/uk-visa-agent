"""StubProvider —— 确定性对话策略（无 API key 时的全链路实现）。

它不是"假数据"，而是一套明确编码的顾问对话策略：
- 状态变更走与真实 LLM 完全相同的工具实现（tools.execute_tool），保证行为一致；
- 基于 case 状态机 + 知识包驱动决策：建档 → 筛查 → 材料收集/校验 → 汇总 → 交付；
- 意图识别用关键词启发式，规则与话术全部来自知识包。

与 OpenAIProvider 的差异：stub 在单次 generate 内完成「状态变更 + 回复生成」，
而 OpenAI 走 AgentCore 的 agentic loop（多轮工具往返）。两者最终状态语义一致。

用途：CI 测试、评测、本地演示、无 key 环境。
"""

from __future__ import annotations

import datetime as _dt
import re
from typing import Any

from ..knowledge.loader import KnowledgeBase
from ..llm.base import LLMResult, ToolCall
from ..models import Case, DocStatus, Stage

# ---------- 意图启发式 ----------

_MONTH_NAMES = {
    "一月": 1, "二月": 2, "三月": 3, "四月": 4, "五月": 5, "六月": 6,
    "七月": 7, "八月": 8, "九月": 9, "十月": 10, "十一月": 11, "十二月": 12,
    "1月": 1, "2月": 2, "3月": 3, "4月": 4, "5月": 5, "6月": 6,
    "7月": 7, "8月": 8, "9月": 9, "10月": 10, "11月": 11, "12月": 12,
}
_SEASON_MONTHS = {"春": 3, "夏": 6, "秋": 9, "冬": 12}


def _last_user_text(messages: list[dict[str, Any]]) -> str:
    for m in reversed(messages):
        if m.get("role") == "user":
            return m.get("text") or m.get("content") or ""
    return ""


def _month_of(text: str) -> int | None:
    """从自由文本中启发式提取月份（1-12）；无法识别返回 None。

    注意按名称长度降序匹配，避免"12月"被子串"2月"误命中。
    """
    for name, m in sorted(_MONTH_NAMES.items(), key=lambda kv: -len(kv[0])):
        if name in text:
            return m
    for season, m in _SEASON_MONTHS.items():
        if season in text:
            return m
    return None


def past_date_hint(text: str, today: _dt.date | None = None) -> str | None:
    """检测文本中的明确过去日期（如现在 8 月却说"今年 7 月去"），返回纠错文案。

    只在年份可判定时提示（显式年份 / "今年" / "去年"），避免误伤
    "春季才开学"这类指向下一学年的表述；"下个月/下月/下个/明年"视为未来。
    """
    today = today or _dt.date.today()
    t = text.strip()
    if not t or any(k in t for k in ("下个月", "下月", "下个", "以后", "明年")):
        return None
    month = _month_of(t)
    if month is None:
        return None
    year: int | None = None
    m = re.search(r"(20\d{2})年", t)
    if m:
        year = int(m.group(1))
    elif "去年" in t:
        year = today.year - 1
    elif "今年" in t:
        year = today.year
    if year is None:
        return None  # 无明确年份（如裸"7月"），不判过去
    if (year, month) < (today.year, today.month):
        return (
            f"⚠️ 您提到的 {year} 年 {month} 月已经过去了（现在是 {today.year} 年 {today.month} 月）。"
            "请确认出行/入境日期是否正确？"
        )
    return None


def is_date_field(field_id: str, ask: str) -> bool:
    """判断建档字段是否为日期类字段（出行/入境/开学等）。"""
    return any(k in field_id.lower() for k in ("date", "entry", "travel")) or any(
        k in ask for k in ("日期", "入境", "出行", "什么时候")
    )

CATEGORY_KEYWORDS: dict[str, list[str]] = {
    "standard_visitor": ["旅游", "访客", "探亲", "度假", "standard", "visitor"],
    "skilled_worker": ["工作", "工签", "雇主", "offer", "sponsor", "工作签证"],
    "student_visa": ["学生", "留学", "读书", "硕士", "本科", "研究生", "cas", "学校", "study", "课程", "读"],
    "spouse_visa": ["配偶", "伴侣", "结婚", "老婆", "老公", "丈夫", "妻子", "husband", "wife", "spouse"],
}

YES_WORDS = (
    "是", "有", "好的", "好", "可以", "没问题", "对", "嗯", "提供",
    "ok", "okay", "yes", "确认", "已", "办了", "符合",
)
NO_WORDS = ("没有", "不是", "否", "不行", "不能", "还没", "暂无", "不", "no", "未", "没", "不符合", "无法", "难以")
# 含否定子串但语义为肯定的复合词（先于 NO 判定）
NO_SUBSTRING_BUT_YES = ("没问题", "没关系", "不麻烦")
# 含肯定子串但语义为否定的复合词（先于 YES 判定）
YES_SUBSTRING_BUT_NO = ("无法提供", "难以提供", "没有提供", "尚未提供", "未能提供")
GAP_WORDS = ("缺", "还差", "清单", "进度", "还缺", "报告", "材料都", "齐了", "齐吗", "status")
FAKE_ASK_WORDS = ("？", "吗", "多少", "多久", "怎么", "能", "需要", "费用", "可以吗", "如何", "啥")
HANDOFF_WORDS = ("人工", "真人", "转人工", "人工顾问", "人工客服", "顾问介入", "找个人", "人工介入")


def _tokenize(text: str) -> set[str]:
    return set(re.findall(r"[\w\u4e00-\u9fff]+", text.lower()))


class StubProvider:
    def __init__(self, knowledge: KnowledgeBase, case: Case):
        self.kb = knowledge
        self.case = case
        self._tool_seq = 0

    # ---- LLMProvider 协议 ----
    def generate(
        self,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResult:
        user_text = _last_user_text(messages)
        return LLMResult(text=self._decide(user_text), tool_calls=None)

    def decide_text(self, user_text: str) -> str:
        """公开决策入口：确定性推进（内部执行工具更新状态）并返回回复草稿。

        供 HybridProvider 使用：状态机推进由 stub 保证，LLM 只润色话术。
        """
        return self._decide(user_text)

    # ---- 工具执行（复用与真实 LLM 相同的工具实现） ----
    def _exec(self, name: str, args: dict[str, Any]) -> str:
        # 惰性导入：避免 llm ↔ agent 包级循环导入
        from ..agent.tools import execute_tool

        self._tool_seq += 1
        return execute_tool(self.case, self.kb, ToolCall(id=f"stub-{self._tool_seq}", name=name, arguments=args))

    # ---- 决策主逻辑 ----
    def _decide(self, text: str) -> str:
        case = self.case
        t = (text or "").strip()

        if not t:
            return "您好，我是英国签证顾问。请问您想申请哪种签证？"

        # 1) 问候/寒暄
        if t in ("你好", "您好", "hi", "hello", "在吗", "哈喽", "hey"):
            return (
                "您好！我是英国签证顾问，可以帮您准备签证申请材料。"
                "请问您计划申请哪种签证：旅游（标准访客）、工作、留学还是配偶签证？"
            )

        # 2) 专家介入请求（任何时候可触发）
        if any(w in t for w in HANDOFF_WORDS):
            self._exec("request_human_handoff", {"reason": t})
            return (
                "好的，已为您转接人工顾问。您的对话与材料进度已完整保留，"
                "人工顾问将尽快与您联系跟进。感谢您的耐心！"
            )

        # 3) FAQ / 流程问题（任何时候可回答，不推进流程）
        faq_hits = self.kb.search_faq(t, case.visa_category, top_k=1)
        if faq_hits and self._looks_like_question(t):
            return faq_hits[0].a

        # 4) 状态/缺口查询
        if any(w in t for w in GAP_WORDS):
            return self._status_summary()

        # 5) 未选择类别
        if not case.visa_category:
            cat = self._detect_category(t)
            if cat:
                self._exec("select_category", {"category_id": cat})
                pkg = self.kb.get(cat)
                first = pkg.profile_fields[0]
                case.pending = {"action": "ask_profile", "field": first.id}
                return f"好的，为您办理{pkg.name}。首先了解一下基本情况：{first.ask}"
            return "请问您想申请哪种签证？旅游（标准访客）、工作、留学还是配偶签证？"

        # 5) 阶段驱动
        stage = case.stage
        if stage == Stage.PROFILE:
            return self._on_profile(t)
        if stage == Stage.SCREENING:
            return self._on_screening(t)
        if stage == Stage.DOCUMENTS:
            return self._on_documents(t)
        if stage == Stage.REVIEW:
            return self._on_review(t)
        if stage == Stage.DELIVERED:
            return f"您的申请就绪报告已生成：{case.report_path}。还有其他签证问题可以随时问我。"

        # NEW：有类别但 stage 未推进（防御）
        pkg = self.kb.get(case.visa_category)
        first = pkg.profile_fields[0]
        case.pending = {"action": "ask_profile", "field": first.id}
        return first.ask

    # ---- 各阶段处理 ----
    def _on_profile(self, t: str) -> str:
        case = self.case
        pkg = self.kb.get(case.visa_category)
        pending = case.pending

        if not pending or pending.get("action") != "ask_profile":
            field = self._first_unfilled(pkg)
            if field is None:
                return self._to_screening()
            case.pending = {"action": "ask_profile", "field": field.id}
            return field.ask

        field_id = pending["field"]
        field_def = next((f for f in pkg.profile_fields if f.id == field_id), None)
        # 时间纠错：日期类字段回答为过去时间（如 8 月说今年 7 月去）→ 不记录，请客户确认
        if field_def is not None and is_date_field(field_def.id, field_def.ask):
            hint = past_date_hint(t)
            if hint:
                return hint  # pending 保持当前字段，等客户纠正后再记录
        self._exec("update_profile", {"field": field_id, "value": t})
        next_field = self._first_unfilled(pkg, skip=field_id)
        if next_field is None:
            case.pending = None
            return self._to_screening()
        case.pending = {"action": "ask_profile", "field": next_field.id}
        return next_field.ask

    def _to_screening(self) -> str:
        case = self.case
        pkg = self.kb.get(case.visa_category)
        self._exec("set_stage", {"stage": "screening"})
        if pkg.eligibility:
            first = pkg.eligibility[0]
            case.pending = {"action": "ask_eligibility", "rule_id": first.id}
            return f"基本情况已记录。接下来做几个资格确认：{first.question}？{first.accept}，您符合吗？"
        return self._to_documents()

    def _on_screening(self, t: str) -> str:
        case = self.case
        pkg = self.kb.get(case.visa_category)
        pending = case.pending

        if not pending or pending.get("action") != "ask_eligibility":
            rule = self._first_unanswered_eligibility()
            if rule is None:
                return self._to_documents()
            case.pending = {"action": "ask_eligibility", "rule_id": rule.id}
            return f"{rule.question}？{rule.accept}，您符合吗？"

        rule_id = pending["rule_id"]
        rule = next((r for r in pkg.eligibility if r.id == rule_id), None)
        passed = self._yes_no(t, default=True)
        self._exec("set_eligibility", {"rule_id": rule_id, "passed": passed})
        reply = "好的，已记录。"
        if not passed and rule:
            reply += f" ⚠️ {rule.fail_hint}"
            self._maybe_risk(rule_id)

        next_rule = self._first_unanswered_eligibility(rule_id)
        if next_rule is None:
            case.pending = None
            # 保留本条 fail_hint（若未通过），再进入材料阶段
            return reply + " " + self._to_documents()
        case.pending = {"action": "ask_eligibility", "rule_id": next_rule.id}
        return reply + f" {next_rule.question}？{next_rule.accept}，您符合吗？"

    def _to_documents(self) -> str:
        self._exec("set_stage", {"stage": "documents"})
        return self._ask_next_document()

    def _on_documents(self, t: str) -> str:
        case = self.case
        pkg = self.kb.get(case.visa_category)
        pending = case.pending or {}

        # 客户主动补充可选材料（如邀请函）
        opt = self._match_optional_doc(t)
        if opt and not pending:
            case.ensure_document(self._doc_item(opt))
            case.pending = {"action": "ask_doc", "doc_id": opt.id}
            return f"好的，收到。请提供：{opt.name}。{opt.notes}"

        if pending.get("action") == "ask_doc":
            doc_id = pending["doc_id"]
            doc = pkg.doc_by_id(doc_id)
            if doc is None:
                return self._ask_next_document()
            if self._is_yes(t):
                self._exec("update_document", {"doc_id": doc_id, "status": "collected"})
                checks = self.kb.merged_checks(case.visa_category, doc_id)
                if not checks:
                    self._exec("update_document", {"doc_id": doc_id, "status": "validated"})
                    case.pending = None
                    return self._after_doc_done(note=f"好的，{doc.name}已确认。")
                first = checks[0]
                case.pending = {"action": "ask_check", "doc_id": doc_id, "check_id": first.id}
                return f"好的，已登记{doc.name}。请您确认：{first.ask}"
            if self._is_no(t):
                # 拒绝计数：同一份材料被拒 2 次 → 标记「暂缺」并跳过，避免死锁
                refusals = int(pending.get("refusals", 0)) + 1
                if refusals >= 2:
                    item = case.get_document(doc_id)
                    if item:
                        item.notes = "暂缺（客户暂无法提供）"
                    case.pending = None
                    return self._after_doc_done(note=f"好的，{doc.name}先记为暂缺，我们继续其他材料。")
                case.pending = {"action": "ask_doc", "doc_id": doc_id, "refusals": refusals}
                return f"好的，{doc.name}先记下。我们继续其他材料，之后您可以随时补充。"
            return f"请问 {doc.name} 您现在可以提供吗？（回复“有/可以提供”或“没有/暂无”）"

        if pending.get("action") == "ask_check":
            doc_id, check_id = pending["doc_id"], pending["check_id"]
            doc = pkg.doc_by_id(doc_id)
            checks = self.kb.merged_checks(case.visa_category, doc_id)
            check = next((c for c in checks if c.id == check_id), None)
            passed = self._yes_no(t, default=True)
            self._exec("record_check", {"doc_id": doc_id, "check_id": check_id, "passed": passed})

            if not passed:
                self._exec("update_document", {"doc_id": doc_id, "status": "invalid"})
                case.pending = {"action": "ask_doc", "doc_id": doc_id}
                hint = check.fail_hint if check else "请按指引重新准备这份材料。"
                return f"这个需要注意：{hint} 请重新准备后告诉我，我们再核对一次。"

            try:
                idx = next(i for i, c in enumerate(checks) if c.id == check_id)
            except StopIteration:
                # 知识包变更导致 pending 的 check 已不存在：按整份材料完成处理
                self._exec("update_document", {"doc_id": doc_id, "status": "validated"})
                case.pending = None
                return self._after_doc_done(note=f"好的，{doc.name}校验通过。")
            if idx + 1 < len(checks):
                nxt = checks[idx + 1]
                case.pending = {"action": "ask_check", "doc_id": doc_id, "check_id": nxt.id}
                return f"好的。下一条：{nxt.ask}"
            self._exec("update_document", {"doc_id": doc_id, "status": "validated"})
            case.pending = None
            return self._after_doc_done(note=f"好的，{doc.name}校验通过。")

        # 无 pending：问下一份材料
        return self._ask_next_document()

    def _after_doc_done(self, note: str = "") -> str:
        case = self.case
        required = [d for d in case.documents.values() if d.required]
        if required and all(d.status == DocStatus.VALIDATED for d in required):
            case.pending = None
            self._exec("set_stage", {"stage": "review"})
            return note + "太棒了！所有必填材料都已校验通过。我为您汇总确认一下，没问题的话就为您生成申请就绪报告。"
        next_doc = self._next_required_doc()
        if next_doc is not None:
            case.pending = {"action": "ask_doc", "doc_id": next_doc.doc_id}
            return note + f"接下来需要：{next_doc.name}。{next_doc.notes or '请问您有这份材料吗？'}"
        # 所有已问过但仍未 validated → 进入 review 汇总缺口
        case.pending = None
        self._exec("set_stage", {"stage": "review"})
        return note + "材料收集暂告一段落。我为您汇总当前进度和缺口。"

    def _ask_next_document(self) -> str:
        case = self.case
        next_doc = self._next_required_doc()
        if next_doc is None:
            case.pending = None
            self._exec("set_stage", {"stage": "review"})
            return "材料已全部处理完毕。我为您汇总确认。"
        case.pending = {"action": "ask_doc", "doc_id": next_doc.doc_id}
        return f"接下来需要准备：{next_doc.name}。{next_doc.notes or ''}请问您有这份材料吗？"

    def _on_review(self, t: str) -> str:
        case = self.case
        required = [d for d in case.documents.values() if d.required]
        gaps = [d for d in required if d.status != DocStatus.VALIDATED]
        # 剩余缺口全部为「暂缺」时，允许带缺口交付（报告会列出缺口与行动项）
        gaps_all_deferred = bool(gaps) and all("暂缺" in (d.notes or "") for d in gaps)

        if self._is_yes(t):
            if gaps and not gaps_all_deferred:
                self._exec("set_stage", {"stage": "documents"})
                return self._ask_next_document()
            self._exec("finish_report", {})
            return "好的，正在为您生成申请就绪报告……"

        if any(w in t for w in GAP_WORDS):
            return self._status_summary()

        return "请确认以上材料是否无误？回复“确认”我将为您生成最终报告；如有需要补充或调整的材料，请直接告诉我。"

    # ---- 辅助 ----
    def _first_unfilled(self, pkg, skip: str | None = None):
        for f in pkg.profile_fields:
            if f.id == skip:
                continue
            if f.id not in self.case.profile:
                return f
        return None

    def _first_unanswered_eligibility(self, skip: str | None = None):
        pkg = self.kb.get(self.case.visa_category)
        for r in pkg.eligibility:
            if r.id == skip:
                continue
            if r.id not in self.case.eligibility:
                return r
        return None

    def _next_required_doc(self):
        case = self.case
        for d in case.documents.values():
            if d.required and d.status != DocStatus.VALIDATED and "暂缺" not in (d.notes or ""):
                return d
        return None

    def _doc_item(self, doc):
        from ..models import DocumentItem

        return DocumentItem(doc_id=doc.id, name=doc.name, required=doc.required)

    def _match_optional_doc(self, t: str):
        """匹配可选材料关键词（如邀请函）。"""
        pkg = self.kb.get(self.case.visa_category)
        for doc in pkg.required_documents:
            if doc.required or doc.id in self.case.documents:
                continue
            if doc.id in t or doc.name[:2] in t:
                return doc
        return None

    def _maybe_risk(self, rule_id: str) -> None:
        if rule_id and rule_id not in self.case.risks:
            self.case.risks.append(f"eligibility:{rule_id}")

    def _status_summary(self) -> str:
        case = self.case
        lines = ["📋 当前材料进度："]
        for d in case.documents.values():
            mark = {"validated": "✅", "collected": "📥", "invalid": "⚠️", "pending": "⬜"}.get(d.status.value, "⬜")
            lines.append(f"{mark} {d.name}（{d.status.value}）")
        gaps = [d for d in case.documents.values() if d.status != DocStatus.VALIDATED and d.required]
        if gaps:
            lines.append(f"\n还缺 {len(gaps)} 份必填材料：{'、'.join(d.name for d in gaps)}")
        else:
            lines.append("\n所有必填材料已就绪！")
        if case.risks:
            lines.append("\n⚠️ 风险提示：")
            lines.extend(f"- {r}" for r in case.risks)
        return "\n".join(lines)

    # ---- 文本分类 ----
    # 强信号词加权，避免"老公在英国工作"被误判为工签（P2-19）
    STRONG_CATEGORY_WORDS = {
        "老公": 3, "老婆": 3, "丈夫": 3, "妻子": 3, "配偶": 3, "伴侣": 2, "结婚": 2,
        "留学": 2, "学生签证": 2, "工签": 2, "工作签证": 2,
    }

    def _detect_category(self, t: str) -> str | None:
        low = t.lower()
        best, best_score = None, 0
        for cat, kws in CATEGORY_KEYWORDS.items():
            score = sum(self.STRONG_CATEGORY_WORDS.get(k, 1) for k in kws if k in low)
            if score > best_score:
                best, best_score = cat, score
        return best if best_score > 0 else None

    def _looks_like_question(self, t: str) -> bool:
        return any(w in t for w in FAKE_ASK_WORDS) or t.endswith("?")

    def _is_yes(self, t: str) -> bool:
        # 先排除「含肯定子串但语义为否定」的复合词（如"无法提供"含"提供"）
        if any(w in t for w in YES_SUBSTRING_BUT_NO):
            return False
        return any(w in t for w in YES_WORDS) and not self._is_no(t)

    def _is_no(self, t: str) -> bool:
        # 先排除「含否定子串但语义为肯定」的复合词（如"没问题"含"没"）
        if any(w in t for w in NO_SUBSTRING_BUT_YES):
            return False
        return any(w in t for w in NO_WORDS)

    def _yes_no(self, t: str, default: bool = True) -> bool:
        if self._is_no(t):
            return False
        if self._is_yes(t):
            return True
        return default
