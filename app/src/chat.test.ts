import { expect, test } from "vitest";
import type { BrainEvent } from "./brain";
import {
  type ApprovalStatus,
  chatReducer,
  commandOf,
  hasUnknownChange,
  openApproval,
  type ToolRun,
  type Turn,
} from "./chat";

const START: BrainEvent = {
  type: "tool_start",
  id: "1",
  name: "a_tool",
  label: "checking",
  makes_changes: false,
};
const END: Extract<BrainEvent, { type: "tool_end" }> = {
  ...START,
  type: "tool_end",
  label: "checked",
  duration_ms: 34,
  is_error: false,
};
const OFFLINE: BrainEvent = { type: "error", message: "No internet.", kind: "offline" };

function play(...events: BrainEvent[]): Turn {
  const asked = chatReducer([], { type: "ask", question: "q" });
  const turns = events.reduce((all, event) => chatReducer(all, { type: "event", event }), asked);
  return turns[0]!;
}

test("text is joined, and a check starts a new paragraph", () => {
  const turn = play({ type: "text", text: "Let me " }, { type: "text", text: "check. " }, START, {
    type: "text",
    text: "Found it.",
  });
  expect(turn.text).toBe("Let me check.\n\nFound it.");
  expect(turn.status).toBe("answering");
});

test("a finished check has the label and duration from the brain", () => {
  expect(play(START, END).tools).toEqual([
    { id: "1", name: "a_tool", label: "checked", status: "done", durationMs: 34 },
  ]);
  expect(play(START, { ...END, is_error: true }).tools[0]?.status).toBe("failed");
});

test("the final answer replaces the streamed text", () => {
  const turn = play({ type: "text", text: "Let me check." }, { type: "done", answer: "Full." });
  expect(turn).toMatchObject({ status: "done", text: "Full." });
  expect(play({ type: "text", text: "Hi" }, { type: "done", answer: "" }).text).toBe("Hi");
});

test("stopping and failing end the checks that were still running", () => {
  const stopped = play(START, { type: "stopped" });
  expect(stopped.status).toBe("stopped");
  expect(stopped.tools[0]).toMatchObject({ status: "stopped" });
  expect(stopped.tools[0]).not.toHaveProperty("durationMs");
  const failed = play(START, OFFLINE);
  expect(failed).toMatchObject({ status: "failed", error: { message: "No internet.", kind: "offline" } });
  expect(failed.tools[0]?.status).toBe("stopped");
});

test("trying again replaces the failed turn, and a new chat clears everything", () => {
  const failed = [play(OFFLINE)];
  const retried = chatReducer(failed, { type: "retry" });
  expect(retried).toMatchObject([{ question: "q", status: "answering", tools: [] }]);
  expect(retried[0]?.id).not.toBe(failed[0]?.id);
  expect(chatReducer(retried, { type: "clear" })).toEqual([]);
});

test("only the label of a command that runs contains a command", () => {
  const run = (name: string, label: string): ToolRun => ({ id: "1", name, label, status: "done" });
  expect(commandOf(run("run_readonly", "running lspci -nnk"))).toBe("lspci -nnk");
  expect(commandOf(run("run_readonly", "ran lspci -nnk"))).toBe("lspci -nnk");
  expect(commandOf(run("run_readonly", "asking for a command that is not allowed"))).toBeNull();
  expect(commandOf(run("services", "running checks"))).toBeNull();
});

const REQUEST: BrainEvent = {
  type: "approval",
  id: "r1",
  timeout_s: 600,
  kind: "change",
  command: "dnf -y install vlc",
  explanation: "Installs vlc.",
  risk: "low",
  needs_root: true,
  reason: "You asked for it.",
  details: "",
  only_reads: false,
};
const APPROVED: Extract<BrainEvent, { type: "approval_end" }> = {
  type: "approval_end",
  id: "r1",
  outcome: "approved",
};
const MADE: Extract<BrainEvent, { type: "approval_result" }> = {
  type: "approval_result",
  id: "r1",
  outcome: "done",
  text: "Installed.",
};

const MADE_SECOND: BrainEvent = { ...MADE, id: "r2" };

const statuses = (turn: Turn): ApprovalStatus[] => turn.approvals.map(({ status }) => status);

function decide(turn: Turn, id: string, approved: boolean): Turn {
  return chatReducer([turn], { type: "decide", id, approved })[0]!;
}

function then(turn: Turn, event: BrainEvent): Turn {
  return chatReducer([turn], { type: "event", event })[0]!;
}

