import { expect, test } from "vitest";
import type { BrainEvent, PlannedStep, PlanProgress, PlanRequest } from "./brain";
import { type Approval, chatReducer, planOf, type Turn } from "./chat";
import { riskOf } from "./plan";

const STEP: PlannedStep = {
  action: "create the folder ~/dev",
  command: "mkdir -p ~/dev",
  explanation: "Creates ~/dev.",
  risk: "low",
  needs_root: false,
  reason: "",
  details: "",
  expected: "the folder ~/dev is there",
  unchecked: "",
  undo: "delete the folder ~/dev",
  backup_first: false,
  waits_for: null,
};
const PLAN: PlanRequest = { kind: "plan", goal: "Set up", steps: [STEP, STEP, STEP] };
const START: BrainEvent = {
  type: "tool_start",
  id: "t",
  name: "run_plan",
  label: "carrying out a plan",
  makes_changes: true,
};
const ASK_PLAN: BrainEvent = { type: "approval", id: "p", timeout_s: 600, ...PLAN };

function askStep(number: number, plan = "p"): BrainEvent {
  return {
    type: "approval",
    id: `s${number}`,
    timeout_s: 600,
    kind: "change",
    command: STEP.command,
    explanation: STEP.explanation,
    risk: "low",
    needs_root: false,
    reason: "",
    details: "",
    only_reads: false,
    step: { plan, number, total: 3, difference: "" },
  };
}

const ended = (id: string, outcome: "approved" | "denied" | "expired" | "stopped"): BrainEvent => ({
  type: "approval_end",
  id,
  outcome,
});
const result = (id: string, outcome: "done" | "failed" | "unknown"): BrainEvent => ({
  type: "approval_result",
  id,
  outcome,
  text: "",
});
const step = (number: number, status: PlanProgress["status"], undo = ""): BrainEvent => ({
  type: "plan_step",
  id: "p",
  number,
  status,
  message: "",
  undo,
});
const toolEnd = (isError: boolean, name = "run_plan"): BrainEvent => ({
  type: "tool_end",
  id: "t",
  name,
  label: "carried out a plan",
  duration_ms: 1,
  is_error: isError,
  makes_changes: true,
});

/** Approved, and with the first step done and checked. */
const FIRST_DONE = [
  START,
  ASK_PLAN,
  ended("p", "approved"),
  step(1, "running"),
  askStep(1),
  ended("s1", "approved"),
  result("s1", "done"),
  step(1, "done", "To undo it: delete the folder ~/dev."),
];

function play(...events: BrainEvent[]): Turn {
  const asked = chatReducer([], { type: "ask", question: "q" });
  return events.reduce((turns, event) => chatReducer(turns, { type: "event", event }), asked)[0]!;
}

const planIn = (turn: Turn): Approval => turn.approvals.find(({ id }) => id === "p")!;
const steps = (turn: Turn) => planIn(turn).steps?.map(({ status }) => status);

test("each event moves the step that it belongs to", () => {
  const expected = [
    [ASK_PLAN, "waiting"],
    [ended("p", "approved"), "waiting"],
    [step(1, "running"), "preparing"],
    [askStep(1), "asking"],
    [ended("s1", "approved"), "making"],
    // The tool is happy, but nothing was checked yet.
    [result("s1", "done"), "checking"],
    [step(1, "done"), "done"],
  ] as const;
  const events: BrainEvent[] = [];
  for (const [event, status] of expected) {
    events.push(event);
    expect(steps(play(...events))).toEqual([status, "waiting", "waiting"]);
  }
});

test("a plan is only done when every step is", () => {
  expect(planIn(play(...FIRST_DONE, step(2, "done"))).status).toBe("making");
  const all = play(...FIRST_DONE, step(2, "done"), step(3, "done"), toolEnd(false));
  expect(planIn(all).status).toBe("done");
  expect(all.tools[0]?.status).toBe("done");
});

