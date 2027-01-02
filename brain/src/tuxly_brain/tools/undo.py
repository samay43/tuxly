"""Undoes the change of a file that is in the activity log. It is a change like any other."""

import asyncio
import json
from datetime import datetime

from . import activity_log
from .base import Approve, Change, Report, SavedFile, ToolFailed, ToolResult
from .calling import call, make_if_approved
from .config_files import undo_edit

NAME = "undo"


def _plan(entry_id: str) -> Change:
    try:
        entry = activity_log.find(entry_id)
    except activity_log.ActivityLogError as error:
        raise ToolFailed(f"{error}.") from None
    if entry is None or entry.ended_at is None or not entry.can_undo:
        days = activity_log.OFFER_UNDO.days
        raise ToolFailed(
            "Tuxly can't undo this by itself. It can only put back files that it changed in the "
            f"last {days} days."
        )
    when = f"{datetime.fromisoformat(entry.ended_at).astimezone():%Y-%m-%d %H:%M}"
    return undo_edit(SavedFile(**json.loads(entry.saved_file)), when)


async def undo(entry_id: str, approve: Approve, report: Report | None = None) -> ToolResult:
    """Ask the user about undoing this entry of the log, and do it after a yes."""
    change = await asyncio.to_thread(call, _plan, entry_id)
    if isinstance(change, ToolResult):
        return change
    result = await make_if_approved(change, activity_log.record_change(NAME), approve, report)
    return result or ToolResult("Nothing was undone.", is_error=True)
