# ruff: noqa: E501  —— 本文件含 HTML 模板字符串，行长为内容属性
"""办理进度可视化：分类（签证类别）- 阶段（流程）- 状态（材料/校验）三级结构。

由 case + 知识包确定性生成，供：
- API：GET /api/cases/{contact}/progress（JSON）
- HTML：GET /progress/{contact}（可视化页面）
- CLI：ukva-cli progress --case <id>
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..knowledge.loader import KnowledgeBase
from ..models import Case, DocStatus, Stage

STAGES = [
    ("profile", "建档"),
    ("screening", "资格筛查"),
    ("documents", "材料收集与校验"),
    ("review", "汇总确认"),
    ("delivered", "已交付"),
]

STATUS_MARK = {"validated": "✅", "collected": "📥", "invalid": "⚠️", "pending": "⬜"}


@dataclass
class CheckProgress:
    check_id: str
    label: str
    passed: bool | None = None


@dataclass
class DocProgress:
    doc_id: str
    name: str
    required: bool
    status: DocStatus
    checks: list[CheckProgress] = field(default_factory=list)


def build_progress(case: Case, kb: KnowledgeBase) -> dict[str, Any]:
    """构建三级进度结构：category → stages → documents/checks。"""
    pkg = kb.get(case.visa_category) if case.visa_category else None

    stage_order = [s[0] for s in STAGES]
    current = case.stage.value if case.stage != Stage.NEW else STAGES[0][0]
    try:
        current_idx = stage_order.index(current)
    except ValueError:
        current_idx = 0

    stages: list[dict] = []
    for i, (sid, label) in enumerate(STAGES):
        if i < current_idx:
            status = "done"
        elif i == current_idx:
            status = "current"
        else:
            status = "pending"
        stages.append({"id": sid, "label": label, "status": status})

    docs: list[dict] = []
    for item in case.documents.values():
        docs.append(
            {
                "doc_id": item.doc_id,
                "name": item.name,
                "required": item.required,
                "status": item.status.value,
                "mark": STATUS_MARK.get(item.status.value, "⬜"),
                "checks": [
                    {"check_id": c.check_id, "label": c.check_id, "passed": c.passed}
                    for c in item.checks.values()
                ],
            }
        )

    required = [d for d in case.documents.values() if d.required]
    validated = [d for d in required if d.status == DocStatus.VALIDATED]
    all_checks = [c for d in case.documents.values() for c in d.checks.values()]
    passed_checks = [c for c in all_checks if c.passed is True]

    progress = {
        "case_id": case.case_id,
        "contact_id": case.contact_id,
        "human_handoff": case.human_handoff,
        "category": {
            "id": case.visa_category,
            "name": pkg.name if pkg else "未选择",
            "knowledge_version": pkg.version if pkg else "",
        },
        "stage": {"id": current, "index": current_idx, "total": len(STAGES)},
        "stages": stages,
        "documents": docs,
        "summary": {
            "docs_total": len(required),
            "docs_validated": len(validated),
            "checks_total": len(all_checks),
            "checks_passed": len(passed_checks),
            "gaps": len(required) - len(validated),
        },
        "status_label": "",
        "report_path": case.report_path,
    }
    progress["status_label"] = status_label(progress)
    return progress


def status_label(progress: dict[str, Any]) -> str:
    """阶段感知的进度状态文案（避免未到材料阶段就显示"材料已齐"的误导）。

    - profile/screening：材料收集尚未开始
    - documents：还差 N 份 / 必填材料已齐
    - review：等待确认 / 还差 N 份
    - delivered：已交付报告（可含待补缺口）
    """
    stage = progress["stage"]["id"]
    gaps = progress["summary"]["gaps"]
    if stage in ("profile", "screening"):
        return "📋 建档/筛查阶段，材料收集尚未开始"
    if stage == "documents":
        return "🎉 必填材料已齐，可进入确认" if gaps == 0 else f"⚠️ 还差 {gaps} 份必填材料"
    if stage == "review":
        return "📋 材料已齐，等待您确认" if gaps == 0 else f"⚠️ 还差 {gaps} 份必填材料"
    if stage == "delivered":
        return "✅ 已交付申请就绪报告" if gaps == 0 else f"✅ 已交付报告（含 {gaps} 项待补缺口）"
    return f"材料 {progress['summary']['docs_validated']}/{progress['summary']['docs_total']}"


def render_text(progress: dict[str, Any]) -> str:
    """终端文本渲染（CLI 用）。"""
    lines = [f"📊 办理进度 — {progress['category']['name']}（{progress['category']['id']}）"]
    lines.append(f"   知识包 v{progress['category']['knowledge_version'] or '—'}")
    lines.append("")

    # 阶段条
    seg = []
    for s in progress["stages"]:
        mark = {"done": "✅", "current": "▶️", "pending": "⏳"}[s["status"]]
        seg.append(f"{mark}{s['label']}")
    lines.append("  " + " → ".join(seg))
    lines.append("")

    # 材料状态
    lines.append(f"  材料进度：{progress['summary']['docs_validated']}/{progress['summary']['docs_total']} 校验通过"
                 f"（校验项 {progress['summary']['checks_passed']}/{progress['summary']['checks_total']}）")
    lines.append(f"  {status_label(progress)}")
    for d in progress["documents"]:
        req = "必" if d["required"] else "选"
        check_str = ""
        if d["checks"]:
            parts = []
            for c in d["checks"]:
                m = "✓" if c["passed"] is True else ("✗" if c["passed"] is False else "…")
                parts.append(f"{m}{c['check_id']}")
            check_str = "  [" + ", ".join(parts) + "]"
        lines.append(f"  {d['mark']} {d['name']}（{req}·{d['status']}）{check_str}")

    if progress["summary"]["gaps"]:
        lines.append(f"\n  ⚠️ 还缺 {progress['summary']['gaps']} 份必填材料")
    if progress["human_handoff"]:
        lines.append("\n  👨‍⚖️ 已转人工顾问跟进")
    if progress["report_path"]:
        lines.append(f"\n  📄 报告：{progress['report_path']}")
    return "\n".join(lines)


def render_html(progress: dict[str, Any]) -> str:
    """HTML 可视化页面。"""
    stage_boxes = []
    for s in progress["stages"]:
        style = {
            "done": "background:#e8f5e9;border-color:#4caf50",
            "current": "background:#fff3e0;border-color:#ff9800;font-weight:bold",
            "pending": "background:#f5f5f5;border-color:#bdbdbd;color:#9e9e9e",
        }[s["status"]]
        stage_boxes.append(f"<div style='{style};border:2px solid;border-radius:8px;padding:8px 12px;margin:4px;text-align:center'>{s['label']}</div>")

    doc_rows = []
    for d in progress["documents"]:
        checks_html = ""
        if d["checks"]:
            marks = " ".join(
                f"<span title='{c['check_id']}' style='color:{'green' if c['passed'] is True else ('red' if c['passed'] is False else 'gray')}'>{'✓' if c['passed'] is True else ('✗' if c['passed'] is False else '…')}</span>"
                for c in d["checks"]
            )
            checks_html = f"<td style='font-size:12px'>{marks}</td>"
        else:
            checks_html = "<td></td>"
        doc_rows.append(
            f"<tr><td>{d['mark']}</td><td>{d['name']}{'' if d['required'] else '（选）'}</td>"
            f"<td>{d['status']}</td>{checks_html}</tr>"
        )

    s = progress["summary"]
    label = status_label(progress)
    if "还差" in label or "待补" in label:
        label_html = f'<span style="color:#e53935">{label}</span>'
    elif "已交付" in label:
        label_html = f'<span style="color:#166534">{label}</span>'
    else:
        label_html = label
    return f"""<!doctype html><html lang="zh"><head><meta charset="utf-8">
