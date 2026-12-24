"""What a tool is. Nothing here knows about any particular model."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Literal

Risk = Literal["low", "medium", "high"]


class ToolInputError(ValueError):
    """The model passed an argument the tool does not accept."""


class ToolFailed(Exception):
    """The tool could not do its job. The message says why."""


class ToolRefused(Exception):
    """The request is not allowed. The message is written so that the model can explain it."""


@dataclass(frozen=True)
class Label:
    """What the user reads about one use of a tool, while it runs and once it has worked."""

    running: str
    finished: str


@dataclass(frozen=True)
class Tool:
    """A read-only check that a model can ask for.

    `func` takes the arguments described by `input_schema` and returns text. It must validate
    them itself, because not every backend enforces the schema.

    `progress` tells the user what is happening, and `finished` what was done, once it worked.
    `detail` can replace both for one request. It sees the arguments before they are checked, so
    it returns None unless it recognises them.
    """

    name: str
    description: str
    progress: str
    finished: str
    input_schema: dict[str, Any]
    func: Callable[..., str]
    detail: Callable[[dict[str, Any]], Label | None] = lambda arguments: None


@dataclass(frozen=True)
class Change:
    """One change to the system, ready to be shown to the user and then made.

    Everything here is written by Tuxly, not by the model, except `reason`. `make` runs only after
    the user has approved, and does exactly what `command` says. `details` is shown in full, for
    example the lines of a file that change. `cancel` stops `make` when the user stops the answer.

    `can_stop_startup` marks a change that could keep the computer from starting. `backup` saves
    what is about to be replaced, before `make`, and returns where. A plan refuses the first
    without the second.
    """

    command: str
    explanation: str
    risk: Risk
    needs_root: bool
    make: Callable[[], str]
    reason: str = ""
    details: str = ""
    cancel: Callable[[], None] = lambda: None
    can_stop_startup: bool = False
    backup: Callable[[], str] | None = None


@dataclass(frozen=True)
class Effect:
    """What a change should lead to, how to check that, and how to undo it.

    Written by Tuxly from the arguments of a ChangeTool, just before the change, so that it can
    compare before and after. Nothing here changes anything.

    `action`, `expected` and `undo` are parts of sentences: "create the folder ~/x", "~/x is
    there", "delete the folder ~/x". `problem` says why the change can't work as things are now.

    `check` gets the text that the change returned, and raises ToolFailed if the change didn't
    really work. `undo_now` compares with how things were, and returns how to undo exactly what is
    different, or nothing if there is no difference. It gets the path of the backup, if any.
    """

    action: str
    expected: str
    undo: str
    check: Callable[[str], None]
    undo_now: Callable[[str | None], str]
    problem: str = ""
    # A file or folder that the change creates, and that must not be there before.
    creates: Path | None = None


@dataclass(frozen=True)
class PlannedStep:
    """One step of a plan, ready to be shown.

    Like a Change it is written by Tuxly, except `reason`. If `waits_for` has the number of an
    earlier step, this one can't be worked out before that is done. Then `command` and `risk` are
    not known yet, and `explanation` says why.
    """

    tool: str
    # As JSON, so that nothing can change them after the user has seen the plan.
    arguments: str = field(repr=False)
    action: str
    command: str
    explanation: str
    risk: Risk | None
    needs_root: bool
    expected: str
    undo: str
    backup_first: bool = False
    reason: str = ""
    details: str = ""
    waits_for: int | None = None


@dataclass(frozen=True)
class Plan:
    """Several changes that belong together. `goal` comes from the model.

    Saying yes to a plan makes no change yet. Each step is shown again as a Change, and is only
    made after its own yes.
    """

    goal: str
    steps: tuple[PlannedStep, ...]


@dataclass(frozen=True)
class PlanStep:
    """How far a plan is. Sent when a step starts and when it ends."""

    type: ClassVar[str] = "plan_step"
    number: int
    total: int
    action: str
    status: Literal["running", "done", "failed", "declined"]
    # What the check found, or what went wrong.
    message: str = ""


# Shows a change or a whole plan to the user, and returns True only if they say yes. It must say
# no to anything it doesn't know how to show.
Approve = Callable[[Change | Plan], Awaitable[bool]]
# Tells the user how far a plan is.
Report = Callable[[PlanStep], Awaitable[None]]


@dataclass(frozen=True)
class ChangeTool:
    """A tool that changes the system.

    `plan` checks the arguments and returns the change, without making it. It can't be run like a
    Tool: the only way to make the change is `use_tool`, which asks the user first. `finished` is
    only shown when the change was made.

    `effect` takes the same arguments, without the reason. Only tools that have it can be a step of
    a plan. The one tool that makes plans returns a Plan from `plan`, and has none.
    """

    name: str
    description: str
    progress: str
    finished: str
    input_schema: dict[str, Any]
    plan: Callable[..., Change | Plan]
    detail: Callable[[dict[str, Any]], Label | None] = lambda arguments: None
    effect: Callable[..., Effect] | None = None


@dataclass(frozen=True)
class ToolResult:
    text: str
    is_error: bool = False
