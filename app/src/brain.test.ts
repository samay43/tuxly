import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { ask, type BrainEvent } from "./brain";

class FakeSocket {
  static readonly OPEN = 1;
  static last: FakeSocket;
  readyState = 1;
  sent: unknown[] = [];
  closed = false;
  onopen?: () => void;
  onmessage?: (message: { data: string }) => void;
  onclose?: () => void;

  constructor() {
    FakeSocket.last = this;
  }

  send(text: string) {
    this.sent.push(JSON.parse(text));
  }

  close() {
    this.closed = true;
    this.readyState = 3;
    this.onclose?.();
  }

  receive(message: object) {
    this.onmessage?.({ data: JSON.stringify(message) });
  }
}

beforeEach(() => vi.stubGlobal("WebSocket", FakeSocket));
afterEach(() => vi.unstubAllGlobals());

function start(undo?: string) {
  const events: BrainEvent[] = [];
  const connection = { host: "127.0.0.1", port: 1, token: "t" };
  const answer = ask(connection, "chat", true, "question", "expert", undo, (event) =>
    events.push(event),
  );
  const socket = FakeSocket.last;
  socket.onopen?.();
  return { answer, socket, events, types: () => events.map(({ type }) => type) };
}

test("a question says which chat it belongs to, that this one is saved, and who it is for", () => {
  expect(start().socket.sent).toEqual([
    { type: "ask", question: "question", chat: "chat", saved: true, mode: "expert" },
  ]);
});

test("an undo says which change it is about", () => {
  expect(start("c1").socket.sent).toMatchObject([{ type: "ask", undo: "c1" }]);
});

test("a decision is sent with the ID of its request", () => {
  const { answer, socket } = start();
  answer.decide("r1", true);
  answer.decide("r2", false);
  expect(socket.sent.slice(1)).toEqual([
    { type: "decision", id: "r1", approved: true },
    { type: "decision", id: "r2", approved: false },
  ]);
});

test("a decision that came too late doesn't end the answer", () => {
  const { socket, types } = start();
  socket.receive({ type: "approval", id: "r1" });
  socket.receive({ type: "rejected", message: "No longer open." });
  expect(socket.closed).toBe(false);
  socket.receive({ type: "approval_result", id: "r1", outcome: "done", text: "" });
  socket.receive({ type: "done", answer: "Done." });
  expect(types()).toEqual(["approval", "approval_result", "done"]);
});

test("a refused question ends the answer", () => {
  const { socket, events } = start();
  socket.receive({ type: "rejected", message: "Too long." });
  expect(events).toEqual([{ type: "error", message: "Too long.", kind: "other" }]);
  expect(socket.closed).toBe(true);
});

test("a lost connection ends the answer, and takes no more decisions", () => {
  const { answer, socket, events, types } = start();
  socket.receive({ type: "approval", id: "r1" });
  socket.close();
  answer.decide("r1", true);
  expect(types()).toEqual(["approval", "error"]);
  // A change may have been made, so this must not tell the user to simply try again.
  expect(JSON.stringify(events)).not.toMatch(/try again/i);
  expect(socket.sent).toHaveLength(1);
});
