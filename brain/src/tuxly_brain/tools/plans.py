"""Plans: several changes that belong together, shown as a whole and then made one by one.

A plan can do nothing that its steps can't do by themselves. Each step is a call of a tool that
changes something. It is prepared again right before it is made, so all the checks of that tool
count again, and the user approves exactly what happens. Then Tuxly looks whether it worked. The
first step that doesn't work, or that the user says no to, ends the plan.
"""

import asyncio
import json
import re
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

from . import memory_store
from .activity_log import Recorded, record_plan
from .base import (
    Approve,
    Change,
    ChangeTool,
    Effect,
    NotConfirmed,
    NothingDone,
    Plan,
    PlannedStep,
    PlanPart,
    PlanStep,
    Report,
    ToolFailed,
    ToolInputError,
    ToolRefused,
    ToolResult,
)
from .calling import (
    ask_and_log,
    begin,
    call,
    explain,
    make_if_approved,
    problem_with,
    save_soon,
    tell,
    with_log_problem,
)
from .changing import check_reason
from .redact import redact

NAME = "run_plan"
EDIT = "edit_config_file"
MIN_STEPS = 2
MAX_STEPS = 8
MAX_GOAL = 150
# Long enough for the end of what an installer prints, and for the paths in an undo command.
MAX_PROBLEM = 4000
RISKS = ("low", "medium", "high")

NO_BACKUP = (
    "this could keep the computer from starting or take away something that the system depends on, "
    "and Tuxly can't make a backup of it first. So it can't be a step of a plan."
)
SAID_NO = (
    "Nothing was changed: the person said no to the plan, or didn't answer in time. Respect that: "
    "don't make its changes one by one or propose the same plan again. Finish your answer without "
    "it."
)
WHAT_NOW = (
    "Tell the person what was done, what was not, and how to undo what was done. Say nothing more "
    "than what is written here. Don't make the remaining changes in another way. You can look into "
    "what went wrong with tools that only read, and suggest what to do next."
)


# What brings a program that a step needs, on Fedora and on Ubuntu and Debian.
BRINGS = {
    "pip": re.compile(r"python3[\d.]*(-(venv|full|pip))?"),
    "npm": re.compile(r"npm|nodejs[\d.]*(-npm)?"),
    "cargo": re.compile(r"cargo(-[\d.]+)?|rust-all"),
    "git": re.compile(r"git(-core)?"),
    "flatpak": re.compile(r"flatpak"),
}


# Making a plan


def _arguments(step: PlannedStep) -> dict[str, Any]:
    return json.loads(step.arguments)


def _effect(tool: ChangeTool, arguments: dict[str, Any]) -> Effect:
    if tool.effect is None:
        raise ToolRefused(f"{tool.name} can't be a step of a plan.")
    return tool.effect(**{name: arguments[name] for name in arguments if name != "reason"})


def _prepare(tool: ChangeTool, arguments: dict[str, Any]) -> tuple[Change, Effect]:
    """Work out a step as things are now. Raises an error if it can't be made."""
    change = tool.plan(**arguments)
    if not isinstance(change, Change):
        raise ToolRefused("a plan can't be a step of a plan.")
    if change.needs_backup and change.backup is None:
        raise ToolRefused(NO_BACKUP)
    effect = _effect(tool, arguments)
    if effect.problem:
        raise ToolFailed(effect.problem)
    return change, effect


def _waits_for(name: str, arguments: dict[str, Any], earlier: Sequence[PlannedStep]) -> int | None:
    """The number of an earlier step that could bring what this one still needs."""
    for number, step in enumerate(earlier, 1):
        given = _arguments(step)
        installs = step.tool == "system_packages" and given["operation"] == "install"
        match name:
            case "system_packages":
                # The vendor's packages are unknown until its repository is there.
                helps = step.tool == "add_vendor_repository"
            case "change_service":
                # The name of a package doesn't say which services it has.
                helps = installs
            case "developer_packages" if arguments["manager"] == "pip" and not arguments.get(
                "environment"
            ):
                # Then pip is blocked, whatever is installed.
                helps = False
            case "flatpak_app" | "clone_repository" | "developer_packages":
                program = {"flatpak_app": "flatpak", "clone_repository": "git"}.get(name)
                brings = BRINGS[program or arguments["manager"]]
                helps = installs and any(map(brings.fullmatch, given["packages"]))
            case _:
                helps = False
        if helps:
            return number
    return None


