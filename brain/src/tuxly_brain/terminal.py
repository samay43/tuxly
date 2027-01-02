"""Asks for approval in the terminal, and shows how far a plan is."""

import asyncio
import shutil
import sys
import textwrap

from .tools import Approve, Change, ChangeEnded, Plan, PlannedStep, PlanStep

YES = ("y", "yes")
ASKED_BY_SYSTEM = "the system may ask for it. Tuxly never sees it."
# Longer ones, such as lists of packages, are shown in full when the step is about to be made.
MAX_PLAN_DETAILS = 12


def _model_says(label: str, text: str, indent: int) -> list[str]:
    """Text from the model. Every line is marked, so that none can pass for Tuxly's own words."""
    mark = f"{' ' * (indent + 4)}> "
    # Wrapped here, because the terminal would continue a long line at its left edge.
    width = max(30, min(100, shutil.get_terminal_size().columns - 1))
    lines = textwrap.wrap(text, width, initial_indent=mark, subsequent_indent=mark)
    return [f"{' ' * indent}{label}, in the model's words:", *lines]


def _not_logged(problem: str) -> list[str]:
    return [f"  This can't be noted in the activity log. {problem}.", ""] if problem else []


def describe(change: Change) -> str:
    title = "Tuxly wants to make a change:"
    if change.only_reads:
        title = "Tuxly wants to read something that needs your password:"
    if part := change.part_of:
        title = f"Step {part.number} of {len(part.plan.steps)} of the plan is this change:"
    lines = ["", title, "", f"    {change.command}", ""]
    lines += _not_logged(change.not_logged)
    if change.difference:
        lines += [f"  {change.difference}", ""]
    # Before the rest, so that a long list doesn't push the explanation off the screen.
    if change.details:
        lines += [*(f"    {line}" for line in change.details.splitlines()), ""]
    lines.append(f"  What it does: {change.explanation}")
    if change.reason:
        lines += _model_says("Why", change.reason, 2)
    lines.append(f"  Risk:         {change.risk}")
    if change.undo:
        lines.append(f"  To undo:      {change.undo}")
    if change.needs_root:
        lines.append(f"  Password:     {ASKED_BY_SYSTEM}")
    return "\n".join(lines)


def _describe_step(number: int, step: PlannedStep) -> list[str]:
    lines = ["", f"  {number}. {step.action[:1].upper()}{step.action[1:]}", ""]
    if step.command:
        lines += [f"         {step.command}", ""]
    details = step.details.splitlines()
    if len(details) > MAX_PLAN_DETAILS:
        details = [f"({len(details)} lines of details are shown before this step is made)"]
    if details:
        lines += [*(f"         {line}" for line in details), ""]
    lines.append(f"     What it does: {step.explanation}")
    if step.reason:
        lines += _model_says("Why", step.reason, 5)
    lines.append(f"     Risk:         {step.risk or 'not known yet, shown before this step'}")
    if step.needs_root:
        lines.append(f"     Password:     {ASKED_BY_SYSTEM}")
    if step.backup_first:
        lines.append("     Backup:       made first. Without it, this step is not made.")
    lines.append(f"     Check after:  {step.expected}")
    if step.unchecked:
        lines.append(f"     Not checked:  {step.unchecked}")
    lines.append(f"     To undo:      {step.undo}")
    return lines


def describe_plan(plan: Plan) -> str:
    lines = ["", f"Tuxly proposes a plan with {len(plan.steps)} steps.", ""]
    lines += _model_says("Goal", plan.goal, 2)
    for number, step in enumerate(plan.steps, 1):
        lines += _describe_step(number, step)
    return "\n".join(
        [
            *lines,
            "",
            *_not_logged(plan.not_logged),
            "A yes changes nothing yet: Tuxly shows each change again and asks before making it.",
            "It checks every step, and stops at the first one that fails or that you say no to.",
        ]
    )


async def show_progress(step: ChangeEnded | PlanStep) -> None:
    if not isinstance(step, PlanStep):
        # How a change ended is in the answer, and in the next line about the plan.
        if step.not_logged:
            problem = f"How this ended is missing in the activity log. {step.not_logged}."
            print(f"! {problem}", file=sys.stderr, flush=True)
        return
    start = f"Step {step.number} of {step.total}"
    match step.status:
        case "running":
            text = f"\n→ {start}: {step.action}"
        case "done":
            text = f"✓ {start} is done and checked: {step.message}"
        case "unconfirmed":
            text = f"✗ {start} was made, but not confirmed. The plan stops here: {step.message}"
        case "declined":
            text = f"✗ {start} was not made. The plan stops here."
        case _:
            text = f"✗ {start} failed, so the plan stops here: {step.message}"
    print(text, file=sys.stderr, flush=True)


async def _read_line() -> str:
    """Wait for a line without blocking, so that Ctrl+C works and the model stays connected."""
    loop = asyncio.get_running_loop()
    ready = asyncio.Event()
    loop.add_reader(sys.stdin.fileno(), ready.set)
    try:
        await ready.wait()
    finally:
        loop.remove_reader(sys.stdin.fileno())
    return sys.stdin.readline()


def _forget_typed_keys() -> None:
    """A "y" typed before the question appeared must not answer it."""
    import termios

    termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)


def terminal_approval() -> Approve | None:
    """Return None if there is no one to ask, for example in a script or a pipe."""
    if not (sys.stdin.isatty() and sys.stderr.isatty()):
        return None
    # The model can ask for several changes at once. They are shown one by one.
    lock = asyncio.Lock()

    async def approve(change: Change | Plan) -> bool:
        if isinstance(change, Plan):
            shown, question = describe_plan(change), "Start this plan?"
            refused = "Not changed."
        elif isinstance(change, Change):
            shown = describe(change)
            question = "Read it?" if change.only_reads else "Make this change?"
            refused = "Not read." if change.only_reads else "Not changed."
        else:
            # What can't be shown can't be approved.
            return False
        async with lock:
            print(shown, file=sys.stderr)
            _forget_typed_keys()
            print(f"\n{question} [y/N] ", end="", file=sys.stderr, flush=True)
            approved = (await _read_line()).strip().lower() in YES
            print("Working on it..." if approved else refused, file=sys.stderr)
            return approved

    return approve