test("a request shows what the brain sent, and waits", () => {
  const turn = play(START, REQUEST);
  expect(openApproval(turn)).toMatchObject({
    id: "r1",
    timeoutS: 600,
    status: "waiting",
    request: { command: "dnf -y install vlc", needs_root: true },
  });
  expect(openApproval(undefined)).toBeUndefined();
});

test("an approved change is followed until it is made", () => {
  let turn = decide(play(REQUEST), "r1", true);
  expect(statuses(turn)).toEqual(["approving"]);
  expect(openApproval(turn)).toBeUndefined();
  turn = then(turn, APPROVED);
  expect(statuses(turn)).toEqual(["making"]);
  turn = then(turn, MADE);
  turn = then(turn, { type: "done", answer: "Done." });
  expect(turn.approvals[0]).toMatchObject({ status: "done", result: "Installed." });
});

test("a decision only counts for the request that is open", () => {
  const second = { ...REQUEST, id: "r2" };
  let turn = then(decide(play(REQUEST), "r1", false), {
    type: "approval_end",
    id: "r1",
    outcome: "denied",
  });
  turn = then(turn, second);
  // A late click on the old card.
  expect(decide(turn, "r1", true)).toBe(turn);
  expect(decide(turn, "unknown", true)).toBe(turn);
  expect(statuses(turn)).toEqual(["denied", "waiting"]);
  const approved = decide(turn, "r2", true);
  // The first click counts, not a second one.
  expect(decide(approved, "r2", false)).toBe(approved);
});

test("the brain has the last word on a decision that came too late", () => {
  const late = decide(play(REQUEST), "r1", true);
  expect(statuses(then(late, { type: "approval_end", id: "r1", outcome: "expired" }))).toEqual([
    "expired",
  ]);
});

test.each<[string, BrainEvent[], boolean | null, ApprovalStatus]>([
  ["no decision", [REQUEST], null, "stopped"],
  ["a no that was not confirmed", [REQUEST], false, "denied"],
  ["a yes that was not confirmed", [REQUEST], true, "unknown"],
  ["a change that was being made", [REQUEST, APPROVED], null, "unknown"],
  ["a change that was made", [REQUEST, APPROVED, MADE], null, "done"],
])("no card stays open when the answer ends: %s", (_, events, decision, expected) => {
  for (const last of [{ type: "stopped" }, OFFLINE, { type: "done", answer: "" }] as BrainEvent[]) {
    const turn = play(...events);
    const decided = decision === null ? turn : decide(turn, "r1", decision);
    expect(statuses(then(decided, last))).toEqual([expected]);
  }
});

test("only a change that the user said no to is shown as not done", () => {
  const check: BrainEvent = { ...END, is_error: true };
  const change: BrainEvent = { ...check, makes_changes: true };
  const denied: BrainEvent = { type: "approval_end", id: "r1", outcome: "denied" };
  const status = (...events: BrainEvent[]) => play(START, ...events).tools[0]?.status;
  expect(status(REQUEST, denied, change)).toBe("skipped");
  expect(status(REQUEST, denied, check)).toBe("failed");
  expect(status(change)).toBe("failed");
  // With both in one answer, it can't tell which tool is which, so it doesn't hide a failure.
  const second = { ...REQUEST, id: "r2" };
  const broken: BrainEvent = { type: "approval_result", id: "r2", outcome: "failed", text: "" };
  expect(status(REQUEST, denied, second, { ...APPROVED, id: "r2" }, broken, change)).toBe("failed");
  expect(status(REQUEST, denied, second, { ...APPROVED, id: "r2" }, MADE_SECOND, change)).toBe(
    "skipped",
  );
});

test("trying again keeps the record of what was approved", () => {
  const failed = play(REQUEST, APPROVED, MADE, OFFLINE);
  const retried = chatReducer([failed], { type: "retry" });
  expect(retried).toHaveLength(2);
  expect(retried[0]).toBe(failed);
  expect(retried[1]).toMatchObject({ question: "q", status: "answering", approvals: [] });
});

test("what was said before a request stays above it until the final answer", () => {
  const said: BrainEvent = { type: "text", text: "I can install it." };
  let turn = play(said, REQUEST, { ...REQUEST, id: "r2" }, { type: "text", text: "Next." });
  expect(turn).toMatchObject({ before: "I can install it.", text: "Next." });
  expect(then(turn, { type: "done", answer: "" })).toMatchObject({ before: "I can install it." });
  turn = then(turn, { type: "done", answer: "Installed." });
  expect(turn).toMatchObject({ before: "", text: "Installed." });
});

test("a result says if the activity log doesn’t have it", () => {
  const turn = play(REQUEST, APPROVED, { ...MADE, not_logged: "The disk is full" });
  expect(turn.approvals[0]).toMatchObject({ status: "done", notLogged: "The disk is full" });
});