def _one_line(text: str, limit: int | None = MAX_PROBLEM) -> str:
    """Output of commands can have line breaks and characters that move the cursor."""
    line = " ".join("".join(char if char.isprintable() else " " for char in text).split())
    return line if limit is None or len(line) <= limit else f"{line[:limit]}..."


def _plan_step(
    tool: ChangeTool, arguments: dict[str, Any], earlier: Sequence[PlannedStep]
) -> tuple[PlannedStep, Effect]:
    common = {"tool": tool.name, "arguments": json.dumps(arguments, ensure_ascii=False)}
    try:
        change, effect = _prepare(tool, arguments)
    except ToolFailed as error:
        # Not possible now. That is fine if an earlier step takes care of it.
        number = _waits_for(tool.name, arguments, earlier)
        if number is None:
            raise
        reason = check_reason(arguments["reason"])
        effect = _effect(tool, arguments)
        return PlannedStep(
            **common,
            action=effect.action,
            command="",
            explanation=f"Not possible yet: {_one_line(redact(str(error)), 200)} It may be after "
            f"step {number}. If it isn't, the plan stops there.",
            risk=None,
            needs_root=tool.name in ("system_packages", "change_service"),
            expected=effect.expected,
            undo=effect.undo,
            unchecked=effect.unchecked,
            reason=reason,
            waits_for=number,
        ), effect
    return PlannedStep(
        **common,
        action=effect.action,
        command=change.command,
        explanation=change.explanation,
        risk=change.risk,
        needs_root=change.needs_root,
        expected=effect.expected,
        undo=effect.undo,
        unchecked=effect.unchecked,
        backup_first=change.backup is not None,
        reason=change.reason,
        details=change.details,
    ), effect


def _check_step(tools: Mapping[str, ChangeTool], step: Any) -> tuple[ChangeTool, dict[str, Any]]:
    if not isinstance(step, dict) or set(step) != {"tool", "arguments"}:
        raise ToolInputError("a step has exactly two fields, tool and arguments")
    name, arguments = step["tool"], step["arguments"]
    if not isinstance(name, str) or name not in tools:
        raise ToolRefused(f"a step can only use one of these tools: {', '.join(tools)}.")
    if not isinstance(arguments, dict):
        raise ToolInputError("arguments must be an object")
    if problem := problem_with(tools[name], arguments):
        raise ToolInputError(problem)
    return tools[name], arguments


def _is_same(step: PlannedStep, other: PlannedStep) -> bool:
    if step.tool == EDIT == other.tool:
        # One file can be edited in several places.
        return {**_arguments(step), "reason": ""} == {**_arguments(other), "reason": ""}
    return (step.tool, step.action) == (other.tool, other.action)


def make_plan(tools: Mapping[str, ChangeTool], goal: Any, steps: Any) -> Plan:
    """Check every step as far as that is possible now. Nothing is changed or asked."""
    if (
        not isinstance(goal, str)
        or not goal.strip()
        or len(goal) > MAX_GOAL
        or not goal.isprintable()
    ):
        raise ToolInputError(f"goal must be one line of at most {MAX_GOAL} characters")
    if not isinstance(steps, list) or not MIN_STEPS <= len(steps) <= MAX_STEPS:
        raise ToolInputError(
            f"a plan has {MIN_STEPS} to {MAX_STEPS} steps. For a single change, use its tool"
        )
    planned: list[PlannedStep] = []
    created: dict[Path, int] = {}
    for number, step in enumerate(steps, 1):
        try:
            tool, arguments = _check_step(tools, step)
            result, effect = _plan_step(tool, arguments, planned)
            for first, other in enumerate(planned, 1):
                if _is_same(result, other):
                    raise ToolInputError(f"it does the same as step {first}")
            if effect.creates is not None:
                if first := created.get(effect.creates):
                    raise ToolInputError(f"step {first} already creates {effect.creates}")
                for path in (effect.creates, *effect.creates.parents):
                    created.setdefault(path, number)
            planned.append(result)
        except (ToolInputError, ToolRefused, ToolFailed) as error:
            # Later steps can depend on this one, so only the first problem is sure to be one.
            raise ToolFailed(
                "Nothing was changed, and the person was not asked. "
                f"Step {number}: {_one_line(explain(error))}\n"
                "Correct the plan and propose it again. Leave out steps that are not needed."
            ) from None
    # Many spaces could push a part of it to where Tuxly's own words are.
    return Plan(" ".join(goal.split()), tuple(planned))


