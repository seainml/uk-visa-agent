"""交付层：申请就绪报告生成与渲染。"""

from .report import CaseReport, Gap, ReportRow, build_and_save_report, build_report, evaluate_risks

__all__ = ["CaseReport", "Gap", "ReportRow", "build_and_save_report", "build_report", "evaluate_risks"]
