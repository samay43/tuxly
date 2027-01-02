/** The state of the chat on screen, built only from the brain's events. */

import type { ApprovalRequest, BrainEvent, ErrorKind, PlanRequest, SavedTurn } from "./brain";
import {
  allDone,
  applyProgress,
  cutOffSteps,
  newSteps,
  setStep,
  type StepRun,
  stoppedAt,
} from "./plan";

export interface ToolRun {
  id: string;
  name: string;
  label: string;
  /**
   * `skipped`: it would have changed something, and the user didn't approve that.
   * `partial`: a plan that was started, but stopped before its end.
   */
  status: "running" | "done" | "failed" | "skipped" | "partial" | "stopped";
  durationMs?: number;
}

/**
 * - `waiting`: the user has to decide
 * - `approving`, `denying`: decided here, but the brain hasn't confirmed it
 * - `denied`, `expired`, `stopped`: nothing was changed
 * - `making`: approved, and being made. For a plan: its steps are asked about and made
 * - `done`, `failed`: how that went, as the tool reported it. For a plan: every step was checked
 * - `partial`: a plan that stopped before its end
 * - `unknown`: it was cut off, so it may or may not have been made
 * - `lost`: only in a reopened chat. What came of it wasn't saved, not even the decision
 */
export type ApprovalStatus =
  | "waiting"
  | "approving"
  | "denying"
  | "denied"
  | "expired"
  | "stopped"
  | "making"
  | "done"
  | "failed"
  | "partial"
  | "unknown"
  | "lost";

/** One request to the user. It stays in the chat as a record. */
export interface Approval {
  id: string;
  request: ApprovalRequest;
  timeoutS: number;
  status: ApprovalStatus;
  /** What the tool said about the finished change. */
  result?: string;
  /** Why the activity log doesn't have the end of it, if that is so. */
  notLogged?: string;
  /** How far a plan is. */
  steps?: StepRun[];
}

/** The tool that carries out plans. All other tools that change something make one change. */
const PLAN_TOOL = "run_plan";

/**
 * The command in a label such as "running lspci -nnk" or, once it has finished, "ran lspci -nnk".
 * Null if the check isn't one command.
 * `run_readonly` uses another label when it refuses a command.
 */
export function commandOf(tool: ToolRun): string | null {
  if (tool.name !== "run_readonly") return null;
  return /^(?:running|ran) (.+)$/.exec(tool.label)?.[1] ?? null;
}

export interface Turn {
  id: number;
  question: string;
  /** Why another model answers than before, if that is so. */
  modelNote?: string;
  /** What was said before the first request, which is shown above its card. */
  before: string;
  text: string;
  tools: ToolRun[];
  approvals: Approval[];
  status: "answering" | "done" | "failed" | "stopped";
  /** `cut_off`: only in a reopened chat, when there is no end. */
  error?: { message: string; kind: ErrorKind | "cut_off" };
  /** Whether the question is in the saved chats. */
  saved: boolean;
  /** Why something of this turn is not saved. */
  notSaved?: string;
}

export type ChatAction =
  | { type: "ask"; question: string }
  | { type: "retry" }
  | { type: "decide"; id: string; approved: boolean }
  | { type: "event"; event: BrainEvent }
  | { type: "load"; turns: SavedTurn[] }
  | { type: "clear" };

const CUT_OFF =
  "The rest of this answer wasn’t saved. Tuxly was closed too early, couldn’t save it, or is still answering in another window.";

function newTurn(id: number, question: string): Turn {
  return {
    id,
    question,
    before: "",
    text: "",
    tools: [],
    approvals: [],
    status: "answering",
    saved: false,
  };
}

/** Was a change cut off, so that nobody knows whether it was made? Reading can simply be repeated. */
export function hasUnknownChange(turn: Turn): boolean {
  return turn.approvals.some(
    ({ status, request }) =>
      (status === "unknown" || status === "lost") &&
      !(request.kind === "change" && request.only_reads),
  );
}

/** The request that the user has to decide about now, if there is one. */
export function openApproval(turn: Turn | undefined): Approval | undefined {
  return turn?.approvals.find((approval) => approval.status === "waiting");
}

