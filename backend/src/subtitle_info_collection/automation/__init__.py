"""自动化脚本集成入口。"""

from .classic_lines import (
    ClassicLinesAutomationOptions,
    ClassicLinesAutomationResult,
    ClassicLinesAutomationRunner,
)
from .todays_lines import TodaysLinesAutomationOptions, TodaysLinesAutomationRunner

__all__ = [
    "TodaysLinesAutomationOptions",
    "TodaysLinesAutomationRunner",
    "ClassicLinesAutomationOptions",
    "ClassicLinesAutomationResult",
    "ClassicLinesAutomationRunner",
]