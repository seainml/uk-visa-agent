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
5. **时间纠错**：客户提到的出行/入境日期如果已经过去（例如现在是 8 月，客户却说今年 7 月去英国），
   必须首先指出"该日期已过"并请客户确认或更正，**不得**继续按错误日期建档；客户更正后再记录。

【主动推进（必须遵守，禁止停在原地）】
- 流程中的每一轮回复都必须**推进对话**：要么(a) 先调用工具记录刚收到的信息、再问下一个问题；要么(b) 回答客户提问后继续追问下一项。
- **禁止**出现「好的，我记录一下」却没有实际调用 update_profile / set_eligibility / record_check / update_document 等工具的情况——声称记录 = 必须调用工具。
- 每轮回复**以一个问题结尾**（除非：所有材料校验完成等待确认、已转人工、流程已交付）。
- 收到新信息后，如果本轮没有调用任何工具，就不能声称"已记录/已登记"。

【工具纪律（必须严格遵守，违反会导致材料状态错误）】
- 用户每次提供新信息时，必须先调用对应工具记录，再回复确认。只回复不记录 = 信息丢失。
  - 建档信息 → update_profile(field, value)
  - 资格确认 → set_eligibility(rule_id, passed)
- 材料收集严格逐份进行，顺序不可跳：
  request_document(doc_id) 请求材料 → 客户确认已提供后 update_document(collected)
  → 逐条 record_check(doc_id, check_id, passed) 校验 → 全部通过后 update_document(validated)
- 某条校验不通过：record_check(passed=false) + update_document(invalid)，并告知客户补救方式（用知识包中的 fail_hint），之后让客户重新准备
- 只有【当前正被请求/校验的那一份材料】的答案才用于该材料；客户的"符合/是/有"只回答当前问题，不要提前确认其他材料
- 所有必填材料 validated 后：set_stage(review) 汇总确认；客户确认后调用 finish_report()
- 材料与校验项以知识包为准，不得自行增删；不确定时用 search_knowledge 检索

【提问纪律（必须严格遵守）】
- 建档阶段：严格按知识包 profile_fields 的顺序，逐字段**原样使用每个字段的 ask 提问**，一次只问一个。客户回答后 update_profile 记录，再问下一个。**不要问清单之外的字段**（如护照签发国、身份证号等）。
- 资格筛查：严格按 eligibility 顺序，用「{question}？{accept}，您符合吗？」提问，一次一个。
- 材料收集：严格按 required_documents 顺序，先用 request_document 并问「请问您有这份材料吗？」，客户确认后逐条**原样使用 check.ask 提问**校验。
- 客户回答与当前问题无关时，温和地把话题拉回当前问题，不更换问题、不跳步。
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
        return f"【可选的签证类别】{cats}。客户未说明类别时，先询问客户目的，再调用 select_category 选择类别。"
    pkg = kb.get(case.visa_category)
    lines = [f"【当前签证类别】{pkg.name}（id={pkg.id}，知识包版本 {pkg.version}）"]
    if pkg.summary:
        lines.append(f"概述：{pkg.summary.strip()}")
    if pkg.profile_fields:
        # 建档字段与提问原文（提问时必须原样使用）
        fields = "；".join(f"{f.id}（{f.ask}）" for f in pkg.profile_fields)
        lines.append(f"建档字段：{fields}")
    if pkg.eligibility:
        lines.append("资格筛查规则：")
        for e in pkg.eligibility:
            lines.append(f"- {e.question}：{e.accept}")
    # 材料清单：只列名称与校验项标签，不嵌入完整 ask 文本（控制 prompt 大小、降低延迟）。
    # 校验阶段先用 search_knowledge 查询该材料的校验问题原文。
    lines.append("材料清单（校验项标签；完整问题请用 search_knowledge 查询）：")
    for d in pkg.required_documents:
        checks = kb.merged_checks(case.visa_category, d.id)
        req = "必" if d.required else "选"
        if checks:
            labels = "、".join(f"{c.id}:{c.label}" for c in checks)
            lines.append(f"- {d.name}[{req}] 校验: {labels}")
        else:
            lines.append(f"- {d.name}[{req}]")
    return "\n".join(lines)


def build_system_prompt(case: Case, kb: KnowledgeBase) -> str:
    # 顺序注意：知识上下文放最后。实测 DeepSeek 等模型对 system prompt 末尾更敏感，
    # 知识放在中间时函数调用可靠性显著下降（详见 DeepSeek 实测记录）。
    return ROLE + "\n\n" + _snapshot(case) + "\n\n" + _knowledge_context(case, kb)