const reopen = (...events: BrainEvent[]): Turn =>
  chatReducer([play()], { type: "load", turns: [{ id: 7, question: "old", events }] })[0]!;

const PLAN: BrainEvent = {
  type: "approval",
  id: "p1",
  timeout_s: 600,
  kind: "plan",
  goal: "Set it up",
  steps: ["one", "two"].map((action) => ({
    action,
    command: action,
    explanation: "",
    risk: "low",
    needs_root: false,
    reason: "",
    details: "",
    expected: "",
    unchecked: "",
    undo: `undo ${action}`,
    backup_first: false,
    waits_for: null,
  })),
};
const PLAN_APPROVED: BrainEvent = { type: "approval_end", id: "p1", outcome: "approved" };
const FIRST_RUNS: BrainEvent = {
  type: "plan_step",
  id: "p1",
  number: 1,
  status: "running",
  message: "",
  undo: "",
};

test("a reopened chat looks as it did, and replaces what was on screen", () => {
  const events: BrainEvent[] = [START, END, REQUEST, APPROVED, MADE, { type: "done", answer: "Ok." }];
  const live = play({ type: "saved" }, ...events);
  expect(reopen(...events)).toEqual({ ...live, id: 7, question: "old" });
});

test("nothing in a reopened chat can be approved, however it was cut off", () => {
  const all: BrainEvent[] = [REQUEST, APPROVED, PLAN, PLAN_APPROVED, FIRST_RUNS];
  for (let count = 1; count <= all.length; count += 1) {
    for (const end of [[], [{ type: "stopped" }]] as BrainEvent[][]) {
      const turn = reopen(...all.slice(0, count), ...end);
      expect(turn.status).not.toBe("answering");
      expect(openApproval(turn)).toBeUndefined();
      for (const status of statuses(turn)) {
        expect(["waiting", "approving", "denying", "making"]).not.toContain(status);
      }
      for (const id of ["r1", "p1"]) expect(decide(turn, id, true)).toBe(turn);
    }
  }
});

test("without a saved end, a reopened chat never says that nothing was changed", () => {
  expect(statuses(reopen(REQUEST))).toEqual(["lost"]);
  expect(statuses(reopen(REQUEST, { type: "stopped" }))).toEqual(["stopped"]);
  expect(reopen(REQUEST).error?.kind).toBe("cut_off");
  const plan = reopen(PLAN, PLAN_APPROVED, FIRST_RUNS).approvals[0]!;
  expect(plan.status).toBe("lost");
  expect(plan.steps?.map(({ status }) => status)).toEqual(["unknown", "unknown"]);
  const stopped = reopen(PLAN, PLAN_APPROVED, FIRST_RUNS, { type: "stopped" }).approvals[0]!;
  expect(stopped.steps?.map(({ status }) => status)).toEqual(["not_run", "not_run"]);
});

test("another model starts the answer again, and says why", () => {
  const note = "The offline model answers.";
  const turn = play(
    { type: "model", model: "online", text: "" },
    { type: "text", text: "Half an ans" },
    { type: "tool_start", id: "1", name: "services", label: "checking", makes_changes: false },
    { type: "model", model: "offline", text: note },
    { type: "text", text: "All " },
  );
  expect(turn).toMatchObject({ status: "answering", modelNote: note, text: "All " });
  expect(turn.tools.map(({ status }) => status)).toEqual(["stopped"]);
});

test("a problem with saving is kept apart from the answer", () => {
  const turn = play({ type: "saved" }, { type: "not_saved", message: "Disk full." }, {
    type: "done",
    answer: "Ok.",
  });
  expect(turn).toMatchObject({ status: "done", text: "Ok.", saved: true, notSaved: "Disk full." });
});

test("a reading in a reopened chat is still a reading, however it was cut off", () => {
  const reading = { ...REQUEST, only_reads: true } as BrainEvent;
  const denied: BrainEvent = { type: "approval_end", id: "r1", outcome: "denied" };
  const cases: [BrainEvent[], ApprovalStatus][] = [
    [[reading], "lost"],
    [[reading, { type: "stopped" }], "stopped"],
    [[reading, denied], "denied"],
    [[reading, APPROVED], "unknown"],
    [[reading, APPROVED, MADE], "done"],
  ];
  for (const [events, status] of cases) {
    const turn = reopen(...events);
    expect(turn.approvals[0]).toMatchObject({ status, request: { only_reads: true } });
    expect(hasUnknownChange(turn)).toBe(false);
  }
  expect(hasUnknownChange(reopen(REQUEST))).toBe(true);
  expect(hasUnknownChange(reopen(REQUEST, APPROVED))).toBe(true);
});
