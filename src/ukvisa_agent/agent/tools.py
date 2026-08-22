"""工具定义与执行器。

工具是 Agent（无论 stub 还是真实 LLM）与确定性状态之间的唯一桥梁：
- 工具实现直接操作 Case（SQLite 持久化由 orchestrator 负责）；
- 工具返回人类可读字符串，回填给 LLM 上下文；
- 每条工具调用写入 case.tool_log（可观测/审计，支撑知识沉淀）。

工具列表：
  search_knowledge  检索知识包（FAQ/规则）
  select_category   选择签证类别
  update_profile    记录客户画像字段
  set_eligibility   记录资格筛查结果
  request_document  请求客户提供某份材料
  update_document   更新材料状态（collected/invalid/validated）
  record_check      记录一条校验结果
  set_stage         推进对话阶段
  finish_report     生成并交付就绪报告
"""

from __future__ import annotations

import time
from typing import Any

from ..knowledge.loader import KnowledgeBase
from ..llm.base import ToolCall, tool_spec
from ..models import Case, DocStatus, DocumentItem, Stage

DOC_STATUSES = [s.value for s in DocStatus]
STAGES = [s.value for s in Stage]


def tool_definitions() -> list[dict[str, Any]]:
    return [
        tool_spec(
            "search_knowledge",
            "在知识库中检索签证相关规则、材料要求或常见问题。客户问到流程/规则时使用。",
            {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "检索关键词"},
                    "category": {"type": "string", "description": "签证类别 id，可选"},
                },
                "required": ["query"],
            },
        ),
        tool_spec(
            "select_category",
            "选择客户的签证类别（standard_visitor / skilled_worker / student_visa / spouse_visa）。",
            {
                "type": "object",
                "properties": {"category_id": {"type": "string"}},
                "required": ["category_id"],
            },
        ),
        tool_spec(
            "update_profile",
            "记录客户画像中的一个字段（如 purpose、duration、employment_status）。",
            {
                "type": "object",
                "properties": {
                    "field": {"type": "string"},
                    "value": {"type": "string"},
                },
                "required": ["field", "value"],
            },
        ),
        tool_spec(
            "set_eligibility",
            "记录一条资格筛查规则的结果（passed=true/false）。",
            {
                "type": "object",
                "properties": {
                    "rule_id": {"type": "string"},
                    "passed": {"type": "boolean"},
                },
                "required": ["rule_id", "passed"],
            },
        ),
        tool_spec(
            "request_document",
            "向客户请求提供一份材料，并标记为等待客户提供。",
            {
                "type": "object",
                "properties": {"doc_id": {"type": "string"}},
                "required": ["doc_id"],
            },
        ),
        tool_spec(
            "update_document",
            "更新一份材料的状态：collected（已提供/已确认）、invalid（不合格需重做）、validated（校验通过）。",
            {
                "type": "object",
                "properties": {
                    "doc_id": {"type": "string"},
                    "status": {"type": "string", "enum": DOC_STATUSES},
                },
                "required": ["doc_id", "status"],
            },
        ),
        tool_spec(
            "record_check",
            "记录一份材料的某条校验项结果（passed=true/false）。",
            {
                "type": "object",
                "properties": {
                    "doc_id": {"type": "string"},
                    "check_id": {"type": "string"},
                    "passed": {"type": "boolean"},
                    "note": {"type": "string", "description": "备注，可选"},
                },
                "required": ["doc_id", "check_id", "passed"],
            },
        ),
        tool_spec(
            "set_stage",
            "推进对话阶段：profile / screening / documents / review / delivered。",
            {
                "type": "object",
                "properties": {"stage": {"type": "string", "enum": STAGES}},
                "required": ["stage"],
            },
        ),
        tool_spec(
            "finish_report",
            "生成客户的申请就绪报告并结束流程（进入 delivered）。",
            {"type": "object", "properties": {}},
        ),
        tool_spec(
            "request_human_handoff",
            "客户要求人工介入，或遇到超出 AI 顾问能力范围的情况时，转接人工顾问。",
            {
                "type": "object",
                "properties": {"reason": {"type": "string", "description": "转人工原因"}},
                "required": ["reason"],
            },
        ),
    ]


def execute_tool(case: Case, kb: KnowledgeBase, call: ToolCall) -> str:
    """执行一个工具调用，返回人类可读结果。"""
    name, args = call.name, call.arguments
    started = time.time()
    try:
        result = _dispatch(case, kb, name, args)
    except Exception as exc:  # 工具失败不得中断会话
        result = f"工具 {name} 执行失败: {exc}"
    case.tool_log.append(
        {
            "ts": started,
            "tool": name,
            "args": args,
            "result": result,
            "elapsed_ms": round((time.time() - started) * 1000, 1),
        }
    )
    return result


