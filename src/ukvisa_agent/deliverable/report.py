"""交付物引擎：生成客户的「申请就绪报告」（CaseReport）。

报告由 case + 知识包确定性生成（不经过 LLM），保证结构稳定、可断言、可存档。
输出 Markdown（默认）或 HTML。
"""

from __future__ import annotations

import html
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..knowledge.loader import KnowledgeBase
from ..models import Case, DocStatus

STATUS_LABEL = {
    DocStatus.PENDING: "待提供",
    DocStatus.COLLECTED: "已提供待校验",
    DocStatus.INVALID: "不合格需重做",
    DocStatus.VALIDATED: "校验通过",
}
STATUS_MARK = {
    DocStatus.PENDING: "⬜",
    DocStatus.COLLECTED: "📥",
    DocStatus.INVALID: "⚠️",
    DocStatus.VALIDATED: "✅",
}


@dataclass
class ReportRow:
    doc_id: str
    name: str
    required: bool
    status: DocStatus
    check_lines: list[str] = field(default_factory=list)
    notes: str = ""


@dataclass
class Gap:
    doc_id: str
    name: str
    reason: str
    next_step: str


@dataclass
class CaseReport:
    case_id: str
    category_id: str
    category_name: str
    knowledge_version: str
    generated_at: float
    profile: dict[str, Any]
    rows: list[ReportRow]
    gaps: list[Gap]
    risks: list[str]
    stage: str

    def to_markdown(self) -> str:
        lines: list[str] = []
        lines.append(f"# 英国签证申请就绪报告（{self.category_name}）")
        lines.append("")
        lines.append(f"- 客户案件：`{self.case_id}`")
        lines.append(f"- 签证类别：{self.category_name}（{self.category_id}）")
        lines.append(f"- 知识包版本：{self.knowledge_version}")
        lines.append(f"- 生成时间：{time.strftime('%Y-%m-%d %H:%M', time.localtime(self.generated_at))}")
        lines.append(f"- 流程阶段：{self.stage}")
        lines.append("")
        lines.append("## 一、客户画像")
        lines.append("")
        if self.profile:
            for k, v in self.profile.items():
                lines.append(f"- {k}: {v}")
        else:
            lines.append("- （未收集）")
        lines.append("")
        lines.append("## 二、材料清单与校验结果")
        lines.append("")
        lines.append("| 材料 | 状态 | 校验明细 | 说明 |")
        lines.append("| --- | --- | --- | --- |")
        for r in self.rows:
            marks = "；".join(r.check_lines) if r.check_lines else "—"
            req = "必" if r.required else "选"
            lines.append(
                f"| {r.name}（{req}） | {STATUS_MARK[r.status]} {STATUS_LABEL[r.status]} | {marks} | {r.notes} |"
            )
        lines.append("")
        lines.append("## 三、缺口与行动清单")
        lines.append("")
        if self.gaps:
            for i, g in enumerate(self.gaps, 1):
                lines.append(f"{i}. **{g.name}**：{g.reason} → {g.next_step}")
        else:
            lines.append("🎉 无缺口，所有必填材料已校验通过。")
        lines.append("")
        lines.append("## 四、风险提示")
        lines.append("")
        if self.risks:
            for r in self.risks:
                lines.append(f"- ⚠️ {r}")
        else:
            lines.append("- 无显著风险。")
        lines.append("")
        lines.append("## 五、下一步")
        lines.append("")
        if self.gaps:
            lines.append("1. 按第三节行动清单补齐材料；")
            lines.append("2. 补齐后回到对话中告知顾问，重新校验；")
            lines.append("3. 全部校验通过后即可递交申请（预约签证中心采集生物信息）。")
        else:
            lines.append("1. 材料已就绪，可预约签证中心采集生物信息（指纹+照片）；")
            lines.append("2. 在线填写申请表并支付签证费；")
            lines.append("3. 递交材料后等待审理（标准访客通常 3 周内出结果）。")
        lines.append("")
        lines.append("> 免责声明：本报告由 AI 顾问基于当前知识库自动生成，不构成法律意见；")
        lines.append("> 请以英国政府官网（gov.uk）最新要求为准。")
        return "\n".join(lines)

    def to_html(self) -> str:
        body = "\n".join(
            f"<p>{html.escape(line)}</p>" for line in self.to_markdown().split("\n") if line.strip()
        )
        title = "UK Visa Ready Report"
        return (
            f"<!doctype html><html><head><meta charset='utf-8'><title>{title}</title></head>"
            f"<body>{body}</body></html>"
        )


