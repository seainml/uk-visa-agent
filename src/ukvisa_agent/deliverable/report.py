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
    human_handoff: bool = False

    def to_markdown(self) -> str:
        lines: list[str] = []
        lines.append(f"# 英国签证申请就绪报告（{self.category_name}）")
        lines.append("")
        lines.append(f"- 客户案件：`{self.case_id}`")
        lines.append(f"- 签证类别：{self.category_name}（{self.category_id}）")
        lines.append(f"- 知识包版本：{self.knowledge_version}")
        lines.append(f"- 生成时间：{time.strftime('%Y-%m-%d %H:%M', time.localtime(self.generated_at))}")
        lines.append(f"- 流程阶段：{self.stage}")
        if self.human_handoff:
            lines.append("- 👨‍⚖️ **已转人工顾问跟进**")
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

    匹配按「条件语义」而非 doc_id 硬编码：资金/收入/英语/CoS/关系/住房/学历
    等按材料名称关键词匹配，避免配偶（doc-sp-income）、学生（doc-st-funds）、
    工签（doc-sw-finance）等不同命名下规则永不触发。
    schema v2 计划将风险条件改为显式 match 规则（数据驱动），见 knowledge-engineering.md。
    """
    risks: list[str] = []
    pkg = kb.get(case.visa_category) if case.visa_category else None
    if pkg is None:
        return risks
    profile = case.profile
    duration = str(profile.get("duration", ""))

    def any_failed_in(*name_keywords: str) -> bool:
        return any(
            c.passed is False
            for d in case.documents.values()
            if any(k in d.name for k in name_keywords)
            for c in d.checks.values()
        )

    for flag in pkg.risk_flags:
        cond = flag.condition.replace(" ", "")
        hit = False
        if "首次申请" in cond:
            hit = profile.get("first_time") in ("是", "第一次", "首次")
        elif "6个月" in cond or "六个月" in cond:
            hit = any(k in duration for k in ("6个月", "六个月", "半年"))
        elif "临期大额" in cond:
            hit = any_failed_in("资金", "流水", "存款")
        elif any(k in cond for k in ("资金", "存款", "流水", "28天", "余额")):
            hit = any_failed_in("资金", "存款", "流水", "余额")
        elif any(k in cond for k in ("收入", "薪资", "工资")):
            hit = any_failed_in("收入", "薪资", "工资")
        elif "英语" in cond:
            hit = any_failed_in("英语")
        elif any(k in cond for k in ("CoS", "担保函", "cas", "CAS")):
            hit = any_failed_in("CoS", "担保函", "CAS")
        elif any(k in cond for k in ("关系", "结婚", "同居")):
            hit = any_failed_in("关系", "结婚", "同居")
        elif "住房" in cond:
            hit = any_failed_in("住房")
        elif any(k in cond for k in ("学历", "技能")):
            hit = any_failed_in("学历", "技能")
        elif any(k in cond for k in ("入境", "开学", "入境时间")):
            # 入境时间与开学时间间隔过大（学生签证：课程>6个月最多提前1个月）
            entry_m = _month_of(str(profile.get("st-entry-date", "")))
            term_m = _month_of(str(profile.get("st-term-start", "")))
            if entry_m and term_m:
                gap = (term_m - entry_m) % 12
                hit = gap > 1
        if hit and flag.note not in risks:
            risks.append(flag.note)
    return risks


_MONTH_NAMES = {
    "一月": 1, "二月": 2, "三月": 3, "四月": 4, "五月": 5, "六月": 6,
    "七月": 7, "八月": 8, "九月": 9, "十月": 10, "十一月": 11, "十二月": 12,
    "1月": 1, "2月": 2, "3月": 3, "4月": 4, "5月": 5, "6月": 6,
    "7月": 7, "8月": 8, "9月": 9, "10月": 10, "11月": 11, "12月": 12,
}
_SEASON_MONTHS = {"春": 3, "夏": 6, "秋": 9, "冬": 12}


def _month_of(text: str) -> int | None:
    """从自由文本中启发式提取月份（1-12）；无法识别返回 None。

    按名称长度降序匹配，避免"12月"被子串"2月"误命中。
    """
    for name, m in sorted(_MONTH_NAMES.items(), key=lambda kv: -len(kv[0])):
        if name in text:
            return m
    for season, m in _SEASON_MONTHS.items():
        if season in text:
            return m
    return None


def _human_readable_risks(case: Case, kb: KnowledgeBase) -> list[str]:
    """把 case.risks（可能含 eligibility:<rule_id>）映射为人话并去重。"""
    pkg = kb.get(case.visa_category) if case.visa_category else None
    out: list[str] = []
    for r in case.risks:
        if r.startswith("eligibility:") and pkg is not None:
            rule_id = r.split(":", 1)[1]
            rule = next((e for e in pkg.eligibility if e.id == rule_id), None)
            if rule:
                out.append(rule.fail_hint or f"资格筛查未通过：{rule.question}")
            else:
                out.append(f"资格筛查未通过：{rule_id}")
        else:
            out.append(r)
    return out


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
        risks=list(dict.fromkeys(_human_readable_risks(case, kb) + evaluate_risks(case, kb))),
        stage=case.stage.value,
        human_handoff=case.human_handoff,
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
