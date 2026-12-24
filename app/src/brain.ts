/** Talks to the brain. The messages are described in docs/architecture.md. */

import { invoke } from "@tauri-apps/api/core";

export interface Connection {
  host: string;
  port: number;
  token: string;
}

export interface Filesystem {
  mount_point: string;
  device: string;
  type: string;
  total_bytes: number;
  used_bytes: number;
  available_bytes: number;
  used_percent: number;
}

export interface SystemInfo {
  distribution: { name: string | null; version: string | null };
  kernel: string | null;
  cpu: { model: string | null; threads: number | null };
  memory: { total_bytes: number | null; used_bytes: number | null };
  filesystems: Filesystem[];
}

/** Why there is no answer. */
export type ErrorKind = "offline" | "login" | "internal" | "other";

/** What the user is asked to approve. Another kind gets its own fields here, and its own card. */
export interface ChangeRequest {
  kind: "change";
  command: string;
  explanation: string;
  risk: "low" | "medium" | "high";
  needs_root: boolean;
  /** Written by the model, unlike everything else here. */
  reason: string;
  /** What exactly changes, such as the lines of a file. Can be empty. */
  details: string;
}

export type ApprovalRequest = ChangeRequest;

export type BrainEvent =
  | { type: "text"; text: string }
  | { type: "tool_start"; id: string; name: string; label: string; makes_changes: boolean }
  | {
      type: "tool_end";
      id: string;
      name: string;
      label: string;
      duration_ms: number;
      is_error: boolean;
      makes_changes: boolean;
    }
  | ({ type: "approval"; id: string; timeout_s: number } & ApprovalRequest)
  | {
      type: "approval_end";
      id: string;
      outcome: "approved" | "denied" | "expired" | "stopped";
    }
  | { type: "approval_result"; id: string; outcome: "done" | "failed" | "unknown"; text: string }
  | { type: "done"; answer: string }
  | { type: "error"; message: string; kind: ErrorKind }
  | { type: "stopped" }
  | { type: "rejected"; message: string };

/** The brain refuses longer questions. */
export const MAX_QUESTION_LENGTH = 10_000;

const LOST_CONNECTION =
  "Tuxly lost the connection to its background service before the answer was finished.";

/** Starts the brain, or returns the one that is already running unless `restart` is set. */
export function startBrain(restart: boolean): Promise<Connection> {
  return invoke<Connection>("start_brain", { restart });
}

async function get<T>(connection: Connection, path: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(`http://${connection.host}:${connection.port}${path}`, {
    headers: { Authorization: `Bearer ${connection.token}` },
    signal,
  });
  if (!response.ok) throw new Error(`${path} answered with status ${response.status}`);
  return (await response.json()) as T;
}

export async function isHealthy(connection: Connection): Promise<boolean> {
  try {
    const health = await get<{ status: string }>(connection, "/health", AbortSignal.timeout(5000));
    return health.status === "ok";
  } catch {
    return false;
  }
}

export function fetchSystem(connection: Connection): Promise<SystemInfo> {
  return get(connection, "/system", AbortSignal.timeout(20_000));
}

export interface Answer {
  /** Answer an approval request. The brain says what came of it with `approval_end`. */
  decide: (id: string, approved: boolean) => void;
  stop: () => void;
  /** Drop the connection without any more events, which also makes the brain cancel. */
  abandon: () => void;
}

/**
 * Asks one question on its own WebSocket. The brain remembers what was said before with the same
 * `chat`, which can be any ID. `onEvent` always ends with exactly one `done`, `error`
 * or `stopped`, unless the answer is abandoned.
 */
export function ask(
  connection: Connection,
  chat: string,
  question: string,
  onEvent: (event: BrainEvent) => void,
): Answer {
  const { host, port, token } = connection;
  const socket = new WebSocket(`ws://${host}:${port}/chat?token=${encodeURIComponent(token)}`);
  let accepted = false;
  let over = false;

  function finish(event: BrainEvent) {
    if (over) return;
    over = true;
    onEvent(event);
    socket.close();
  }

  socket.onopen = () => socket.send(JSON.stringify({ type: "ask", question, chat }));
  socket.onmessage = (message: MessageEvent<string>) => {
    if (over) return;
    const event = JSON.parse(message.data) as BrainEvent;
    if (event.type === "rejected") {
      // Before anything else it means that there will be no answer. Later it is only about a
      // decision that came too late, which must not end the answer, or a change that is running.
      if (!accepted) finish({ type: "error", message: event.message, kind: "other" });
      return;
    }
    accepted = true;
    switch (event.type) {
      case "done":
      case "error":
      case "stopped":
        finish(event);
        break;
      default:
        onEvent(event);
    }
  };
  socket.onclose = () => finish({ type: "error", message: LOST_CONNECTION, kind: "other" });

  return {
    decide(id, approved) {
      // Without a connection there is nobody to tell, and the brain has already taken it as a no.
      if (socket.readyState === WebSocket.OPEN) {
        socket.send(JSON.stringify({ type: "decision", id, approved }));
      }
    },
    stop() {
      if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: "stop" }));
      else finish({ type: "stopped" });
    },
    abandon() {
      over = true;
      socket.close();
    },
  };
}