def evaluate_risks(case: Case, kb: KnowledgeBase) -> list[str]:
    """基于画像与材料状态评估风险（risk_flags 启发式命中）。

    说明：v1 采用启发式匹配（常见画像字段 + 材料校验失败）。
    schema v2 计划将风险条件改为显式 match 规则（数据驱动），见 knowledge-engineering.md。
    """
    risks: list[str] = []
    pkg = kb.get(case.visa_category) if case.visa_category else None
    if pkg is None:
        return risks
    profile = case.profile
    duration = str(profile.get("duration", ""))

    def any_failed(doc_id: str) -> bool:
        d = case.get_document(doc_id)
        return d is not None and any(c.passed is False for c in d.checks.values())

    def any_failed_in(name_keyword: str) -> bool:
        return any(
            c.passed is False
            for d in case.documents.values()
            if name_keyword in d.name
            for c in d.checks.values()
        )

    for flag in pkg.risk_flags:
        cond = flag.condition.replace(" ", "")
        hit = False
        if "首次申请" in cond:
            hit = profile.get("first_time") in ("是", "第一次", "首次")
        elif "临期大额" in cond or "资金未存满" in cond or "资金不达标" in cond:
            hit = any_failed("doc-finance")
        elif "6个月" in cond or "六个月" in cond:
            hit = any(k in duration for k in ("6个月", "六个月", "半年"))
        elif "关系材料不足" in cond:
            hit = any_failed_in("关系") or any_failed_in("结婚")
        elif "收入不达门槛" in cond or "收入不达标" in cond:
            hit = any_failed("doc-income")
        elif "英语" in cond and ("过期" in cond or "不达标" in cond):
            hit = any_failed_in("英语")
        if hit and flag.note not in risks:
            risks.append(flag.note)
    return risks


def build_report(case: Case, kb: KnowledgeBase) -> CaseReport:
    pkg = kb.get(case.visa_category)
    rows: list[ReportRow] = []
    for item in case.documents.values():
        check_lines = []
        for c in item.checks.values():
            mark = "✓" if c.passed else ("✗" if c.passed is False else "…")
            check_lines.append(f"{c.check_id} {mark}")
        rows.append(ReportRow(
            doc_id=item.doc_id,
            name=item.name,
            required=item.required,
            status=item.status,
            check_lines=check_lines,
            notes=item.notes,
        ))

    gaps: list[Gap] = []
    for item in sorted(case.documents.values(), key=lambda d: (not d.required, d.doc_id)):
        if not item.required or item.status == DocStatus.VALIDATED:
            continue
        if item.status == DocStatus.INVALID:
            failed = [c for c in item.checks.values() if c.passed is False]
            hint = ""
            if failed:
                doc_def = pkg.doc_by_id(item.doc_id)
                if doc_def:
                    merged = kb.merged_checks(case.visa_category, item.doc_id)
                    check_def = next(
                        (c for c in merged if c.id == failed[0].check_id), None
                    )
                    hint = check_def.fail_hint if check_def else ""
            reason = "校验未通过" + (f"（{failed[0].check_id}）" if failed else "")
            gaps.append(Gap(item.doc_id, item.name, reason, hint or "请按校验提示重新准备材料"))
        else:
            gaps.append(Gap(item.doc_id, item.name, "尚未提供/待确认", f"请提供：{item.name}"))

    return CaseReport(
        case_id=case.case_id,
        category_id=case.visa_category,
        category_name=pkg.name,
        knowledge_version=pkg.version,
        generated_at=time.time(),
        profile=dict(case.profile),
        rows=rows,
        gaps=gaps,
        risks=list(case.risks) + evaluate_risks(case, kb),
        stage=case.stage.value,
    )


def build_and_save_report(case: Case, kb: KnowledgeBase, out_dir: str | Path = "output") -> str:
    """生成报告并落盘（Markdown + HTML），返回 markdown 路径。"""
    report = build_report(case, kb)
    out = Path(out_dir)
    case_dir = out / case.case_id
    case_dir.mkdir(parents=True, exist_ok=True)
    md_path = case_dir / "readiness_report.md"
    html_path = case_dir / "readiness_report.html"
    md_path.write_text(report.to_markdown(), encoding="utf-8")
    html_path.write_text(report.to_html(), encoding="utf-8")
    case.report_path = str(md_path)
    return str(md_path)
