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


class NothingDone(ToolFailed):
    """A change stopped before it did anything, so there is nothing to undo."""


class NotConfirmed(ToolFailed):
    """A change reported no error, but a look afterwards shows that it didn't work."""


class ToolRefused(Exception):
    """The request is not allowed. The message is written so that the model can explain it."""


@dataclass(frozen=True)
class Label:
    """What the user reads about one use of a tool, while it runs and once it has worked."""

    running: str
    finished: str


@dataclass(frozen=True)
class ToolResult:
    """`files_read` are files whose content is in `text`. The answer lists them for the person."""

    text: str
    is_error: bool = False
    files_read: tuple[str, ...] = ()


@dataclass(frozen=True)
class Tool:
    """A read-only check that a model can ask for.

    `func` takes the arguments described by `input_schema` and returns text, or a ToolResult to
    say more. It must validate them itself, because not every backend enforces the schema.

    `progress` tells the user what is happening, and `finished` what was done, once it worked.
    `detail` can replace both for one request. It sees the arguments before they are checked, so
    it returns None unless it recognises them.
    """

    name: str
    description: str
    progress: str
    finished: str
    input_schema: dict[str, Any]
    func: Callable[..., str | ToolResult]
    detail: Callable[[dict[str, Any]], Label | None] = lambda arguments: None


@dataclass(frozen=True)
class SavedFile:
    """What is needed to put a file back as it was before a change. Never what is in it.

    The hashes are those of the content before and after the change, and None stands for no file.
    `copy` is Tuxly's own copy of the old version, and `mode` has the permissions of the file. A
    file of the system is restored by the root helper from a backup of its own, which it finds by
    `root_undo`. Then `copy` is only for showing what would change.
    """

    path: str
    old_sha256: str | None
    new_sha256: str | None = None
    copy: str = ""
    mode: int = 0
    root_undo: str = ""


@dataclass(frozen=True)
class Change:
    """One change to the system, ready to be shown to the user and then made.

    Everything here is written by Tuxly, not by the model, except `reason`. `make` runs only after
    the user has approved, and does exactly what `command` says. `details` is shown in full, for
    example the lines of a file that change. `cancel` stops `make` when the user stops the answer.

    `needs_backup` marks a change that could keep the computer from starting, or take away
    something that the system depends on. `backup` saves what is about to be replaced, before
    `make`. A plan refuses the first without the second. After `make`, `old_version` returns where
    the file is that can be put back, if there is one, and `saved_file` what undoing it needs.

    `undo` says how to undo this, or that it isn't possible, so that the user knows before they
    decide. It is empty if Tuxly doesn't know, and for a step, because the plan has said it. After
    `make`, `undo_now` is the same as in an Effect.

    `only_reads` marks something that changes nothing, but needs a yes first, because the system
    then asks for the password. Only the tools in `calling.READING_TOOLS` may set it.

    `part_of` says which step of which plan this is, and `difference` what is not as the plan
    showed it.

    `log_details` allows keeping `details` in the activity log. Leave it off if they can have the
    content of a file in them. `not_logged` says why this can't be noted there, so that the user
    knows before they decide.
    """

    command: str
    explanation: str
    risk: Risk
    needs_root: bool
    make: Callable[[], str]
    reason: str = ""
    details: str = ""
    cancel: Callable[[], None] = lambda: None
    needs_backup: bool = False
    backup: Callable[[], object] | None = None
    old_version: Callable[[], str | None] = lambda: None
    saved_file: Callable[[], SavedFile | None] = lambda: None
    undo: str = ""
    undo_now: Callable[[str | None], str] | None = None
    part_of: "PlanPart | None" = None
    difference: str = ""
    log_details: bool = False
    not_logged: str = ""
    only_reads: bool = False


@dataclass(frozen=True)
class Effect:
    """What a change should lead to, how to check that, and how to undo it.

    Written by Tuxly from the arguments of a ChangeTool. It remembers how things are at that moment,
    so it is made once for the plan, and again right before the change. Nothing here changes
    anything.

    `action`, `expected` and `undo` are parts of sentences: "create the folder ~/x", "~/x is
    there", "delete the folder ~/x". `unchecked` is what Tuxly can't look at itself, and `problem`
    says why the change can't work as things are now.

    `check` gets the text that the change returned, and raises ToolFailed if the change didn't
    really work. `undo_now` compares with how things were, and returns how to undo exactly what is
    different, or nothing if there is no difference. It gets the path of the old version, if any.
    """

    action: str
    expected: str
    undo: str
    check: Callable[[str], None]
    undo_now: Callable[[str | None], str]
    unchecked: str = ""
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
    unchecked: str = ""
    backup_first: bool = False
    reason: str = ""
    details: str = ""
    waits_for: int | None = None


@dataclass(frozen=True)
class Plan:
    """Several changes that belong together. `goal` comes from the model.

    Saying yes to a plan makes no change yet. Each step is shown again as a Change, and is only
    made after its own yes. `not_logged` is the same as in a Change.
    """

    goal: str
    steps: tuple[PlannedStep, ...]
    not_logged: str = ""


@dataclass(frozen=True)
class PlanPart:
    """The place of a change in a plan. `plan` is the same object that the user said yes to."""

    plan: Plan
    number: int


@dataclass(frozen=True)
class PlanStep:
    """How far a plan is. Sent when a step starts and when it ends.

    `unconfirmed` means that the change was made, but the check didn't find what it should have
    led to. `message` says what the check found, or what went wrong. `undo` is a whole sentence
    about how to undo what the step did, and empty if it did nothing.
    """

    type: ClassVar[str] = "plan_step"
    plan: Plan
    number: int
    total: int
    action: str
    status: Literal["running", "done", "unconfirmed", "failed", "declined"]
    message: str = ""
    undo: str = ""


@dataclass(frozen=True)
class ChangeEnded:
    """How an approved change ended. `change` is the same object that the user was asked about.

    `result` is None if it was stopped halfway, so that it may or may not have finished.
    `not_logged` says why the activity log doesn't have this end, if it doesn't.
    """

    change: Change
    result: ToolResult | None
    not_logged: str = ""


# Shows a change or a whole plan to the user, and returns True only if they say yes. It must say
# no to anything it doesn't know how to show.
Approve = Callable[[Change | Plan], Awaitable[bool]]
# Tells the user how a change ended, or how far a plan is. It only informs: asking is left to
# Approve, and a problem while reporting changes nothing.
Report = Callable[[ChangeEnded | PlanStep], Awaitable[None]]


@dataclass(frozen=True)
class ChangeTool:
    """A tool that changes the system.

    `plan` checks the arguments and returns the change, without making it. It can't be run like a
    Tool: the only way to make the change is `use_tool`, which asks the user first. `finished` is
    only shown when the change was made.

    `effect` takes the same arguments, without the reason. Only tools that have it can be a step of
    a plan. Two have none: the tool that makes plans, which returns a Plan from `plan`, and the one
    that reads the health of a disk, which changes nothing.
    """

    name: str
    description: str
    progress: str
    finished: str
    input_schema: dict[str, Any]
    plan: Callable[..., Change | Plan]
    detail: Callable[[dict[str, Any]], Label | None] = lambda arguments: None
    effect: Callable[..., Effect] | None = None
