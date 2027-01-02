import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, expect, test, vi } from "vitest";
import { exportLog, fetchActivity, type LoggedAction } from "../brain";
import { isOpen, markOf, revisionOf, titleOf } from "../changes";
import { type ChatAction, chatReducer, type Turn } from "../chat";
import { ChangeList } from "./ChangesPanel";

const CHANGE: LoggedAction = {
  id: "c1",
  kind: "change",
  state: "done",
  summary: "Approved and done",
  step: null,
  goal: "",
  action: "",
  command: "dnf -y install vlc",
  explanation: "Installs vlc.",
  risk: "medium",
  needs_root: true,
  reason: "You asked for it.",
  result: "Installed.",
  confirmed: null,
  found: "",
  undo: "",
  can_undo: false,
  old_version: "",
  asked_at: "2026-12-29T10:00:00+00:00",
  decided_at: "2026-12-29T10:01:00+00:00",
  ended_at: "2026-12-29T10:02:00+00:00",
  steps: [],
};
const CONNECTION = { host: "127.0.0.1", port: 1, token: "t" };

const change = (fields: Partial<LoggedAction>): LoggedAction => ({ ...CHANGE, ...fields });
const render = (...actions: LoggedAction[]) =>
  renderToStaticMarkup(<ChangeList actions={actions} answering={false} onUndo={() => {}} />);

afterEach(() => {
  vi.unstubAllGlobals();
});

function answer(status: number, body: object) {
  const fetch = vi.fn<(url: string, options: RequestInit) => Promise<Response>>(async () =>
    Response.json(body, { status }),
  );
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

test("a change shows what was asked, decided and reported", () => {
  const html = render(change({ undo: "Remove vlc.", old_version: "/old" }));
  for (const part of [
    CHANGE.command,
    "Approved and done.",
    "Installs vlc.",
    "Reason from the model",
    "medium, needed administrator rights",
    "Decided",
    "Installed.",
    "Remove vlc.",
    "/old",
  ]) {
    expect(html).toContain(part);
  }
});

test("a plan has its steps inside", () => {
  const step = change({ id: "s1", step: 1, action: "install vlc", state: "not_run" });
  const html = render(change({ id: "p", kind: "plan", goal: "Watch films", steps: [step] }));
  expect(html).toContain("Plan “Watch films”");
  expect(html).toContain("1. install vlc");
  expect(html).toContain("Not done");
});

test("only a change that is known to be done says so", () => {
  const states: LoggedAction["state"][] = [
    "waiting",
    "asking",
    "declined",
    "stopped",
    "not_run",
    "running",
    "failed",
    "partial",
    "unknown",
  ];
  for (const state of states) expect(markOf(change({ state })).text).not.toBe("Done");
  expect(markOf(change({})).text).toBe("Done");
  expect(markOf(change({ confirmed: false })).text).toBe("Not confirmed");
  // A state that a newer brain may send.
  expect(markOf(change({ state: "new" as "done" })).text).toBe("End not known");
});

test("text from the log is never markup, and hidden characters are shown", () => {
  const text = "<img src=x onerror=alert(1)> **bold** \u202e";
  const html = render(
    change({ command: text, explanation: text, reason: text, result: text, found: text, undo: text }),
    change({ id: "p", kind: "plan", goal: text }),
  );
  expect(html).not.toContain("<img");
  expect(html).not.toContain("<strong>");
  expect(html).not.toContain("\u202e");
});

test("the panel looks again while something has no end", () => {
  expect(isOpen(change({}))).toBe(false);
  expect(isOpen(change({ state: "running" }))).toBe(true);
  expect(isOpen(change({ steps: [change({ state: "asking" })] }))).toBe(true);
});

test("a decision, a result and the end of the answer each load the log again", () => {
  const ask: ChatAction = { type: "ask", question: "x" };
  let turns: Turn[] = chatReducer([], ask);
  const seen = new Set([revisionOf(turns)]);
  for (const event of [
    { ...CHANGE, type: "approval", id: "r", timeout_s: 1, details: "", step: undefined },
    { type: "approval_end", id: "r", outcome: "approved" },
    { type: "approval_result", id: "r", outcome: "done", text: "" },
    { type: "done", answer: "" },
  ]) {
    turns = chatReducer(turns, { type: "event", event } as ChatAction);
    seen.add(revisionOf(turns));
  }
  expect(seen.size).toBe(5);
});

test("a reading is never called a change", () => {
  const reading = change({ kind: "reading", summary: "Approved and read" });
  expect(markOf(reading).text).toBe("Read");
  expect(markOf(change({ kind: "reading", state: "failed" })).text).toBe("Failed");
  const html = render(reading);
  expect(html).toContain("Approved and read.");
  expect(html).not.toMatch(/>[^<]*[Cc]hange/);
});

test("titles", () => {
  expect(titleOf(change({}))).toBe(CHANGE.command);
  expect(titleOf(change({ step: 2, action: "create a folder" }))).toBe("2. create a folder");
});

test("the log is asked for with the token", async () => {
  const fetch = answer(200, { actions: [CHANGE] });
  expect(await fetchActivity(CONNECTION)).toEqual([CHANGE]);
  expect(fetch.mock.calls[0]![0]).toBe("http://127.0.0.1:1/activity");
  expect(fetch.mock.calls[0]![1].headers).toMatchObject({ Authorization: "Bearer t" });
});

test("the reason why the log can’t be read reaches the user", async () => {
  answer(503, { error: "The log is broken." });
  await expect(fetchActivity(CONNECTION)).rejects.toThrow("The log is broken.");
  vi.stubGlobal("fetch", () => Promise.reject(new TypeError("refused")));
  await expect(fetchActivity(CONNECTION)).rejects.toThrow("refresh button");
});

test("an export sends a folder and no path", async () => {
  const fetch = answer(200, { path: "/home/me/a.txt" });
  expect(await exportLog(CONNECTION, "documents")).toBe("/home/me/a.txt");
  expect(JSON.parse(fetch.mock.calls[0]![1].body as string)).toEqual({ folder: "documents" });
  expect(fetch.mock.calls[0]![1]).toMatchObject({
    method: "POST",
    headers: { Authorization: "Bearer t", "Content-Type": "application/json" },
  });
});

test("the reason why an export failed reaches the user", async () => {
  answer(400, { error: "The folder doesn’t exist." });
  await expect(exportLog(CONNECTION, "documents")).rejects.toThrow("The folder doesn’t exist.");
  vi.stubGlobal("fetch", () => Promise.reject(new TypeError("refused")));
  await expect(exportLog(CONNECTION, "home")).rejects.toThrow("look whether the file is there");
});

test("only what Tuxly can undo itself has a button, also in a plan", () => {
  const file = change({ command: "write ~/.bashrc", undo: "use Undo", can_undo: true });
  const html = render(file);
  expect(html).toContain("Undo…</button>");
  expect(html).not.toContain("disabled");
  // The button says it already.
  expect(html).not.toContain("use Undo");
  expect(render(change({ kind: "plan", steps: [file] }))).toContain("Undo…</button>");
  expect(render(change({ undo: "Remove vlc." }))).not.toContain("Undo…");
});

test("nothing can be undone during an answer, and it says why", () => {
  const html = renderToStaticMarkup(
    <ChangeList actions={[change({ can_undo: true })]} answering onUndo={() => {}} />,
  );
  expect(html).toContain("disabled");
  expect(html).toContain("once Tuxly has finished its answer");
});
