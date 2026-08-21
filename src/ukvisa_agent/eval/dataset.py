"""评测数据集：YAML 加载与校验。

格式见 docs/eval.md。每个用例 = 用户侧对话脚本 + 终态断言。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


class DatasetError(Exception):
    pass


@dataclass
class EvalCase:
    id: str
    category: str
    description: str
    script: list[dict[str, Any]]
    final_expect: dict[str, Any]
    source: str = ""
    persona: dict[str, Any] = field(default_factory=dict)  # LLM 模拟客户画像（可选）

    @property
    def turn_expects(self) -> list[dict[str, Any] | None]:
        return [t.get("expect") for t in self.script]


def load_dataset(dataset_dir: str | Path) -> list[EvalCase]:
    root = Path(dataset_dir)
    cases: list[EvalCase] = []
    for path in sorted(root.glob("*.yaml")):
        with path.open(encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
        cases.append(_parse_case(raw, path.name))
    if not cases:
        raise DatasetError(f"目录 {root} 下没有评测用例（*.yaml）")
    return cases


def _parse_case(raw: dict[str, Any], source: str) -> EvalCase:
    required = ("id", "category", "script", "final_expect")
    missing = [k for k in required if k not in raw]
    if missing:
        raise DatasetError(f"{source}: 缺少 {missing}")
    script = raw["script"]
    if not isinstance(script, list) or not all(isinstance(t, dict) and "user" in t for t in script):
        raise DatasetError(f"{source}: script 必须是 [{{user: ...}}] 列表")
    return EvalCase(
        id=str(raw["id"]),
        category=str(raw["category"]),
        description=str(raw.get("description", "")),
        script=script,
        final_expect=raw["final_expect"],
        source=source,
        persona=raw.get("persona", {}) or {},
    )
