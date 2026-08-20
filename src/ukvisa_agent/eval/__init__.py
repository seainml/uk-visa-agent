"""评测层：数据集 + runner + 指标。"""

from .dataset import DatasetError, EvalCase, load_dataset
from .metrics import CaseResult, EvalSummary, aggregate
from .runner import main as eval_main

__all__ = ["DatasetError", "EvalCase", "load_dataset", "CaseResult", "EvalSummary", "aggregate", "eval_main"]
