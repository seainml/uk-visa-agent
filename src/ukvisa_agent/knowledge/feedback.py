"""知识飞轮：专家反馈的导出、审查与回灌。

对应 docs/knowledge-engineering.md §5：
- export_feedback: 把 case（对话原文 + 报告 + 知识包版本）导出为反馈记录模板；
- ingest_feedback: 解析反馈中的 corrections，生成知识包变更（默认 dry-run，--apply 才写入）；
- audit_feedback: 列出未应用（status: open）的反馈。

闭环：真实对话 → 反馈记录 → 专家审查填写 correction → ingest 生成知识包 diff
→ git PR 评审 → merge → eval 回归。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from ..knowledge.loader import load_knowledge_base
from ..models import Case

FEEDBACK_SCHEMA = 1
SEVERITIES = ("info_missing", "rule_error", "wording")
STATUSES = ("open", "applied")

CORRECTION_TYPES = ("faq_add", "check_fix", "eligibility_fix", "risk_fix")


@dataclass
class Feedback:
    case_id: str
    category: str
    severity: str
    root_cause: str
    excerpt: str
    corrections: list[dict[str, Any]] = field(default_factory=list)
    status: str = "open"
    author: str = ""

    def validate(self) -> list[str]:
        errors = []
        if self.severity not in SEVERITIES:
            errors.append(f"severity 必须是 {SEVERITIES}")
        if self.status not in STATUSES:
            errors.append(f"status 必须是 {STATUSES}")
        for c in self.corrections:
            if c.get("type") not in CORRECTION_TYPES:
                errors.append(f"correction type 必须是 {CORRECTION_TYPES}: {c}")
        return errors


def export_feedback(case: Case, feedback_dir: str | Path, report_text: str = "") -> Path:
    """把 case 导出为反馈记录模板（对话摘录 + 报告 + 待填 correction）。"""
    out = Path(feedback_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{case.case_id}.yaml"

    transcript = "\n".join(f"{m.role.value}: {m.text}" for m in case.messages)
    doc = {
        "schema_version": FEEDBACK_SCHEMA,
        "case_id": case.case_id,
        "category": case.visa_category,
        "severity": "info_missing",  # 模板默认，专家修改
        "root_cause": "",  # 专家填写
        "excerpt": transcript[-1500:],  # 对话原文摘录
        "report": report_text[:1500],  # 报告摘录
        "knowledge_version": "",  # 由 ingest 时填充
        "status": "open",
        "author": "",
        "corrections": [],
    }
    path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def load_feedback(path: str | Path) -> Feedback:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    fb = Feedback(
        case_id=str(raw.get("case_id", "")),
        category=str(raw.get("category", "")),
        severity=str(raw.get("severity", "")),
        root_cause=str(raw.get("root_cause", "")),
        excerpt=str(raw.get("excerpt", "")),
        corrections=raw.get("corrections", []) or [],
        status=str(raw.get("status", "open")),
        author=str(raw.get("author", "")),
    )
    errors = fb.validate()
    if errors:
        raise ValueError(f"{path}: {errors}")
    return fb


def audit_feedback(feedback_dir: str | Path) -> list[Path]:
    """列出所有未应用（status: open）的反馈记录。"""
    open_files = []
    for p in sorted(Path(feedback_dir).glob("*.yaml")):
        try:
            fb = load_feedback(p)
        except ValueError:
            continue
        if fb.status == "open":
            open_files.append(p)
    return open_files


def ingest_feedback(feedback_path: str | Path, knowledge_dir: str | Path, apply: bool = False) -> list[dict]:
    """把反馈的 corrections 转为知识包变更。

    返回变更计划列表；apply=True 时写入知识包文件（自动 bump 版本 + changelog）。
    计划中存在无法解析的 correction（type=error）时**不**标记 feedback 为 applied，
    避免纠正意见静默丢失；调用方应修复 feedback 后重新 ingest。
    """
    fb = load_feedback(feedback_path)
    if fb.category not in load_knowledge_base(knowledge_dir).packages:
        raise ValueError(f"未知类别: {fb.category}")

    plan = _build_plan(fb, knowledge_dir)
    if apply:
        has_errors = any(item.get("type") == "error" for item in plan)
        _apply_plan(plan, fb, knowledge_dir)
        if not has_errors:
            _mark_applied(feedback_path, fb)
        # 有 error 时保持 feedback 为 open，由调用方提示修复后重新 ingest
    return plan


def _build_plan(fb: Feedback, knowledge_dir: str | Path) -> list[dict]:
    kb = load_knowledge_base(knowledge_dir)
    pkg = kb.get(fb.category)
    plan: list[dict] = []

    for c in fb.corrections:
        ctype = c.get("type")
        if ctype == "faq_add":
            plan.append(
                {
                    "type": "faq_add",
                    "category": fb.category,
                    "file": pkg.source_path,
                    "q": c.get("q"),
                    "a": c.get("a"),
                    "keywords": c.get("keywords", []),
                }
            )
        elif ctype == "check_fix":
            doc = pkg.doc_by_id(c.get("doc_id", ""))
            if doc is None:
                plan.append({"type": "error", "message": f"类别 {fb.category} 无文档 {c.get('doc_id')}"})
                continue
            check = next((ch for ch in doc.checks if ch.id == c.get("check_id")), None)
            if check is None:
                plan.append({"type": "error", "message": f"文档 {doc.id} 无校验项 {c.get('check_id')}"})
                continue
            field_name = c.get("field", "fail_hint")
            if field_name not in ("ask", "fail_hint", "label"):
                plan.append({"type": "error", "message": f"不支持修改字段 {field_name}"})
                continue
            plan.append(
                {
                    "type": "check_fix",
                    "category": fb.category,
                    "file": pkg.source_path,
                    "doc_id": doc.id,
                    "check_id": check.id,
                    "field": field_name,
                    "old_value": getattr(check, field_name),
                    "new_value": c.get("value"),
                }
            )
        elif ctype == "eligibility_fix":
            rule = next((r for r in pkg.eligibility if r.id == c.get("rule_id")), None)
            if rule is None:
                plan.append({"type": "error", "message": f"类别 {fb.category} 无资格规则 {c.get('rule_id')}"})
                continue
            field_name = c.get("field", "fail_hint")
            if field_name not in ("accept", "fail_hint", "question"):
                plan.append({"type": "error", "message": f"不支持修改字段 {field_name}"})
                continue
            plan.append(
                {
                    "type": "eligibility_fix",
                    "category": fb.category,
                    "file": pkg.source_path,
                    "rule_id": rule.id,
                    "field": field_name,
                    "old_value": getattr(rule, field_name),
                    "new_value": c.get("value"),
                }
            )
        elif ctype == "risk_fix":
            flag = next((f for f in pkg.risk_flags if f.id == c.get("risk_id")), None)
            if flag is None:
                plan.append({"type": "error", "message": f"类别 {fb.category} 无风险项 {c.get('risk_id')}"})
                continue
            field_name = c.get("field", "note")
            if field_name not in ("note", "condition"):
                plan.append({"type": "error", "message": f"不支持修改字段 {field_name}"})
                continue
            plan.append(
                {
                    "type": "risk_fix",
                    "category": fb.category,
                    "file": pkg.source_path,
                    "risk_id": flag.id,
                    "field": field_name,
                    "old_value": getattr(flag, field_name),
                    "new_value": c.get("value"),
                }
            )
    return plan


def _apply_plan(plan: list[dict], fb: Feedback, knowledge_dir: str | Path) -> None:
    """应用变更：重写受影响的 YAML 文件（保留结构，注释不保留），bump 版本 + changelog。"""

    files: dict[Path, dict[str, Any]] = {}
    for item in plan:
        if item.get("type") == "error":
            continue
        file = Path(knowledge_dir) / item["file"]
        if file not in files:
            files[file] = yaml.safe_load(file.read_text(encoding="utf-8")) or {}
        raw = files[file]
        if item["type"] == "faq_add":
            raw.setdefault("faq", []).append(
                {"q": item["q"], "a": item["a"], "keywords": item["keywords"]}
            )
        elif item["type"] == "check_fix":
            for d in raw.get("required_documents", []):
                if d.get("id") == item["doc_id"]:
                    for ch in d.get("checks", []):
                        if ch.get("id") == item["check_id"]:
                            ch[item["field"]] = item["new_value"]
        elif item["type"] == "eligibility_fix":
            for rule in raw.get("eligibility", []):
                if rule.get("id") == item["rule_id"]:
                    rule[item["field"]] = item["new_value"]
        elif item["type"] == "risk_fix":
            for flag in raw.get("risk_flags", []):
                if flag.get("id") == item["risk_id"]:
                    flag[item["field"]] = item["new_value"]

    # 版本 bump + changelog
    for file, raw in files.items():
        _bump(raw, fb.author or "expert")
        file.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8")


def _bump(raw: dict[str, Any], author: str) -> None:
    current = raw.get("version", "0.0.0")
    parts = current.split(".")
    try:
        parts[2] = str(int(parts[2]) + 1)
    except (IndexError, ValueError):
        parts = [*parts, "1"]
    new_version = ".".join(parts)
    changelog = raw.setdefault("changelog", [])
    changelog.insert(
        0,
        {
            "version": new_version,
            "date": time.strftime("%Y-%m-%d"),
            "change": "专家反馈回灌（ingest-feedback）",
            "author": author,
        },
    )
    raw["version"] = new_version


def _mark_applied(feedback_path: str | Path, fb: Feedback) -> None:
    path = Path(feedback_path)
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    raw["status"] = "applied"
    path.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8")