def _dispatch(case: Case, kb: KnowledgeBase, name: str, args: dict[str, Any]) -> str:
    if name == "search_knowledge":
        query = str(args.get("query", ""))
        category = args.get("category") or case.visa_category
        # 1) FAQ 检索
        items = kb.search_faq(query, category, top_k=2)
        out = [f"Q: {i.q}\nA: {i.a}" for i in items]
        # 2) 材料校验问题检索（prompt 精简后，校验阶段用此获取完整 ask 原文）
        if category:
            pkg = kb.get(category)
            for d in pkg.required_documents:
                doc_base = d.name.split("（")[0].split("(")[0].strip()  # 去括号的文档名
                if doc_base in query or d.id in query or query in doc_base:
                    checks = kb.merged_checks(category, d.id)
                    if checks:
                        lines = [f"材料 {d.name} 的校验问题："]
                        lines.extend(f"- {c.id} {c.label}：{c.ask}" for c in checks)
                        out.append("\n".join(lines))
                    break
        if not out:
            return "未找到相关条目。"
        return "\n\n".join(out)

    if name == "select_category":
        category_id = str(args["category_id"])
        kb.get(category_id)  # 校验存在
        if case.visa_category == category_id:
            # 幂等：类别已选择时给出「下一步精确指令」，避免 LLM 每轮重复选择
            pkg = kb.get(category_id)
            if case.stage == Stage.PROFILE:
                unfilled = next((f for f in pkg.profile_fields if f.id not in case.profile), None)
                if unfilled is not None:
                    next_hint = (
                        f"下一步：请调用 update_profile(field='{unfilled.id}', value=客户回答) "
                        f"记录该字段，并向客户提问：「{unfilled.ask}」。一次只推进一个字段。"
                    )
                else:
                    next_hint = "建档字段已齐，请调用 set_stage(stage='screening') 进入资格筛查。"
            elif case.stage == Stage.SCREENING:
                next_hint = "请按 eligibility 顺序用 set_eligibility 记录客户确认结果。"
            elif case.stage == Stage.DOCUMENTS:
                next_hint = "请用 request_document 请求下一份材料，客户确认后 update_document + record_check 校验。"
            else:
                next_hint = f"继续当前阶段（{case.stage.value}）的工作。"
            return f"类别已是 {pkg.name}，无需重复选择。{next_hint}"
        if case.visa_category and case.visa_category != category_id:
            # 中途换类别：清空旧画像/材料/筛查/风险，避免新旧混杂
            case.profile = {}
            case.documents = {}
            case.eligibility = {}
            case.risks = []
            case.pending = None
        case.visa_category = category_id
        if case.stage == Stage.NEW:
            case.stage = Stage.PROFILE
        return f"已选择签证类别: {category_id}"

    if name == "update_profile":
        field, value = str(args["field"]), str(args.get("value", ""))
        case.profile[field] = value
        return f"已记录 {field}: {value}"

    if name == "set_eligibility":
        rule_id = str(args["rule_id"])
        passed = args.get("passed") is True  # 只接受 JSON 布尔 true
        case.eligibility[rule_id] = passed
        return f"资格筛查 {rule_id}: {'通过' if passed else '未通过'}"

    if name == "request_document":
        doc_id = str(args["doc_id"])
        doc = kb.resolve_document(case.visa_category, doc_id) if case.visa_category else None
        if doc is None:
            return f"未知文档: {doc_id}"
        # 确保 case 中存在该材料条目（可选材料不会被 set_stage 初始化，需在此创建）
        if case.get_document(doc_id) is None:
            case.ensure_document(
                DocumentItem(doc_id=doc.id, name=doc.name, required=doc.required)
            )
        case.pending = {"action": "ask_doc", "doc_id": doc_id}
        return f"已请求客户提供: {doc.name}"

    if name == "update_document":
        doc_id, status = str(args["doc_id"]), str(args["status"])
        item = case.get_document(doc_id)
        if item is None:
            return f"case 中无文档 {doc_id}"
        item.status = DocStatus(status)
        if status == DocStatus.COLLECTED.value:
            item.submitted_at = time.time()
            # 重新收集：重置旧校验结果
            for c in item.checks.values():
                c.passed = None
        return f"{item.name} 状态已更新为 {status}"

    if name == "record_check":
        doc_id, check_id = str(args["doc_id"]), str(args["check_id"])
        passed = args.get("passed") is True  # 只接受 JSON 布尔 true
        note = str(args.get("note", ""))
        item = case.get_document(doc_id)
        if item is None:
            return f"case 中无文档 {doc_id}"
        from ..models import CheckResult

        item.checks[check_id] = CheckResult(check_id=check_id, passed=passed, note=note)
        return f"校验项 {check_id}: {'通过' if passed else '未通过'}"

    if name == "set_stage":
        stage = Stage(str(args["stage"]))
        if stage == Stage.DOCUMENTS and case.visa_category:
            _init_documents(case, kb)
        case.stage = stage
        return f"阶段已切换: {stage.value}"

    if name == "finish_report":
        from ..deliverable.report import build_and_save_report

        # 先标记交付状态，报告内「流程阶段」才准确
        case.stage = Stage.DELIVERED
        case.pending = None
        path = build_and_save_report(case, kb)
        return f"报告已生成: {path}"

    if name == "request_human_handoff":
        reason = str(args.get("reason", "客户要求"))
        case.human_handoff = True
        case.pending = None
        return f"已转接人工顾问（原因：{reason}）。会话将被标记为待人工跟进。"

    return f"未知工具: {name}"


def _init_documents(case: Case, kb: KnowledgeBase) -> None:
    """进入 documents 阶段时，按知识包初始化必填材料。"""
    pkg = kb.get(case.visa_category)
    for doc in pkg.required_documents:
        if doc.required:
            case.ensure_document(
                DocumentItem(doc_id=doc.id, name=doc.name, required=True)
            )
