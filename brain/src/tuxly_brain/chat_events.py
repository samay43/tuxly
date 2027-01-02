"""What a saved event must look like.

The file can be damaged, or changed by hand. One bad event must not keep a chat from being opened
or continued, and it must not make a card claim something that was never saved.
"""

from collections.abc import Iterable
from typing import Any, get_args

from .backends.base import ErrorKind
from .tools.base import Risk

NUMBER = int | float
RISKS = set(get_args(Risk))

CHANGE = {
    "command": str,
    "explanation": str,
    "risk": RISKS,
    "needs_root": bool,
    "reason": str,
    "details": str,
}
STEP_OF_PLAN = {"plan": str, "number": int, "total": int, "difference": str}
PLANNED_STEP = {
    **CHANGE,
    "action": str,
    "risk": {*RISKS, None},
    "expected": str,
    "unchecked": str,
    "undo": str,
    "backup_first": bool,
    "waits_for": int | None,
}
TOOL = {"id": str, "name": str, "label": str, "makes_changes": bool}
EVENTS: dict[str, dict[str, Any]] = {
    "text": {"text": str},
    "tool_start": TOOL,
    "tool_end": {**TOOL, "duration_ms": NUMBER, "is_error": bool},
    "approval": {"id": str, "timeout_s": NUMBER},
    "approval_end": {"id": str, "outcome": {"approved", "denied", "expired", "stopped"}},
    "approval_result": {"id": str, "outcome": {"done", "failed", "unknown"}, "text": str},
    "plan_step": {
        "id": str,
        "number": int,
        "status": {"running", "done", "unconfirmed", "failed", "declined"},
        "message": str,
        "undo": str,
    },
    "done": {"answer": str},
    "error": {"message": str, "kind": set(get_args(ErrorKind))},
    "stopped": {},
}
REQUESTS: dict[str, dict[str, Any]] = {
    "change": CHANGE,
    "plan": {"goal": str, "steps": [PLANNED_STEP]},
}


def _fits(value: Any, shape: Any) -> bool:
    """`shape` is a type, a set of allowed values, or a dict or list with shapes in it."""
    match shape:
        case dict():
            return isinstance(value, dict) and all(
                key in value and _fits(value[key], inner) for key, inner in shape.items()
            )
        case [inner]:
            return isinstance(value, list) and all(_fits(item, inner) for item in value)
        case set():
            return isinstance(value, str | None) and value in shape
    return isinstance(value, shape)


def _is_event(event: Any) -> bool:
    if not isinstance(event, dict) or not isinstance(event.get("type"), str):
        return False
    shape = EVENTS.get(event["type"])
    if shape is None or not _fits(event, shape):
        return False
    # Only there if the activity log doesn't have something, in a question or a result. Chats that
    # were saved before a change had `undo` don't have that either.
    if not all(isinstance(event.get(name, ""), str) for name in ("not_logged", "undo")):
        return False
    if event["type"] == "done":
        return isinstance(event.get("own_words", ""), str)
    if event["type"] != "approval":
        return True
    kind = event.get("kind")
    request = REQUESTS.get(kind) if isinstance(kind, str) else None
    return (
        request is not None
        and _fits(event, request)
        # Chats that were saved before this field existed have none, and only had real changes.
        and isinstance(event.get("only_reads", False), bool)
        and ("step" not in event or _fits(event["step"], STEP_OF_PLAN))
    )


def readable(events: Iterable[Any]) -> list[dict[str, Any]]:
    """Up to the first event that isn't one.

    What comes after it is left out too. Otherwise a missing decision or result would look like one
    that never came. Like this, the turn is cut off, and nobody claims to know how it went.
    """
    kept = []
    for event in events:
        if not _is_event(event):
            break
        kept.append(event)
    return kept
