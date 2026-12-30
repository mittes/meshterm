"""MeshCore repeater screens.

Split from the former single-module screens/repeater.py into focused
modules (constants, formatting, widgets, login, console, renderers,
trace, dashboard). The public API is re-exported here so existing
``from screens.repeater import ...`` imports keep working unchanged.
"""

from .console import ConsoleInput
from .constants import (
    LEFT_SECTIONS,
    MANUAL_SECTIONS,
    PERM_ROLES,
    QUICK_COMMANDS,
    QUICK_ROWS_PER_ROW,
    RADIO_CLI_COMMANDS,
    RIGHT_SECTIONS,
    SECTION_TITLES,
    SECTIONS,
)
from .dashboard import RepeaterDashboard
from .formatting import _fmt_reading, _fmt_timeago, _fmt_value
from .login import Repeater, RepeaterLogin
from .widgets import SectionCollapsible

__all__ = [
    "ConsoleInput",
    "LEFT_SECTIONS",
    "MANUAL_SECTIONS",
    "PERM_ROLES",
    "QUICK_COMMANDS",
    "QUICK_ROWS_PER_ROW",
    "RADIO_CLI_COMMANDS",
    "RIGHT_SECTIONS",
    "SECTIONS",
    "SECTION_TITLES",
    "Repeater",
    "RepeaterDashboard",
    "RepeaterLogin",
    "SectionCollapsible",
    "_fmt_reading",
    "_fmt_timeago",
    "_fmt_value",
]