# Running it


@dataclass
class _Run:
    """What happened to one step so far.

    asking: its change is being shown. running: it was approved and is being made. made: it is
    there, but not checked yet, or the check failed.
    """

    number: int
    step: PlannedStep
    state: Literal["waiting", "asking", "running", "made", "done", "failed", "declined"] = "waiting"
    # For a failed step: is it certain that it did nothing?
    did_nothing: bool = False
    problem: str = ""
    result: str = ""
    # Empty if nothing is different from before, and None if nobody has looked.
    undo: str | None = None
    # As things were right before the change.
    effect: Effect | None = None
    old_version: Callable[[], str | None] = lambda: None


def _did_something(run: _Run) -> bool:
    """Is anything different because of this step, or could it be?"""
    if run.state == "failed":
        return not run.did_nothing and run.undo != ""
    return run.state in ("running", "made", "done")


def _how_to_undo(run: _Run) -> str:
    if run.undo is None:
        # What is known beforehand, for when Tuxly could not look at what is different.
        undo = f"To undo it, if needed: {run.effect.undo if run.effect else run.step.undo}."
        if old_version := run.old_version():
            undo += f" The old version is in {old_version}."
        return undo
    if run.undo:
        return f"To undo it: {run.undo}."
    return "There is nothing to undo, because Tuxly sees no difference from before."


def _describe(run: _Run) -> str:
    """What happened to a step, in words that claim no more than what is known."""
    # The second edit of a new file doesn't create it any more.
    action = run.effect.action if run.effect else run.step.action
    undo = _how_to_undo(run)
    match run.state:
        case "done":
            unchecked = f" Not checked: {run.step.unchecked}." if run.step.unchecked else ""
            return f"Done and checked: {action}.{unchecked} {undo}"
        case "made":
            what = "Made, but the check failed" if run.problem else "Made, but not checked"
            return f"{what}: {action}. {undo}"
        case "running":
            return (
                "Stopped while it was being made, so it may be done, or only in part: "
                f"{action}. {undo}"
            )
        case "failed" if _did_something(run):
            return (
                f"Failed, but a part of it may be done: {action}. Look first whether that is "
                f"really from this step. {undo}"
            )
        case "failed":
            return f"Failed, and changed nothing that Tuxly can see: {action}."
        case "declined":
            return f"Not done, because the person said no or didn't answer in time: {action}."
    return f"Not started: {action}."


class _Record:
    """What happened to all steps, and the one note about it in the memory.

    The note is written before a change is made and again after it. So it is right even if the
    terminal is closed, or if a change is finished after the user stopped the answer.
    """

    def __init__(self, plan: Plan) -> None:
        self.runs = [_Run(number, step) for number, step in enumerate(plan.steps, 1)]
        self.task = redact(f"Plan, in the model's words: {plan.goal}")
        self.note: int | None = None
        self.problem = ""
        # Changes are made in another thread than the one that asks.
        self.lock = threading.Lock()

    def save(self) -> None:
        with self.lock:
            try:
                self._save()
                self.problem = ""
            except ToolFailed as error:
                # The changes are made, so this must not look like a failure of the plan.
                self.problem = str(error)

    def _save(self) -> None:
        runs = self.runs
        if not any(map(_did_something, runs)):
            if self.note is not None:
                memory_store.delete_note(self.note, self.task)
                self.note = None
            return
        done = sum(run.state == "done" for run in runs)
        start = (
            "All steps were done." if done == len(runs) else f"{done} of {len(runs)} steps done."
        )
        steps = " ".join(f"({run.number}) {_describe(run)}" for run in runs)
        # Not shortened, because half a command is worse than none.
        text = _one_line(redact(f"{start} {steps} Undo the last step first."), limit=None)
        old = [run.old_version() for run in runs if _did_something(run)]
        # The others are in the text.
        backup = next(filter(None, old), None)
        if self.note is None or not memory_store.update_note(self.note, self.task, text, backup):
            self.note = memory_store.save_note(self.task, text, backup)

    def summary(self) -> str:
        runs, total = self.runs, len(self.runs)
        last = next((run for run in runs if run.state != "done"), None)
        if last is None:
            lines = [f"The plan is finished. All {total} steps were done and checked."]
        else:
            lines = [f"The plan stopped at step {last.number} of {total}. No later step was done."]
        lines += [f"{run.number}. {_describe(run)}" for run in runs]
        if last is not None and last.problem:
            lines.append(f"What went wrong in step {last.number}: {last.problem}")
        if not any(map(_did_something, runs)):
            lines.append("Nothing was changed, so there is nothing to undo.")
        else:
            if any(run.undo != "" for run in runs if _did_something(run)):
                lines.append("To undo everything, start with the last step that was done.")
            lines.append(
                f"This could not be noted in Tuxly's memory: {self.problem}"
                if self.problem
                else "What was done, and how to undo it, is noted in Tuxly's memory."
            )
        if last is not None:
            lines.append(WHAT_NOW)
        results = [f"Step {run.number}: {_one_line(run.result)}" for run in runs if run.result]
        if results:
            lines += ["", "What the steps returned:", *results]
        return redact("\n".join(lines))


