"""UK Visa Agent — 领域模型。

核心实体：Case（一次咨询服务）、DocumentItem（材料状态）、Message（对话消息）。
所有实体用 dataclass 表示，序列化/反序列化由 orchestrator.store 负责。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class Stage(StrEnum):
    """对话状态机阶段。转换由 Agent 决策触发，阶段定义来自知识包。"""

    NEW = "new"
    PROFILE = "profile"
    SCREENING = "screening"
    DOCUMENTS = "documents"
    REVIEW = "review"
    DELIVERED = "delivered"


class DocStatus(StrEnum):
    """材料收集与校验状态。"""

    PENDING = "pending"  # 尚未收集
    COLLECTED = "collected"  # 已提交/已确认，未校验
    INVALID = "invalid"  # 校验失败，需重做
    VALIDATED = "validated"  # 校验通过


class Role(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


@dataclass
class CheckResult:
    """一条校验项的结果。passed=None 表示尚未确认。"""

    check_id: str
    passed: bool | None = None
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"check_id": self.check_id, "passed": self.passed, "note": self.note}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> CheckResult:
        return cls(check_id=d["check_id"], passed=d.get("passed"), note=d.get("note", ""))


@dataclass
class DocumentItem:
    """case 中一份材料的运行时状态。"""

    doc_id: str
    name: str
    required: bool = True
    status: DocStatus = DocStatus.PENDING
    checks: dict[str, CheckResult] = field(default_factory=dict)
    notes: str = ""
    submitted_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "doc_id": self.doc_id,
            "name": self.name,
            "required": self.required,
            "status": self.status.value,
            "checks": {k: v.to_dict() for k, v in self.checks.items()},
            "notes": self.notes,
            "submitted_at": self.submitted_at,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> DocumentItem:
        return cls(
            doc_id=d["doc_id"],
            name=d["name"],
            required=d.get("required", True),
            status=DocStatus(d["status"]),
            checks={k: CheckResult.from_dict(v) for k, v in d.get("checks", {}).items()},
            notes=d.get("notes", ""),
            submitted_at=d.get("submitted_at"),
        )


@dataclass
class Message:
    role: Role
    text: str
    ts: float = field(default_factory=time.time)
    attachments: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"role": self.role.value, "text": self.text, "ts": self.ts, "attachments": self.attachments}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Message:
        return cls(
            role=Role(d["role"]),
            text=d["text"],
            ts=d.get("ts", 0.0),
            attachments=d.get("attachments", []),
        )


@dataclass
class Case:
    """一次签证咨询服务（以 contact 维度持久化）。"""

    case_id: str
    contact_id: str
    channel: str
    stage: Stage = Stage.NEW
    visa_category: str | None = None
    profile: dict[str, Any] = field(default_factory=dict)
    documents: dict[str, DocumentItem] = field(default_factory=dict)
    eligibility: dict[str, bool] = field(default_factory=dict)  # eligibility rule id -> pass
    messages: list[Message] = field(default_factory=list)
    report_path: str | None = None
    human_handoff: bool = False
    pending: dict | None = None  # 对话状态：agent 正在等待的输入（如 ask_doc / ask_check / ask_profile）
    risks: list[str] = field(default_factory=list)  # 命中的 risk_flags id
    tool_log: list[dict] = field(default_factory=list)  # 工具调用日志（可观测/审计）
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    def touch(self) -> None:
        self.updated_at = time.time()

    def get_document(self, doc_id: str) -> DocumentItem | None:
        return self.documents.get(doc_id)

    def ensure_document(self, doc: DocumentItem) -> DocumentItem:
        existing = self.documents.setdefault(doc.doc_id, doc)
        return existing

    def missing_documents(self) -> list[DocumentItem]:
        return [d for d in self.documents.values() if d.status not in (DocStatus.VALIDATED,)]

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "contact_id": self.contact_id,
            "channel": self.channel,
            "stage": self.stage.value,
            "visa_category": self.visa_category,
            "profile": self.profile,
            "documents": {k: v.to_dict() for k, v in self.documents.items()},
            "eligibility": self.eligibility,
            "messages": [m.to_dict() for m in self.messages],
            "report_path": self.report_path,
            "human_handoff": self.human_handoff,
            "pending": self.pending,
            "risks": self.risks,
            "tool_log": self.tool_log,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Case:
        return cls(
            case_id=d["case_id"],
            contact_id=d["contact_id"],
            channel=d["channel"],
            stage=Stage(d["stage"]),
            visa_category=d.get("visa_category"),
            profile=d.get("profile", {}),
            documents={k: DocumentItem.from_dict(v) for k, v in d.get("documents", {}).items()},
            eligibility=d.get("eligibility", {}),
            messages=[Message.from_dict(m) for m in d.get("messages", [])],
            report_path=d.get("report_path"),
            human_handoff=d.get("human_handoff", False),
            pending=d.get("pending"),
            risks=d.get("risks", []),
            tool_log=d.get("tool_log", []),
            created_at=d.get("created_at", 0.0),
            updated_at=d.get("updated_at", 0.0),
        )
