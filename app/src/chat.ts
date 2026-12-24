/** The state of the chat on screen, built only from the brain's events. */

import type { BrainEvent, ErrorKind } from "./brain";

export interface ToolRun {
  id: string;
  name: string;
  label: string;
  status: "running" | "done" | "failed" | "stopped";
  durationMs?: number;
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
  text: string;
  tools: ToolRun[];
  status: "answering" | "done" | "failed" | "stopped";
  error?: { message: string; kind: ErrorKind };
}

export type ChatAction =
  | { type: "ask"; question: string }
  | { type: "retry" }
  | { type: "event"; event: BrainEvent }
  | { type: "clear" };

function newTurn(id: number, question: string): Turn {
  return { id, question, text: "", tools: [], status: "answering" };
}

/** Tools that never reported an end were cut off along with the answer. */
function end(turn: Turn, status: "done" | "failed" | "stopped"): Turn {
  const tools = turn.tools.map((tool) =>
    tool.status === "running" ? { ...tool, status: "stopped" as const } : tool,
  );
  return { ...turn, status, tools };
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
    case "tool_end":
      return {
        ...turn,
        tools: turn.tools.map((tool) =>
          tool.id === event.id
            ? {
                ...tool,
                label: event.label,
                status: event.is_error ? "failed" : "done",
                durationMs: event.duration_ms,
              }
            : tool,
        ),
      };
    case "done":
      // The final answer leaves out remarks made between checks.
      return { ...end(turn, "done"), text: event.answer || turn.text };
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
      return last ? [...turns.slice(0, -1), newTurn(last.id + 1, last.question)] : turns;
    case "event":
      return last ? [...turns.slice(0, -1), applyEvent(last, action.event)] : turns;
    case "clear":
      return [];
  }
}