def _difference(step: PlannedStep, change: Change) -> str:
    """What is not as in the plan that the user said yes to."""
    if step.risk is None:
        return "The plan could not show this in full yet."
    if change.command != step.command or RISKS.index(change.risk) > RISKS.index(step.risk):
        return f"This is NOT what the plan showed, which was `{step.command}` ({step.risk} risk)."
    if change.details != step.details:
        # Also when an earlier step of the plan has changed the same file.
        return "The details are not the same as in the plan, because something has changed since."
    return ""


def _recorded(change: Change, tool: ChangeTool, run: _Run, record: _Record) -> Change:
    """The same change, which also makes the backup first and keeps track of what happens."""

    def make() -> str:
        try:
            # The user may have worked on the same thing while the question was open. That is
            # theirs, so what is there now is what counts as before.
            run.effect = _effect(tool, _arguments(run.step))
            if change.backup is not None:
                change.backup()
        except (ToolInputError, ToolRefused, ToolFailed) as error:
            run.state, run.did_nothing, run.problem = "failed", True, explain(error)
            raise
        record.save()
        try:
            result = change.make()
        except NotConfirmed as error:
            # It was made, but the tool saw already that the result is not what was planned.
            run.state, run.problem = "made", explain(error)
            record.save()
            raise
        except (ToolInputError, ToolRefused, ToolFailed) as error:
            # A refusal comes from a last look before the change.
            run.did_nothing = isinstance(error, NothingDone | ToolRefused)
            run.state, run.problem = "failed", explain(error)
            record.save()
            raise
        run.state, run.result = "made", redact(result)
        record.save()
        return result

    return replace(change, make=make)


def _look(run: _Run) -> None:
    """Check what was made, and see what is different from before."""
    if run.effect is None or run.did_nothing:
        return
    worked = False
    if run.state == "made" and not run.problem:
        checked = call(run.effect.check, run.result)
        worked = not isinstance(checked, ToolResult)
        if isinstance(checked, ToolResult):
            run.problem = checked.text
    # Also after a failure, which can leave a part of the change behind.
    undo = call(run.effect.undo_now, run.old_version())
    run.undo = None if isinstance(undo, ToolResult) else undo
    if worked:
        run.state = "done"


def _log_check(run: _Run, recorded: Recorded) -> None:
    """Add what only the plan knows. How the change itself went is already there."""
    if recorded.entry.status == "waiting" and run.state == "failed":
        recorded.end("failed", run.problem)
    undo = _how_to_undo(run) if _did_something(run) else ""
    # The log has its own heading for it.
    values: dict[str, object] = {"undo": undo.removeprefix("To undo it: ")}
    if run.state == "failed":
        values["nothing_done"] = run.did_nothing
    elif run.state == "done":
        values |= {"confirmed": True, "found": run.step.expected}
    elif run.state == "made" and run.problem:
        values |= {"confirmed": False, "found": run.problem}
    recorded.set(**values)


