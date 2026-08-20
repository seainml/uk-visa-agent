"""知识层：知识包加载、检索、引用合并。"""

from .loader import KnowledgeBase, KnowledgeError, default_knowledge_dir, load_knowledge_base
from .schema import (
    SCHEMA_VERSION,
    ChangelogEntry,
    EligibilityRule,
    FAQItem,
    KnowledgeCheck,
    KnowledgeDocument,
    KnowledgePackage,
    ProfileField,
    RiskFlag,
)

__all__ = [
    "KnowledgeBase",
    "KnowledgeError",
    "default_knowledge_dir",
    "load_knowledge_base",
    "ChangelogEntry",
    "EligibilityRule",
    "FAQItem",
    "KnowledgeCheck",
    "KnowledgeDocument",
    "KnowledgePackage",
    "ProfileField",
    "RiskFlag",
    "SCHEMA_VERSION",
]