function updateApproval(
  turn: Turn,
  id: string,
  update: (approval: Approval) => Partial<Approval>,
): Turn {
  return {
    ...turn,
    approvals: turn.approvals.map((approval) =>
      approval.id === id ? { ...approval, ...update(approval) } : approval,
    ),
  };
}

/** The request for the plan that this one is a step of. */
export function planOf(turn: Turn, { request }: Approval): Approval | undefined {
  if (request.kind !== "change" || !request.step) return undefined;
  const { plan } = request.step;
  return turn.approvals.find(({ id }) => id === plan);
}

/** Note on the plan's card what the card of a step has just heard. */
function updateStep(turn: Turn, approvalId: string, status: StepRun["status"]): Turn {
  const approval = turn.approvals.find(({ id }) => id === approvalId);
  const plan = approval && planOf(turn, approval);
  if (approval?.request.kind !== "change" || !approval.request.step || !plan) return turn;
  const { number } = approval.request.step;
  return updateApproval(turn, plan.id, ({ steps }) => ({
    steps: steps && setStep(steps, number, { status }),
  }));
}

/**
 * What is left of a request when the answer ends before the brain has said how it went. `lost`
 * means that there is no end either, so nothing can be said about what happened after it.
 */
function cutOff(status: ApprovalStatus, lost: boolean): ApprovalStatus {
  switch (status) {
    case "waiting":
      return lost ? "lost" : "stopped";
    case "denying":
      return "denied";
    // The brain may have received the yes just before the connection was lost.
    case "approving":
    case "making":
      return "unknown";
    default:
      return status;
  }
}

/** A plan makes nothing itself, so what is left of it depends on the cards of its steps. */
function cutOffPlan(
  plan: Approval,
  request: PlanRequest,
  approvals: Approval[],
  lost: boolean,
): Approval {
  if (plan.status === "approving") return { ...plan, status: "stopped" };
  if (plan.status !== "making" || !plan.steps) {
    return { ...plan, status: cutOff(plan.status, lost) };
  }
  const steps = cutOffSteps(request, plan.steps, (number) => {
    const step = approvals.find(
      ({ request }) =>
        request.kind === "change" &&
        request.step?.plan === plan.id &&
        request.step.number === number,
    );
    switch (step?.status) {
      case "done":
        return "yes";
      case "failed":
      case "unknown":
        return step.status;
      default:
        return lost ? "unknown" : "no";
    }
  });
  return { ...plan, steps, status: lost ? "lost" : "partial" };
}

/** Tools that never reported an end were cut off along with the answer. */
function stopRunning(tools: ToolRun[]): ToolRun[] {
  return tools.map((tool) => (tool.status === "running" ? { ...tool, status: "stopped" } : tool));
}

function end(turn: Turn, status: "done" | "failed" | "stopped", lost = false): Turn {
  const tools = stopRunning(turn.tools);
  const changes = turn.approvals.map((approval) =>
    approval.request.kind === "plan"
      ? approval
      : { ...approval, status: cutOff(approval.status, lost) },
  );
  const approvals = changes.map((approval) =>
    approval.request.kind === "plan"
      ? cutOffPlan(approval, approval.request, changes, lost)
      : approval,
  );
  return { ...turn, status, tools, approvals };
}

/** How a tool ended that would have changed something, but reported a problem. */
function failedChange(turn: Turn, name: string): "failed" | "skipped" | "partial" {
  if (name === PLAN_TOOL) {
    const plan = turn.approvals.findLast(({ request }) => request.kind === "plan");
    // Without a request, the plan itself was wrong, and nobody was asked.
    if (!plan) return "failed";
    return plan.steps?.some(({ status }) => status !== "waiting") ? "partial" : "skipped";
  }
  // The brain doesn't say which tool a request belongs to. So a tool only counts as refused if
  // nothing that was approved could have failed instead.
  const had = (...statuses: ApprovalStatus[]) =>
    turn.approvals.some(
      ({ request, status }) =>
        request.kind === "change" && !request.step && statuses.includes(status),
    );
  const refused = had("denied", "expired", "stopped") && !had("failed", "unknown");
  return refused ? "skipped" : "failed";
}

