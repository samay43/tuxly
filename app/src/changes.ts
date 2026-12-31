/** What the activity log says about a change, in few words. */

import type { LoggedAction } from "./brain";
import type { Turn } from "./chat";

export interface Mark {
  icon: "check" | "cross" | "dash" | "warning" | "spinner";
  text: string;
  tone: "ok" | "bad" | "warn" | "idle";
}

/** Never says "done" for something that the log is not sure of. */
export function markOf(action: LoggedAction): Mark {
  switch (action.state) {
    case "done":
      return action.confirmed === false
        ? { icon: "warning", text: "Not confirmed", tone: "warn" }
        : { icon: "check", text: action.kind === "reading" ? "Read" : "Done", tone: "ok" };
    case "failed":
      return { icon: "cross", text: "Failed", tone: "bad" };
    case "partial":
      return { icon: "warning", text: "Ended early", tone: "warn" };
    case "declined":
      return { icon: "dash", text: "Not approved", tone: "idle" };
    case "stopped":
      return { icon: "dash", text: "Not started", tone: "idle" };
    case "not_run":
      return { icon: "dash", text: "Not done", tone: "idle" };
    case "asking":
    case "waiting":
      return { icon: "dash", text: "Waiting", tone: "idle" };
    case "running":
      return { icon: "spinner", text: "Started", tone: "idle" };
    default:
      return { icon: "warning", text: "End not known", tone: "warn" };
  }
}

export function titleOf(action: LoggedAction): string {
  // In quotes, because the goal is in the model's words.
  if (action.kind === "plan") return `Plan “${action.goal}”`;
  // The steps of a plan have a description. A single change only has its command.
  const text = action.action || action.command;
  return action.step === null ? text : `${action.step}. ${text}`;
}

/** Can this still get another end without anything happening in this chat? */
export function isOpen(action: LoggedAction): boolean {
  return ["asking", "running"].includes(action.state) || action.steps.some(isOpen);
}

/** Changes whenever something in the chat may have added to the log. */
export function revisionOf(turns: Turn[]): string {
  return turns
    .map(({ id, status, approvals }) =>
      [id, status, ...approvals.map((approval) => approval.status)].join(" "),
    )
    .join(";");
}