async def _run_step(
    plan: Plan,
    run: _Run,
    recorded: Recorded,
    tool: ChangeTool,
    record: _Record,
    approve: Approve,
    report: Report | None,
) -> None:
    # Things may have changed since the plan was shown, also through the steps before this one.
    prepared = await asyncio.to_thread(call, _prepare, tool, _arguments(run.step))
    if isinstance(prepared, ToolResult):
        run.state, run.did_nothing, run.problem = "failed", True, prepared.text
        return
    change, _ = prepared
    run.old_version = change.old_version

    async def ask(shown: Change | Plan) -> bool:
        run.state = "asking"
        approved = await approve(shown) is True
        run.state = "running" if approved else "declined"
        return approved

    change = replace(
        _recorded(change, tool, run, record),
        part_of=PlanPart(plan, run.number),
        difference=_difference(run.step, change),
    )
    result = await make_if_approved(change, recorded, ask, report)
    if result is None:
        return
    if run.state == "running":
        # It never began, because its start could not be logged.
        run.state, run.did_nothing, run.problem = "failed", True, result.text
    await asyncio.to_thread(_look, run)


async def run(
    plan: Plan, tools: Mapping[str, ChangeTool], approve: Approve, report: Report | None
) -> ToolResult:
    """Ask for the plan, then make its changes one by one, each after its own yes."""
    whole = record_plan(NAME, plan)
    log = whole.recording
    plan, approved = await ask_and_log(plan, whole, approve)
    if not approved:
        return ToolResult(SAID_NO, is_error=True)
    record = _Record(plan)
    current: _Run | None = None

    async def show(run: _Run, message: str) -> None:
        status = {"waiting": "running", "made": "unconfirmed"}.get(run.state, run.state)
        undo = _how_to_undo(run) if _did_something(run) else ""
        total = len(plan.steps)
        await tell(
            report,
            PlanStep(
                plan,
                run.number,
                total,
                run.step.action,
                status,
                _one_line(redact(message)),
                _one_line(redact(undo), limit=None),
            ),
        )

    try:
        if isinstance(refused := await asyncio.to_thread(call, begin, whole), ToolResult):
            return refused
        for current in record.runs:
            recorded = Recorded(log, current.number)
            await show(current, "")
            await _run_step(
                plan, current, recorded, tools[current.step.tool], record, approve, report
            )
            record.save()
            _log_check(current, recorded)
            await asyncio.to_thread(log.save)
            if current.state != "done":
                await show(current, current.problem)
                break
            unchecked = f". Not checked: {current.step.unchecked}" if current.step.unchecked else ""
            await show(current, f"{current.step.expected}{unchecked}")
    except BaseException:
        whole.stop()
        raise
    finally:
        # Also when the user stops the answer or something crashes: what was done stays done.
        if current is not None and log.entries[current.number].status == "stopped":
            # The yes was there, but the change was never started.
            current.state = "waiting"
        record.save()
        if current is not None:
            _log_check(current, Recorded(log, current.number))
        finished = record.runs[-1].state == "done"
        if whole.entry.status == "started":
            whole.end("done" if finished else "partial")
        save_soon(whole)
    await asyncio.to_thread(log.save)
    return with_log_problem(ToolResult(record.summary(), is_error=not finished), whole)


def tool(tools: Mapping[str, ChangeTool]) -> ChangeTool:
    """The tool that makes plans out of these tools."""
    return ChangeTool(
        name=NAME,
        description=(
            f"Carry out a plan of {MIN_STEPS} to {MAX_STEPS} changes that belong together, such as "
            "setting up a development environment. The person sees the whole plan first and "
            "approves it. Tuxly then makes the changes in this order, asks before each one, and "
            "checks each one. It stops at the first one that fails or is refused, and returns what "
            "was done and how to undo it. It also saves a note. Each step is a call of one of the "
            "tools that change something, with the arguments of that tool. For a single change, "
            "use its tool directly. Check first what is already there, and leave that out."
        ),
        progress="carrying out a plan",
        finished="carried out a plan",
        input_schema={
            "type": "object",
            "properties": {
                "goal": {
                    "type": "string",
                    "description": "What the plan is for, in a few plain words for the person.",
                    "maxLength": MAX_GOAL,
                },
                "steps": {
                    "type": "array",
                    "minItems": MIN_STEPS,
                    "maxItems": MAX_STEPS,
                    "items": {
                        "type": "object",
                        "properties": {
                            "tool": {"type": "string", "enum": list(tools)},
                            "arguments": {
                                "type": "object",
                                "description": (
                                    "The arguments of that tool, with its reason, for example "
                                    '{"path": "~/Projects/app", "reason": "A place for it."}.'
                                ),
                            },
                        },
                        "required": ["tool", "arguments"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["goal", "steps"],
            "additionalProperties": False,
        },
        plan=lambda goal, steps: make_plan(tools, goal, steps),
    )