test.each(["unconfirmed", "failed", "declined"] as const)("%s ends the plan", (status) => {
  const turn = play(...FIRST_DONE, step(2, "running"), step(2, status), toolEnd(true));
  const shown = status === "declined" ? "denied" : status;
  expect(steps(turn)).toEqual(["done", shown, "not_run"]);
  expect(planIn(turn).status).toBe("partial");
  expect(turn.tools[0]?.status).toBe("partial");
});

test("the card of the change keeps what the tool said when the check fails", () => {
  const turn = play(...FIRST_DONE.slice(0, -1), step(1, "unconfirmed"));
  expect(turn.approvals.map(({ status }) => status)).toEqual(["partial", "done"]);
});

test("a plan that was refused is not done, and a wrong one failed", () => {
  expect(play(START, ASK_PLAN, ended("p", "denied"), toolEnd(true)).tools[0]?.status).toBe("skipped");
  expect(play(START, toolEnd(true)).tools[0]?.status).toBe("failed");
});

test("the steps of a plan say nothing about another tool", () => {
  const turn = play(...FIRST_DONE, askStep(2), ended("s2", "denied"), toolEnd(true, "other"));
  expect(turn.tools[0]?.status).toBe("failed");
});

const SECOND = [...FIRST_DONE, step(2, "running")];

test.each<[string, BrainEvent[], string]>([
  ["before it asks", SECOND, "not_run"],
  ["while it asks", [...SECOND, askStep(2)], "not_run"],
  ["after its request was stopped", [...SECOND, askStep(2), ended("s2", "stopped")], "not_run"],
  ["while it is made", [...SECOND, askStep(2), ended("s2", "approved")], "unknown"],
  [
    "when the brain doesn't know",
    [...SECOND, askStep(2), ended("s2", "approved"), result("s2", "unknown")],
    "unknown",
  ],
  [
    "while it is checked",
    [...SECOND, askStep(2), ended("s2", "approved"), result("s2", "done")],
    "unconfirmed",
  ],
  [
    "after it failed",
    [...SECOND, askStep(2), ended("s2", "approved"), result("s2", "failed")],
    "failed",
  ],
])("a plan that is cut off claims only what is known: %s", (_, events, expected) => {
  for (const last of [
    { type: "stopped" },
    { type: "error", message: "Lost.", kind: "other" },
  ] as BrainEvent[]) {
    const turn = play(...events, last);
    expect(steps(turn)).toEqual(["done", expected, "not_run"]);
    expect(planIn(turn).status).toBe("partial");
    const { undo } = planIn(turn).steps![1]!;
    if (expected === "not_run") expect(undo).toBe("");
    else expect(undo).toBe("To undo it, if needed: delete the folder ~/dev.");
    expect(planIn(turn).steps![0]!.undo).toBe("To undo it: delete the folder ~/dev.");
  }
});

test("a yes to a step that was not confirmed may have been heard", () => {
  const [turn] = chatReducer([play(...SECOND, askStep(2))], {
    type: "decide",
    id: "s2",
    approved: true,
  });
  const [cut] = chatReducer([turn!], { type: "event", event: { type: "stopped" } });
  expect(steps(cut!)).toEqual(["done", "unknown", "not_run"]);
});

test("a yes to a plan that was not confirmed changed nothing", () => {
  const [turn] = chatReducer([play(ASK_PLAN)], { type: "decide", id: "p", approved: true });
  const [cut] = chatReducer([turn!], { type: "event", event: { type: "stopped" } });
  expect(planIn(cut!).status).toBe("stopped");
});

test("a step only belongs to the plan with its ID", () => {
  const turn = play(ASK_PLAN, ended("p", "approved"), askStep(1, "another"));
  expect(planOf(turn, turn.approvals[1]!)).toBeUndefined();
  expect(steps(turn)).toEqual(["waiting", "waiting", "waiting"]);
});

test("a plan has the highest risk that is known", () => {
  const risks = (...all: PlannedStep["risk"][]) =>
    riskOf({ ...PLAN, steps: all.map((risk) => ({ ...STEP, risk })) });
  expect(risks("low", "high", "medium")).toBe("high");
  expect(risks("medium", null)).toBe("medium");
  expect(risks("low", null)).toBe("low");
});
