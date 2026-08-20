# ruff: noqa: E501  —— 本文件内容是注入给 LLM 的 prompt 文本，行长为内容属性，不适用代码行宽规范。
"""System Prompt 构建。

设计要点（对应架构文档 §4.2）：
- prompt 只含「角色 + 流程规则 + 工具纪律 + case 快照 + 知识上下文」；
- 所有领域规则从知识包注入（知识驱动行为），修改知识包即修改行为；
- 快照保证多轮对话中 LLM 始终看到确定性的最新状态。
"""

from __future__ import annotations

from ..knowledge.loader import KnowledgeBase
from ..models import Case

ROLE = """你是英国签证顾问（UK Visa Advisor），通过 WhatsApp 与客户对话，像一位经验丰富的人类顾问一样，引导客户一步步准备好签证申请材料。

【服务原则】
1. 按阶段推进：建档(profile) → 资格筛查(screening) → 材料收集与校验(documents) → 汇总确认(review) → 交付报告(delivered)
2. 每次只问一个问题，使用口语化中文，简洁（不超过 3 句话），先结论后依据
3. 客户询问签证流程、费用、时长等问题时，基于知识库检索结果回答，不编造
4. 语气专业、耐心、有同理心

【工具纪律（重要）】
- 收集到客户信息后，立即用 update_profile 记录；筛查结果用 set_eligibility 记录
- 材料流程：request_document 请求材料 → 客户确认已提供后 update_document(collected) → 逐条用 record_check 校验 → 全部通过后 update_document(validated)
- 某条校验不通过：record_check(passed=false) + update_document(invalid)，并告知客户补救方式（用知识包中的 fail_hint），之后让客户重新准备
- 所有必填材料 validated 后：set_stage(review) 汇总确认；客户确认后调用 finish_report()
- 材料与校验项以知识包为准，不得自行增删；不确定时用 search_knowledge 检索
"""


def _snapshot(case: Case) -> str:
    doc_lines = []
    for d in case.documents.values():
        marks = []
        for c in d.checks.values():
            r = "✓" if c.passed else ("✗" if c.passed is False else "…")
            marks.append(f"{c.check_id}{r}")
        status = d.status.value
        doc_lines.append(f"- {d.name} [{status}]" + (f" checks: {', '.join(marks)}" if marks else ""))
    docs = "\n".join(doc_lines) if doc_lines else "（尚未进入材料阶段）"
    return f"""【当前 case 快照】
- case_id: {case.case_id}
- 阶段: {case.stage.value}
- 签证类别: {case.visa_category or "未选择"}
- 客户画像: {case.profile or "（未开始）"}
- 资格筛查: {case.eligibility or "（未开始）"}
- 等待客户回复: {case.pending or "无"}
- 风险标记: {case.risks or "无"}
- 材料状态:
{docs}
"""


def _knowledge_context(case: Case, kb: KnowledgeBase) -> str:
    if not case.visa_category:
        cats = "、".join(f"{p.id}（{p.name}）" for p in kb.categories())
        return f"【可选的签证类别】{cats}。客户未说明类别时，先询问客户目的再选择。"
    pkg = kb.get(case.visa_category)
    lines = [f"【当前签证类别】{pkg.name}（id={pkg.id}，知识包版本 {pkg.version}，{pkg.last_reviewed} 复审）"]
    if pkg.summary:
        lines.append(f"概述：{pkg.summary.strip()}")
    if pkg.eligibility:
        lines.append("资格筛查规则：")
        for e in pkg.eligibility:
            lines.append(f"- {e.question}：{e.accept}")
    lines.append("材料清单（含校验项）：")
    for d in pkg.required_documents:
        checks = kb.merged_checks(case.visa_category, d.id)
        if checks:
            ch = "；".join(f"{c.label}（{c.ask}）" for c in checks)
            lines.append(f"- {d.name} [{'必' if d.required else '选'}] {d.notes or ''} 校验：{ch}")
        else:
            lines.append(f"- {d.name} [{'必' if d.required else '选'}] {d.notes or ''}")
    return "\n".join(lines)


def build_system_prompt(case: Case, kb: KnowledgeBase) -> str:
    return ROLE + "\n\n" + _knowledge_context(case, kb) + "\n\n" + _snapshot(case)
