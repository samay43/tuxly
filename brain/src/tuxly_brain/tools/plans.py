"""Plans: several changes that belong together, shown as a whole and then made one by one.

A plan can do nothing that its steps can't do by themselves. Each step is a call of a tool that
changes something. It is prepared again right before it is made, so all the checks of that tool
count again, and the user approves exactly what happens. Then Tuxly looks whether it worked. The
first step that doesn't work, or that the user says no to, ends the plan.
"""

import asyncio
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

from . import memory_store
from .base import (
    Approve,
    Change,
    ChangeTool,
    Effect,
    Plan,
    PlannedStep,
    PlanStep,
    Report,
    ToolFailed,
    ToolInputError,
    ToolRefused,
    ToolResult,
)
from .calling import call, explain, make_if_approved, problem_with
from .changing import check_reason
from .redact import redact

NAME = "run_plan"
EDIT = "edit_config_file"
MIN_STEPS = 2
MAX_STEPS = 8
MAX_GOAL = 150
MAX_PROBLEM = 600
RISKS = ("low", "medium", "high")

NO_BACKUP = (
    "this could keep the computer from starting, and Tuxly can't make a backup of it first. So it "
    "can't be a step of a plan."
)
SAID_NO = (
    "Nothing was changed: the person said no to the plan. Respect that: don't make its changes one "
    "by one or propose the same plan again. Finish your answer without it."
)
WHAT_NOW = (
    "Tell the person what was done, what was not, and how to undo what was done. Say nothing more "
    "than what is written here. Don't make the remaining changes in another way. You can look into "
    "what went wrong with tools that only read, and suggest what to do next."
)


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
    if change.can_stop_startup and change.backup is None:
        raise ToolRefused(NO_BACKUP)
    effect = _effect(tool, arguments)
    if effect.problem:
        raise ToolFailed(effect.problem)
    return change, effect


def _waits_for(name: str, arguments: dict[str, Any], earlier: Sequence[PlannedStep]) -> int | None:
    """The number of an earlier step that could be what this one still needs."""
    for number, step in enumerate(earlier, 1):
        given = _arguments(step)
        installs = given["packages"] if step.tool == "system_packages" else []
        if step.tool == "system_packages" and given["operation"] != "install":
            continue
        match name:
            case "system_packages":
                # The vendor's packages are unknown until its repository is there.
                helps = step.tool == "add_vendor_repository"
            case "flatpak_app":
                helps = "flatpak" in installs
            case "clone_repository":
                helps = "git" in installs
            case "developer_packages":
                # Without an environment, pip is blocked whatever is installed.
                helps = bool(installs) and (
                    arguments["manager"] != "pip" or bool(arguments.get("environment"))
                )
            case "change_service":
                helps = bool(installs)
            case _:
                helps = False
        if helps:
            return number
    return None


def _one_line(text: str, limit: int = MAX_PROBLEM) -> str:
    """Output of commands can have line breaks and characters that move the cursor."""
    line = " ".join("".join(char if char.isprintable() else " " for char in text).split())
    return line if len(line) <= limit else f"{line[:limit]}..."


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
            explanation=f"Can only be worked out after step {number}. "
            f"For now: {_one_line(redact(str(error)), 200)}",
            risk=None,
            needs_root=tool.name in ("system_packages", "change_service"),
            expected=effect.expected,
            undo=effect.undo,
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
    return Plan(goal.strip(), tuple(planned))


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
    # Did the change start? A step can also fail before that.
    tried: bool = False
    problem: str = ""
    result: str = ""
    # Empty if nothing is different from before, and None if nobody has looked.
    undo: str | None = None
    # How to undo the step in general, as known just before it.
    usual_undo: str = ""
    backup: str | None = None


def _compared(step: PlannedStep, change: Change) -> Change:
    """Point out what is different from the plan that the user said yes to."""
    if step.risk is None:
        note = "The plan could not show this in full yet."
    elif change.command != step.command or RISKS.index(change.risk) > RISKS.index(step.risk):
        note = f"This is NOT what the plan showed, which was `{step.command}` ({step.risk} risk)."
    else:
        return change
    return replace(change, explanation=f"{change.explanation} {note}")


def _with_backup(change: Change, run: _Run) -> Change:
    """Make the backup first. If that fails, the change is not made."""
    if change.backup is None:
        return change
    back_up = change.backup

    def make() -> str:
        run.backup = back_up()
        return change.make()

    return replace(change, make=make)


def _look_for_undo(effect: Effect, backup: str | None) -> str | None:
    result = call(effect.undo_now, backup)
    return None if isinstance(result, ToolResult) else result