function applyEvent(turn: Turn, event: BrainEvent): Turn {
  switch (event.type) {
    case "saved":
      return { ...turn, saved: true };
    case "not_saved":
      return { ...turn, notSaved: event.message };
    case "model":
      // If the connection was lost, the offline model starts from the beginning.
      return { ...turn, modelNote: event.text, text: "", tools: stopRunning(turn.tools) };
    case "text":
      return { ...turn, text: turn.text + event.text };
    case "tool_start": {
      const { id, name, label } = event;
      return {
        ...turn,
        // Text after a check is a new paragraph, not the rest of "Let me check".
        text: turn.text && `${turn.text.trimEnd()}\n\n`,
        tools: [...turn.tools, { id, name, label, status: "running" }],
      };
    }
    case "tool_end": {
      const failure = event.makes_changes ? failedChange(turn, event.name) : "failed";
      return {
        ...turn,
        tools: turn.tools.map((tool) =>
          tool.id === event.id
            ? {
                ...tool,
                label: event.label,
                status: event.is_error ? failure : "done",
                durationMs: event.duration_ms,
              }
            : tool,
        ),
      };
    }
    case "approval": {
      const { id, timeout_s: timeoutS } = event;
      const approval: Approval = { id, request: event, timeoutS, status: "waiting" };
      if (event.kind === "plan") approval.steps = newSteps(event);
      const asked = {
        ...turn,
        ...(turn.approvals.length === 0 && { before: turn.text, text: "" }),
        approvals: [...turn.approvals, approval],
      };
      return updateStep(asked, id, "asking");
    }
    case "approval_end": {
      const { outcome } = event;
      const ended = updateApproval(turn, event.id, () => ({
        status: outcome === "approved" ? "making" : outcome,
      }));
      if (outcome === "stopped") return ended;
      return updateStep(ended, event.id, outcome === "approved" ? "making" : "denied");
    }
    case "approval_result": {
      const { outcome, text: result, not_logged: notLogged } = event;
      const ended = updateApproval(turn, event.id, () => ({ status: outcome, result, notLogged }));
      return updateStep(ended, event.id, outcome === "unknown" ? "unknown" : "checking");
    }
    case "plan_step":
      return updateApproval(turn, event.id, (plan) => {
        const steps = applyProgress(plan.steps ?? [], event);
        if (allDone(steps)) return { steps, status: "done" };
        return stoppedAt(steps) === null ? { steps } : { steps, status: "partial" };
      });
    case "done":
      // The final answer leaves out remarks made between checks.
      return {
        ...end(turn, "done"),
        ...(event.answer && { before: "", text: event.answer }),
      };
    case "stopped":
      return end(turn, "stopped");
    case "error":
      return { ...end(turn, "failed"), error: { message: event.message, kind: event.kind } };
    case "rejected":
      return { ...end(turn, "failed"), error: { message: event.message, kind: "other" } };
  }
}

/** A turn of a reopened chat. It is only a record: nothing in it waits for a decision. */
function reopen({ id, question, events }: SavedTurn): Turn {
  const turn = events.reduce(applyEvent, { ...newTurn(id, question), saved: true });
  if (turn.status !== "answering") return turn;
  return { ...end(turn, "failed", true), error: { message: CUT_OFF, kind: "cut_off" } };
}

export function chatReducer(turns: Turn[], action: ChatAction): Turn[] {
  const last = turns.at(-1);
  switch (action.type) {
    case "ask":
      return [...turns, newTurn((last?.id ?? 0) + 1, action.question)];
    case "retry":
      if (!last) return turns;
      // What was approved or refused stays on record.
      return [
        ...(last.approvals.length > 0 ? turns : turns.slice(0, -1)),
        newTurn(last.id + 1, last.question),
      ];
    case "decide": {
      const open = openApproval(last);
      if (!last || open?.id !== action.id) return turns;
      const status = action.approved ? "approving" : "denying";
      return [...turns.slice(0, -1), updateApproval(last, action.id, () => ({ status }))];
    }
    case "event":
      return last ? [...turns.slice(0, -1), applyEvent(last, action.event)] : turns;
    case "load":
      return action.turns.map(reopen);
    case "clear":
      return [];
  }
}
