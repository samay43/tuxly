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

export interface NetworkConnection {
  /** As NetworkManager calls it, such as `wifi` or `ethernet`. */
  type: string;
  state: "connected" | "connecting";
  /** Only for Wi-Fi. */
  name: string | null;
}

export interface SystemInfo {
  distribution: { name: string | null; version: string | null };
  kernel: string | null;
  cpu: { model: string | null; threads: number | null };
  memory: { total_bytes: number | null; used_bytes: number | null };
  filesystems: Filesystem[];
  /** Empty without a connection, and null if that isn't known. */
  network: NetworkConnection[] | null;
}

/** Why there is no answer. */
export type ErrorKind = "offline" | "login" | "key" | "internal" | "other";

/** Who the answers are written for. The tools and the safety rules are the same. */
export type Mode = "beginner" | "expert";

/** `automatic`: the online model, and the offline one while there is no connection. */
export type ModelChoice = "automatic" | "offline_only";

/** Which model answers: `offline` is for now, because the online one can't be reached. */
export type Model = "online" | "offline" | "offline_only";

export interface SavedSettings {
  mode: Mode;
  connection: ModelChoice;
  /** Set if the saved ones can't be read, so that these are only the defaults. */
  problem: string | null;
}

export type Risk = "low" | "medium" | "high";

/** What the user is asked to approve. Another kind gets its own fields here, and its own card. */
export interface ChangeRequest {
  kind: "change";
  command: string;
  explanation: string;
  risk: Risk;
  needs_root: boolean;
  /** Written by the model, unlike everything else here. */
  reason: string;
  /** What exactly changes, such as the lines of a file. Can be empty. */
  details: string;
  /** Why the activity log can't note this. Missing if it can. */
  not_logged?: string;
  /** Changes nothing. It is only asked because the system then wants the password. */
  only_reads: boolean;
  /** Only for a step of a plan. */
  step?: {
    /** The `id` of the request for the plan. */
    plan: string;
    number: number;
    total: number;
    /** What is not as the plan showed it. Empty if nothing is. */
    difference: string;
  };
}

/** Every text is written by Tuxly, except `reason`. */
export interface PlannedStep {
  action: string;
  /** Empty, with `risk` null, if this can't be known before the step in `waits_for` is done. */
  command: string;
  explanation: string;
  risk: Risk | null;
  needs_root: boolean;
  reason: string;
  details: string;
  /** What Tuxly checks afterwards, and what it can't check. */
  expected: string;
  unchecked: string;
  undo: string;
  backup_first: boolean;
  waits_for: number | null;
}

/** A yes changes nothing yet, because every step is asked about again. */
export interface PlanRequest {
  kind: "plan";
  /** Written by the model. */
  goal: string;
  steps: PlannedStep[];
  not_logged?: string;
}

export type ApprovalRequest = ChangeRequest | PlanRequest;

/** How far a plan is. `id` belongs to the request for the plan. */
export interface PlanProgress {
  type: "plan_step";
  id: string;
  number: number;
  /** `unconfirmed`: the change was made, but the check didn't find what it should have led to. */
  status: "running" | "done" | "unconfirmed" | "failed" | "declined";
  message: string;
  undo: string;
}

/** A change, a reading, a plan or a step of one in the activity log. */
export interface LoggedAction {
  id: string;
  /** A `reading` changes nothing. It was asked about because the system wants the password. */
  kind: "change" | "plan" | "reading";
  /** `running`: started, with no end so far. `unknown`: nobody saw how it ended. */
  state:
    | "waiting"
    | "asking"
    | "declined"
    | "stopped"
    | "not_run"
    | "running"
    | "done"
    | "failed"
    | "partial"
    | "unknown";
  /** The state in a sentence, without a full stop. */
  summary: string;
  /** The number of the step, or null if this is no step. */
  step: number | null;
  goal: string;
  action: string;
  command: string;
  explanation: string;
  risk: Risk | null;
  needs_root: boolean;
  reason: string;
  result: string;
  /** What the check after a step came to, or null without one. */
  confirmed: boolean | null;
  found: string;
  undo: string;
  old_version: string;
  asked_at: string | null;
  decided_at: string | null;
  ended_at: string | null;
  steps: LoggedAction[];
}

export type BrainEvent =
  /** The question is saved, and the answer will be too. */
  | { type: "saved" }
  /** Something of this answer couldn't be saved. The answer itself goes on. */
  | { type: "not_saved"; message: string }
  /**
   * Which model answers from here on. What came before in this answer doesn't count any more.
   * `text` is empty if there is nothing to tell the user.
   */
  | { type: "model"; model: Model; text: string }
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
  | {
      type: "approval_result";
      id: string;
      outcome: "done" | "failed" | "unknown";
      text: string;
      /** Why the activity log doesn't have this end. Missing if it does. */
      not_logged?: string;
    }
  | PlanProgress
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

function send(connection: Connection, path: string, options: RequestInit): Promise<Response> {
  return fetch(`http://${connection.host}:${connection.port}${path}`, {
    ...options,
    headers: { ...options.headers, Authorization: `Bearer ${connection.token}` },
  });
}

