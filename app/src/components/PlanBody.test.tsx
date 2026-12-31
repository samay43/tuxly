import { renderToStaticMarkup } from "react-dom/server";
import { expect, test } from "vitest";
import type { ChangeRequest, PlannedStep, PlanRequest } from "../brain";
import type { Approval, ApprovalStatus } from "../chat";
import type { StepRun, StepStatus } from "../plan";
import { ApprovalCard } from "./ApprovalCard";

const STEP: PlannedStep = {
  action: "install python3-pip",
  command: "dnf -y install python3-pip",
  explanation: "Installs a package.",
  risk: "low",
  needs_root: true,
  reason: "Needed for the rest.",
  details: "python3-pip noarch",
  expected: "python3-pip is installed",
  unchecked: "whether it is the newest version",
  undo: "remove python3-pip",
  backup_first: true,
  waits_for: null,
};
const LATER: PlannedStep = {
  ...STEP,
  action: "make an environment",
  command: "",
  explanation: "Can only be worked out after step 1.",
  risk: null,
  details: "",
  waits_for: 1,
};
const PLAN: PlanRequest = { kind: "plan", goal: "Set up Python", steps: [STEP, LATER] };

function render(status: ApprovalStatus, plan: Partial<PlanRequest> = {}, steps?: StepRun[]) {
  const request = { ...PLAN, ...plan };
  const approval: Approval = { id: "p", request, timeoutS: 600, status, steps };
  return renderToStaticMarkup(<ApprovalCard approval={approval} onDecide={() => {}} />);
}

const run = (status: StepStatus, undo = "", message = ""): StepRun => ({ status, undo, message });

test("a plan shows all that is needed to decide", () => {
  const html = render("waiting");
  for (const part of [
    "Tuxly proposes a plan with 2 steps",
    "Goal from the model",
    PLAN.goal,
    "changes nothing yet",
    "asks you again before every step",
    "1. Install python3-pip",
    STEP.command,
    STEP.explanation,
    "Reason from the model",
    STEP.reason,
    "Low risk",
    "<dd>python3-pip is installed</dd>",
    STEP.unchecked,
    "Remove python3-pip",
    "Made first",
    "What changes, 1 line",
    STEP.details,
    "2. Make an environment",
    "Depends on step 1",
    "Risk not known yet",
    "Highest known risk: low",
    ">Deny</button>",
    ">Approve Plan</button>",
  ]) {
    expect(html).toContain(part);
  }
  expect(html).toMatch(/class="button-approve" disabled=""/);
});

test("the risk of the most dangerous step is on top", () => {
  const html = render("waiting", { steps: [STEP, { ...STEP, risk: "high" }] });
  expect(html).toContain("Highest risk: high");
  expect(html).toContain("hard to undo");
});

test("text in a plan is never markup, and hidden characters are shown", () => {
  const text = "<img src=x> \u202e";
  const step: PlannedStep = {
    ...STEP,
    action: text,
    command: text,
    explanation: text,
    reason: text,
    details: text,
    expected: text,
    unchecked: text,
    undo: text,
  };
  const waiting = render("waiting", { goal: text, steps: [step] });
  const partial = render("partial", { goal: text, steps: [step] }, [run("failed", text, text)]);
  for (const [html, count] of [
    [waiting, 9],
    [partial, 11],
  ] as const) {
    expect(html).not.toContain("<img");
    expect(html).not.toContain("\u202e");
    expect(html.match(/&lt;img src=x&gt; \[U\+202E\]/g)).toHaveLength(count);
  }
});

test.each<[ApprovalStatus, string]>([
  ["denied", "Denied. Nothing was changed"],
  ["expired", "Nothing was changed"],
  ["stopped", "Nothing was changed"],
])("a plan that never started says nothing about its steps: %s", (status, text) => {
  const html = render(status, {}, [run("waiting"), run("waiting")]);
  expect(html).toContain(text);
  expect(html).not.toContain("Waiting for its turn");
  expect(html).not.toContain("<button");
});

test("a running plan says how far it is", () => {
  const html = render("making", {}, [run("done", "To undo it: remove it."), run("asking")]);
  expect(html).toContain("1 of 2 steps are done and checked");
  expect(html).toContain("Waiting for your decision below");
  expect(html).not.toContain("<button");
});

test("a finished plan says how to undo it", () => {
  const html = render("done", {}, [run("done", "To undo it: a."), run("done", "To undo it: b.")]);
  expect(html).toContain("All 2 steps were done and checked");
  expect(html).toContain("To undo it: a.");
  expect(html).toContain("start with the last step");
});

test.each<[StepStatus, string]>([
  ["unconfirmed", "Done, but not confirmed"],
  ["failed", "A part of it may be done"],
  ["unknown", "It may or may not have been done"],
])("a plan that stopped claims no more than is known: %s", (status, text) => {
  const html = render("partial", {}, [run(status, "To undo it, if needed: x."), run("not_run")]);
  expect(html).toContain("stopped at step 1 of 2. No later step was done.");
  expect(html).toContain(text);
  expect(html).not.toContain("finished");
  expect(html).toContain("start with the last step");
});

test("a plan that stops at its last step has no later one", () => {
  const html = render("partial", {}, [run("done"), run("denied")]);
  expect(html).toContain("stopped at step 2 of 2.");
  expect(html).not.toContain("No later step");
});

test("nothing needs to be undone if nothing was made", () => {
  const html = render("partial", {}, [run("denied"), run("not_run")]);
  expect(html).toContain("Nothing needs to be undone");
});

const CHANGE: ChangeRequest = {
  kind: "change",
  command: "dnf -y install python3-pip",
  explanation: "Installs a package.",
  risk: "low",
  needs_root: false,
  reason: "",
  details: "",
  only_reads: false,
  step: { plan: "p", number: 2, total: 3, difference: "" },
};

function renderStep(change: Partial<ChangeRequest>) {
  const approval: Approval = {
    id: "s",
    request: { ...CHANGE, ...change },
    timeoutS: 600,
    status: "waiting",
  };
  return renderToStaticMarkup(
    <ApprovalCard approval={approval} goal="Set up <Python>" onDecide={() => {}} />,
  );
}

test("the card of a step names its plan, and what is different from it", () => {
  const same = renderStep({});
  expect(same).toContain("Step 2 of 3 of the plan");
  expect(same).toContain("Set up &lt;Python&gt;");
  expect(same).not.toContain("approval-difference");
  const step = { ...CHANGE.step!, difference: "This is NOT what the plan showed." };
  expect(renderStep({ step })).toContain("This is NOT what the plan showed.");
  expect(renderStep({ risk: "high" })).toContain("Careful: Step 2 of 3 of the plan is risky");
});
