"""知识包（Knowledge Package）数据模型。

知识包是「专家知识工程化」的核心资产：YAML 文件 + 语义版本 + 审查状态 + changelog。
本模块只定义 schema 与校验，加载逻辑见 loader.py。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

SCHEMA_VERSION = 1
REVIEW_STATUSES = ("draft", "reviewed", "deprecated")


@dataclass
class KnowledgeCheck:
    """一条校验项 = 顾问经验的最小工程化单元（话术 + 失败补救）。"""

    id: str
    label: str
    ask: str
    fail_hint: str = ""


@dataclass
class KnowledgeDocument:
    """材料清单中的一份材料。"""

    id: str
    name: str
    type: str = ""
    required: bool = True
    notes: str = ""
    checks: list[KnowledgeCheck] = field(default_factory=list)
    refs: list[str] = field(default_factory=list)  # 引用 document_rules 中的通用规则


@dataclass
class EligibilityRule:
    id: str
    question: str
    accept: str
    fail_hint: str = ""


@dataclass
class ProfileField:
    id: str
    ask: str
    options: list[str] = field(default_factory=list)


@dataclass
class FAQItem:
    q: str
    a: str
    keywords: list[str] = field(default_factory=list)


@dataclass
class RiskFlag:
    id: str
    condition: str
    note: str


@dataclass
class ChangelogEntry:
    version: str
    date: str
    change: str
    author: str = ""


@dataclass
class OfficialSource:
    """知识包引用的官方条款来源（gov.uk 等）。

    review_interval_days 为复审周期：超过该周期审计命令会提示重新核对官网。
    """

    url: str
    title: str = ""
    retrieved_at: str = ""  # 最近核对日期 YYYY-MM-DD
    review_interval_days: int = 90


@dataclass
class KnowledgePackage:
    """一个签证类别（或通用规则）的知识包。"""

    id: str
    name: str
    version: str
    last_reviewed: str
    review_status: str
    schema_version: int = SCHEMA_VERSION
    summary: str = ""
    changelog: list[ChangelogEntry] = field(default_factory=list)
    sources: list[OfficialSource] = field(default_factory=list)
    profile_fields: list[ProfileField] = field(default_factory=list)
    eligibility: list[EligibilityRule] = field(default_factory=list)
    required_documents: list[KnowledgeDocument] = field(default_factory=list)
    faq: list[FAQItem] = field(default_factory=list)
    risk_flags: list[RiskFlag] = field(default_factory=list)
    source_path: str = ""

    # ---- 便捷查询 ----
    def doc_by_id(self, doc_id: str) -> KnowledgeDocument | None:
        for d in self.required_documents:
            if d.id == doc_id:
                return d
        return None

    def check_by_id(self, check_id: str) -> KnowledgeCheck | None:
        for d in self.required_documents:
            for c in d.checks:
                if c.id == check_id:
                    return c
        return None


class KnowledgeError(Exception):
    """知识包加载/校验错误。"""


def parse_changelog(raw: Any) -> list[ChangelogEntry]:
    entries = []
    for item in raw or []:
        entries.append(
            ChangelogEntry(
                version=str(item["version"]),
                date=str(item["date"]),
                change=str(item["change"]),
                author=str(item.get("author", "")),
            )
        )
    return entries


def parse_package(
    id: str,
    name: str,
    version: str,
    last_reviewed: str,
    review_status: str,
    raw: dict[str, Any],
    source_path: str = "",
) -> KnowledgePackage:
    """从 YAML 字典构建知识包，做基础校验。"""
    if review_status not in REVIEW_STATUSES:
        raise KnowledgeError(f"package {id}: review_status 必须是 {REVIEW_STATUSES}，got {review_status!r}")

    pkg = KnowledgePackage(
        id=id,
        name=name,
        version=version,
        last_reviewed=last_reviewed,
        review_status=review_status,
        schema_version=int(raw.get("schema_version", SCHEMA_VERSION)),
        summary=str(raw.get("summary", "")).strip(),
        changelog=parse_changelog(raw.get("changelog")),
        source_path=source_path,
    )

    for f in raw.get("profile_fields", []):
        pkg.profile_fields.append(
            ProfileField(id=str(f["id"]), ask=str(f["ask"]), options=[str(o) for o in f.get("options", [])])
        )

    for e in raw.get("eligibility", []):
        pkg.eligibility.append(
            EligibilityRule(
                id=str(e["id"]),
                question=str(e["question"]),
                accept=str(e["accept"]),
                fail_hint=str(e.get("fail_hint", "")),
            )
        )

    for d in raw.get("required_documents", []):
        checks = [
            KnowledgeCheck(
                id=str(c["id"]),
                label=str(c.get("label", c["id"])),
                ask=str(c["ask"]),
                fail_hint=str(c.get("fail_hint", "")),
            )
            for c in d.get("checks", [])
        ]
        pkg.required_documents.append(
            KnowledgeDocument(
                id=str(d["id"]),
                name=str(d["name"]),
                type=str(d.get("type", "")),
                required=bool(d.get("required", True)),
                notes=str(d.get("notes", "")),
                checks=checks,
                refs=[str(r) for r in d.get("refs", [])],
            )
        )

    for f in raw.get("faq", []):
        pkg.faq.append(FAQItem(q=str(f["q"]), a=str(f["a"]), keywords=[str(k) for k in f.get("keywords", [])]))

    for r in raw.get("risk_flags", []):
        pkg.risk_flags.append(RiskFlag(id=str(r["id"]), condition=str(r["condition"]), note=str(r["note"])))

    for s in raw.get("sources", []):
        pkg.sources.append(
            OfficialSource(
                url=str(s["url"]),
                title=str(s.get("title", "")),
                retrieved_at=str(s.get("retrieved_at", "")),
                review_interval_days=int(s.get("review_interval_days", 90)),
            )
        )

    return pkg