<title>办理进度 — {progress['category']['name']}</title></head>
<body style="font-family:-apple-system,'PingFang SC',sans-serif;max-width:820px;margin:24px auto;color:#333">
<h1 style="font-size:20px">📊 英国签证办理进度</h1>
<p><b>{progress['category']['name']}</b>（{progress['category']['id']}）· 知识包 v{progress['category']['knowledge_version'] or '—'}
{'· 👨‍⚖️ 已转人工顾问跟进' if progress['human_handoff'] else ''}</p>
<div style="display:flex;flex-wrap:wrap;margin:16px 0">{''.join(stage_boxes)}</div>
<div style="background:#fafafa;border-radius:8px;padding:12px 16px;margin-bottom:16px">
材料 <b>{s['docs_validated']}/{s['docs_total']}</b> 校验通过 · 校验项 <b>{s['checks_passed']}/{s['checks_total']}</b>
 · {label_html}
</div>
<table style="width:100%;border-collapse:collapse">
<tr style="background:#eee"><th style="padding:6px">材料</th><th>状态</th><th>校验</th></tr>
{''.join(doc_rows)}
</table>
<p style="color:#999;font-size:12px;margin-top:16px">case: {progress['case_id']} · 阶段 {progress['stage']['index'] + 1}/{progress['stage']['total']}</p>
</body></html>"""


def doc_status_counts(progress: dict[str, Any]) -> dict[str, int]:
    """材料状态计数（供汇总展示）。"""
    counts = {"validated": 0, "collected": 0, "invalid": 0, "pending": 0}
    for d in progress["documents"]:
        counts[d["status"]] = counts.get(d["status"], 0) + 1
    return counts