async def _run_step(run: _Run, tool: ChangeTool, approve: Approve) -> None:
    # Things may have changed since the plan was shown, also through the steps before this one.
    prepared = await asyncio.to_thread(call, _prepare, tool, _arguments(run.step))
    if isinstance(prepared, ToolResult):
        run.state, run.problem = "failed", prepared.text
        return
    change, effect = prepared
    run.usual_undo = effect.undo

    async def ask(shown: Change | Plan) -> bool:
        run.state = "asking"
        approved = await approve(shown) is True
        run.state, run.tried = ("running", True) if approved else ("declined", False)
        return approved

    result = await make_if_approved(_with_backup(_compared(run.step, change), run), ask)
    if result is None:
        return
    if result.is_error:
        run.state, run.problem = "failed", result.text
    else:
        run.state, run.result = "made", result.text
        checked = await asyncio.to_thread(call, effect.check, result.text)
        if isinstance(checked, ToolResult):
            run.problem = checked.text
    # Also after a failure, which can leave a part of the change behind.
    run.undo = await asyncio.to_thread(_look_for_undo, effect, run.backup)
    if run.state == "made" and not run.problem:
        run.state = "done"


def _changed_something(run: _Run) -> bool:
    """Is there anything to undo, or could there be?"""
    if run.state == "failed":
        return run.tried and run.undo != ""
    return run.state in ("running", "made", "done")


def _describe(run: _Run) -> str:
    """What happened to a step, in words that claim no more than what is known."""
    action = run.step.action
    if run.undo is None:
        # What was shown in the plan, for when Tuxly could not look at what is different.
        undo = f"{run.usual_undo}, if needed"
        if run.backup:
            undo += f". The old version is in {run.backup}"
    else:
        undo = run.undo or "nothing, because Tuxly sees no difference from before"
    match run.state:
        case "done":
            return f"Done and checked: {action}. To undo it: {undo}."
        case "made":
            what = "Made, but the check failed" if run.problem else "Made, but not checked"
            return f"{what}: {action}. To undo it: {undo}."
        case "running":
            return (
                f"Stopped while it was being made, so it may be done, or only in part: {action}. "
                f"To undo it: {undo}."
            )
        case "failed" if _changed_something(run):
            return f"Failed, but a part of it may be done: {action}. To undo that: {undo}."
        case "failed":
            return f"Failed: {action}. Tuxly found nothing that it left behind."
        case "declined":
            return f"Not done, because the person said no: {action}."
    return f"Not started: {action}."


def _save_note(goal: str, runs: list[_Run]) -> str:
    """One note for the whole plan, about what was really done."""
    if not any(map(_changed_something, runs)):
        return ""
    done = sum(run.state == "done" for run in runs)
    start = "All steps were done." if done == len(runs) else f"{done} of {len(runs)} steps done."
    steps = " ".join(f"({run.number}) {_describe(run)}" for run in runs)
    backups = [run.backup for run in runs if run.backup and _changed_something(run)]
    try:
        memory_store.save_note(
            redact(f"Plan: {goal}"),
            _one_line(redact(f"{start} {steps} Undo the last step first."), 10_000),
            # The others are in the text.
            backups[0] if backups else None,
        )
    except ToolFailed as error:
        # The changes are made, so this must not look like a failure of the plan.
        return f"This could not be noted in Tuxly's memory: {error}"
    return "What was done, and how to undo it, is noted in Tuxly's memory."


def _summary(runs: list[_Run], note: str) -> str:
    total = len(runs)
    last = next((run for run in runs if run.state != "done"), None)
    if last is None:
        lines = [f"The plan is finished. All {total} steps were done and checked."]
    else:
        lines = [f"The plan stopped at step {last.number} of {total}. Nothing after it was done."]
    lines += [f"{run.number}. {_describe(run)}" for run in runs]
    if last is not None and last.problem:
        lines.append(f"What went wrong in step {last.number}: {last.problem}")
    lines.append("To undo everything, start with the last step that was done.")
    lines += [note] if note else []
    if last is not None:
        lines.append(WHAT_NOW)
    results = [f"Step {run.number}: {_one_line(run.result)}" for run in runs if run.result]
    if results:
        lines += ["", "What the steps returned:", *results]
    return redact("\n".join(lines))


async def run(
    plan: Plan, tools: Mapping[str, ChangeTool], approve: Approve, report: Report | None
) -> ToolResult:
    """Ask for the plan, then make its changes one by one, each after its own yes."""
    if await approve(plan) is not True:
        return ToolResult(SAID_NO, is_error=True)

    async def tell(status: Any, run: _Run, message: str = "") -> None:
        if report is not None:
            await report(
                PlanStep(run.number, len(runs), run.step.action, status, _one_line(redact(message)))
            )

    runs = [_Run(number, step) for number, step in enumerate(plan.steps, 1)]
    note = ""
    try:
        for current in runs:
            await tell("running", current)
            await _run_step(current, tools[current.step.tool], approve)
            if current.state == "done":
                await tell("done", current, current.step.expected)
                continue
            status = "declined" if current.state == "declined" else "failed"
            await tell(status, current, current.problem)
            break
    finally:
        # Also when the user stops the answer or something crashes: what was done stays done.
        note = _save_note(plan.goal, runs)
    return ToolResult(_summary(runs, note), is_error=runs[-1].state != "done")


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
        progress="preparing a plan",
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
