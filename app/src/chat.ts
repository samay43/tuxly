/** The state of the chat on screen, built only from the brain's events. */

import type { ApprovalRequest, BrainEvent, ErrorKind } from "./brain";

export interface ToolRun {
  id: string;
  name: string;
  label: string;
  /** `skipped`: it would have changed something, and the user didn't approve that. */
  status: "running" | "done" | "failed" | "skipped" | "stopped";
  durationMs?: number;
}

/**
 * - `waiting`: the user has to decide
 * - `approving`, `denying`: decided here, but the brain hasn't confirmed it
 * - `denied`, `expired`, `stopped`: nothing was changed
 * - `making`: approved, and being made
 * - `done`, `failed`: how that went
 * - `unknown`: it was cut off, so it may or may not have been made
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
  | "unknown";

/** One request to the user. It stays in the chat as a record. */
export interface Approval {
  id: string;
  request: ApprovalRequest;
  timeoutS: number;
  status: ApprovalStatus;
  /** What the tool said about the finished change. */
  result?: string;
}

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
  /** What was said before the first request, which is shown above its card. */
  before: string;
  text: string;
  tools: ToolRun[];
  approvals: Approval[];
  status: "answering" | "done" | "failed" | "stopped";
  error?: { message: string; kind: ErrorKind };
}

export type ChatAction =
  | { type: "ask"; question: string }
  | { type: "retry" }
  | { type: "decide"; id: string; approved: boolean }
  | { type: "event"; event: BrainEvent }
  | { type: "clear" };

function newTurn(id: number, question: string): Turn {
  return { id, question, before: "", text: "", tools: [], approvals: [], status: "answering" };
}

/** Was a change cut off, so that nobody knows whether it was made? */
export function hasUnknownChange(turn: Turn): boolean {
  return turn.approvals.some(({ status }) => status === "unknown");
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

/** What is left of a request when the answer ends before the brain has said how it went. */
function cutOff(status: ApprovalStatus): ApprovalStatus {
  switch (status) {
    case "waiting":
      return "stopped";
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

/** Tools that never reported an end were cut off along with the answer. */
function end(turn: Turn, status: "done" | "failed" | "stopped"): Turn {
  const tools = turn.tools.map((tool) =>
    tool.status === "running" ? { ...tool, status: "stopped" as const } : tool,
  );
  const approvals = turn.approvals.map((approval) => ({
    ...approval,
    status: cutOff(approval.status),
  }));
  return { ...turn, status, tools, approvals };
}

function applyEvent(turn: Turn, event: BrainEvent): Turn {
  switch (event.type) {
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
      // The brain doesn't say which tool a request belongs to. So a tool only counts as refused
      // if nothing that was approved could have failed instead.
      const had = (...statuses: ApprovalStatus[]) =>
        turn.approvals.some(({ status }) => statuses.includes(status));
      const refused = had("denied", "expired", "stopped") && !had("failed", "unknown");
      const failure = event.makes_changes && refused ? "skipped" : "failed";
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
      return {
        ...turn,
        ...(turn.approvals.length === 0 && { before: turn.text, text: "" }),
        approvals: [...turn.approvals, { id, request: event, timeoutS, status: "waiting" }],
      };
    }
    case "approval_end":
      return updateApproval(turn, event.id, () => ({
        status: event.outcome === "approved" ? "making" : event.outcome,
      }));
    case "approval_result":
      return updateApproval(turn, event.id, () => ({ status: event.outcome, result: event.text }));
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
    case "clear":
      return [];
  }
}
