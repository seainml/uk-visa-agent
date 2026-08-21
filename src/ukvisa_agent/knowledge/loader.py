"""知识包加载器：读取 knowledge/ 目录下的 YAML 知识包。

职责：
- 读取 _index.yaml 得到类别索引（id -> 文件名）；
- 加载每个知识包并校验；
- 解析跨包引用（如 required_documents.refs -> document_rules）；
- 校验 id 唯一性、版本与 changelog 一致性等治理规则（见 knowledge-engineering.md §6）。
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from .schema import KnowledgeError, KnowledgePackage, parse_package

_INDEX_FILE = "_index.yaml"


class KnowledgeBase:
    """已加载的知识包集合。"""

    def __init__(self, packages: dict[str, KnowledgePackage], common_rules: KnowledgePackage | None = None):
        self.packages: dict[str, KnowledgePackage] = packages
        self.common_rules: KnowledgePackage | None = common_rules

    def get(self, category_id: str) -> KnowledgePackage:
        try:
            return self.packages[category_id]
        except KeyError:
            raise KnowledgeError(f"未知签证类别: {category_id}") from None

    def categories(self) -> list[KnowledgePackage]:
        return list(self.packages.values())

    def resolve_document(self, category_id: str, doc_id: str):
        """返回类别包中的文档定义（合并 common_rules 引用后的视图）。"""
        pkg = self.get(category_id)
        doc = pkg.doc_by_id(doc_id)
        if doc is None:
            raise KnowledgeError(f"类别 {category_id} 无文档 {doc_id}")
        return doc

    def merged_checks(self, category_id: str, doc_id: str) -> list:
        """文档的校验项 = 本地 checks + refs 引用的通用规则 checks。"""
        pkg = self.get(category_id)
        doc = pkg.doc_by_id(doc_id)
        if doc is None:
            raise KnowledgeError(f"类别 {category_id} 无文档 {doc_id}")
        checks = list(doc.checks)
        if self.common_rules is not None:
            for ref in doc.refs:
                rule_id = ref.split("#")[-1]
                rule_doc = self.common_rules.doc_by_id(rule_id)
                if rule_doc is None:
                    raise KnowledgeError(f"引用不存在: {ref}")
                for c in rule_doc.checks:
                    if not any(existing.id == c.id for existing in checks):
                        checks.append(c)
        return checks

    def search_faq(self, query: str, category_id: str | None = None, top_k: int = 3) -> list:
        """检索 FAQ。

        中文无分词，采用双通道评分：
        1) 关键词/问题子串命中（+2，中文场景主力）；
        2) 英文 token 重叠（+1）。
        """
        scored: list[tuple[float, object]] = []
        qtokens = set(_tokenize(query))
        for cid, pkg in self.packages.items():
            if category_id and cid != category_id:
                continue
            for item in pkg.faq:
                score = 0.0
                for kw in item.keywords + [item.q]:
                    if kw and kw in query:
                        score += 2.0
                hay = set(_tokenize(item.q)) | set(_tokenize(" ".join(item.keywords)))
                if hay:
                    score += float(len(qtokens & hay))
                if score > 0:
                    scored.append((score, item))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [item for _, item in scored[:top_k]]


def _tokenize(text: str) -> list[str]:
    return re.findall(r"[\w\u4e00-\u9fff]+", text.lower())


def load_knowledge_base(knowledge_dir: str | Path | None = None) -> KnowledgeBase:
    """从目录加载知识包。知识目录结构：
    knowledge/
      _index.yaml          # categories: {id: file.yaml}, common_rules: document_rules.yaml
      <category>.yaml
      document_rules.yaml
    knowledge_dir=None 时使用仓库内置目录。
    """
    root = Path(knowledge_dir) if knowledge_dir is not None else default_knowledge_dir()
    index_path = root / _INDEX_FILE
    if not index_path.exists():
        raise KnowledgeError(f"缺少索引文件: {index_path}")

    with index_path.open(encoding="utf-8") as f:
        index = yaml.safe_load(f) or {}

    packages: dict[str, KnowledgePackage] = {}
    common_rules: KnowledgePackage | None = None

    common_file = index.get("common_rules")
    if common_file:
        common_rules = _load_one(root / common_file, root)

    for category_id, filename in (index.get("categories") or {}).items():
        pkg = _load_one(root / filename, root)
        if pkg.id != category_id:
            raise KnowledgeError(f"索引 id {category_id} 与文件内 id {pkg.id} 不一致: {filename}")
        packages[category_id] = pkg

    _validate(packages, common_rules)
    return KnowledgeBase(packages=packages, common_rules=common_rules)


def _load_one(path: Path, root: Path) -> KnowledgePackage:
    if not path.exists():
        raise KnowledgeError(f"知识包文件不存在: {path}")
    with path.open(encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    required = ("id", "name", "version", "last_reviewed", "review_status")
    missing = [k for k in required if k not in raw]
    if missing:
        raise KnowledgeError(f"{path.name}: 缺少必填字段 {missing}")
    pkg = parse_package(
        id=str(raw["id"]),
        name=str(raw["name"]),
        version=str(raw["version"]),
        last_reviewed=str(raw["last_reviewed"]),
        review_status=str(raw["review_status"]),
        raw=raw,
        source_path=str(path.relative_to(root)),
    )
    return pkg


def _validate(packages: dict[str, KnowledgePackage], common_rules: KnowledgePackage | None = None) -> None:
    """治理检查：id 唯一、check id 全局唯一、版本与 changelog 一致、ref 完整性、复审时效。"""
    import datetime
    import logging

    logger = logging.getLogger(__name__)
    seen_doc_ids: set[str] = set()
    seen_check_ids: set[str] = set()
    stale_after = datetime.timedelta(days=180)
    for pkg in packages.values():
        # 复审时效：last_reviewed 超 180 天 → 警告（防知识过期）
        try:
            reviewed = datetime.date.fromisoformat(pkg.last_reviewed)
            if datetime.date.today() - reviewed > stale_after:
                logger.warning(
                    "知识包 %s 距上次复审已超过 180 天（%s），请安排复审",
                    pkg.id,
                    pkg.last_reviewed,
                )
        except ValueError:
            logger.warning("知识包 %s 的 last_reviewed 格式非法: %s", pkg.id, pkg.last_reviewed)
        # 官方来源复审时效（UK 官网条款变更策略）
        for src in pkg.sources:
            if not src.retrieved_at:
                logger.warning("知识包 %s 的来源 %s 缺少 retrieved_at（无法跟踪官网变更）", pkg.id, src.url)
                continue
            try:
                retrieved = datetime.date.fromisoformat(src.retrieved_at)
                if datetime.date.today() - retrieved > datetime.timedelta(days=src.review_interval_days):
                    logger.warning(
                        "知识包 %s 的官方来源已到复审期（%s，%s 天前核对）: %s",
                        pkg.id,
                        src.url,
                        (datetime.date.today() - retrieved).days,
                        src.title,
                    )
            except ValueError:
                logger.warning("知识包 %s 来源 %s 的 retrieved_at 格式非法: %s", pkg.id, src.url, src.retrieved_at)
        for doc in pkg.required_documents:
            if doc.id in seen_doc_ids:
                raise KnowledgeError(f"文档 id 重复: {doc.id}")
            seen_doc_ids.add(doc.id)
            # ref 引用完整性（加载时校验，而非等到运行时）
            for ref in doc.refs:
                rule_id = ref.split("#")[-1]
                if common_rules is None or common_rules.doc_by_id(rule_id) is None:
                    raise KnowledgeError(f"{pkg.id}/{doc.id}: 引用不存在 {ref}")
            for c in doc.checks:
                if c.id in seen_check_ids:
                    raise KnowledgeError(f"check id 重复: {c.id}")
                seen_check_ids.add(c.id)
        if pkg.changelog and pkg.changelog[0].version != pkg.version:
            raise KnowledgeError(
                f"{pkg.id}: changelog 首条版本 {pkg.changelog[0].version} 与当前版本 {pkg.version} 不一致"
            )


def default_knowledge_dir() -> Path:
    """项目 knowledge/ 目录（相对本文件向上三级）。"""
    return Path(__file__).resolve().parents[3] / "knowledge"


def audit_official_sources(knowledge_dir: str | Path | None = None) -> list[dict]:
    """审计官方来源复审状态：返回每条来源的 {package, title, url, retrieved_at, interval_days, due}。

    due=True 表示已超过复审周期，需要重新核对官网条款。
    """
    import datetime

    kb = load_knowledge_base(knowledge_dir)
    today = datetime.date.today()
    out: list[dict] = []
    for pkg in kb.packages.values():
        for src in pkg.sources:
            due = True
            days_ago: int | None = None
            if src.retrieved_at:
                try:
                    retrieved = datetime.date.fromisoformat(src.retrieved_at)
                    days_ago = (today - retrieved).days
                    due = days_ago > src.review_interval_days
                except ValueError:
                    pass
            out.append(
                {
                    "package": pkg.id,
                    "title": src.title or src.url,
                    "url": src.url,
                    "retrieved_at": src.retrieved_at,
                    "interval_days": src.review_interval_days,
                    "due": due,
                    "days_ago": days_ago,
                }
            )
    return out