async function request<T>(
  connection: Connection,
  path: string,
  timeoutMs: number,
  method: "GET" | "POST" | "PATCH" | "DELETE" = "GET",
  body?: object,
): Promise<T> {
  const response = await send(connection, path, {
    method,
    headers: body && { "Content-Type": "application/json" },
    body: body && JSON.stringify(body),
    signal: AbortSignal.timeout(timeoutMs),
  });
  if (!response.ok) {
    // For some problems the brain has a text for the user.
    const { error } = (await response.json().catch(() => ({}))) as { error?: string };
    throw new Error(error ?? `${path} answered with status ${response.status}`);
  }
  return (await response.json()) as T;
}

export async function isHealthy(connection: Connection): Promise<boolean> {
  try {
    const health = await request<{ status: string }>(connection, "/health", 5000);
    return health.status === "ok";
  } catch {
    return false;
  }
}

/** What the user has to know before the first question. The brain answers none until then. */
export interface Notice {
  id: string;
  title: string;
  facts: { label: string; text: string }[];
}

/** Null if there is nothing to confirm, or nothing any more. */
export async function fetchNotice(connection: Connection): Promise<Notice | null> {
  return (await request<{ notice: Notice | null }>(connection, "/notice", 5000)).notice;
}

/** Returns what is still open, which is another notice if this one was no longer the right one. */
export async function confirmNotice(connection: Connection, id: string): Promise<Notice | null> {
  const path = `/notice/${encodeURIComponent(id)}`;
  return (await request<{ notice: Notice | null }>(connection, path, 5000, "POST")).notice;
}

export function fetchSystem(connection: Connection): Promise<SystemInfo> {
  return request(connection, "/system", 20_000);
}

/** Which model would answer now. Takes a while if there is no connection. */
export async function fetchModel(connection: Connection): Promise<Model> {
  return (await request<{ model: Model }>(connection, "/model", 15_000)).model;
}

export function fetchSettings(connection: Connection): Promise<SavedSettings> {
  return request(connection, "/settings", 10_000);
}

/** Throws if the change couldn't be saved. */
export function changeSettings(
  connection: Connection,
  change: { mode: Mode } | { connection: ModelChoice },
): Promise<SavedSettings> {
  return request(connection, "/settings", 10_000, "PATCH", change);
}

export interface ChatSummary {
  id: string;
  title: string;
  /** When the last question was asked, in ISO 8601. */
  updated_at: string;
}

/** Without an event that ends it, the answer was cut off or is still being given elsewhere. */
export interface SavedTurn {
  id: number;
  question: string;
  events: BrainEvent[];
}

/** The newest first. */
export async function fetchChats(connection: Connection): Promise<ChatSummary[]> {
  return (await request<{ chats: ChatSummary[] }>(connection, "/chats", 10_000)).chats;
}

export async function fetchChat(connection: Connection, id: string): Promise<SavedTurn[]> {
  return (await request<{ turns: SavedTurn[] }>(connection, `/chats/${id}`, 10_000)).turns;
}

/** Returns what the user should know, if the chat is gone but something else went wrong. */
export async function deleteChat(connection: Connection, id: string): Promise<string | null> {
  const path = `/chats/${id}`;
  return (await request<{ problem: string | null }>(connection, path, 20_000, "DELETE")).problem;
}

/** Returns the IDs of the deleted chats, and the same `problem` as `deleteChat`. */
export function deleteAllChats(
  connection: Connection,
): Promise<{ deleted: string[]; problem: string | null }> {
  return request(connection, "/chats", 20_000, "DELETE");
}

/** The last changes, newest first. Rejects with a text for the user. */
export async function fetchActivity(connection: Connection): Promise<LoggedAction[]> {
  let response: Response;
  try {
    response = await send(connection, "/activity", { signal: AbortSignal.timeout(10_000) });
  } catch {
    throw new Error("Couldn’t read the activity log. Use the refresh button to try again.");
  }
  const body = (await response.json()) as { actions?: LoggedAction[]; error?: string };
  if (!body.actions) throw new Error(body.error ?? "Couldn’t read the activity log.");
  return body.actions;
}

/** Where the window can export to. */
export type ExportFolder = "home" | "documents" | "downloads";

/** Writes the whole log to a new file, and returns its path. Rejects with a text for the user. */
export async function exportLog(connection: Connection, folder: ExportFolder): Promise<string> {
  let response: Response;
  try {
    response = await send(connection, "/activity/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ folder }),
      signal: AbortSignal.timeout(20_000),
    });
  } catch {
    throw new Error("Tuxly didn’t answer, so look whether the file is there before you try again.");
  }
  const body = (await response.json()) as { path?: string; error?: string };
  if (!body.path) throw new Error(body.error ?? "The file was not written.");
  return body.path;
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
 * `chat`, which can be any ID. `saved` says that this chat was saved before, so that the brain
 * refuses if it was deleted, instead of starting it again without what is on screen. Without a
 * `mode`, the brain uses the saved one. `onEvent` always ends with exactly one `done`, `error`
 * or `stopped`, unless the answer is abandoned.
 */
export function ask(
  connection: Connection,
  chat: string,
  saved: boolean,
  question: string,
  mode: Mode | null,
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

  socket.onopen = () =>
    socket.send(JSON.stringify({ type: "ask", question, chat, saved, mode }));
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
