import { expect, test } from "vitest";
import type { BrainEvent } from "./brain";
import { chatReducer, commandOf, type ToolRun, type Turn } from "./chat";

const START: BrainEvent = { type: "tool_start", id: "1", name: "a_tool", label: "checking" };
const END: BrainEvent = { ...START, type: "tool_end", duration_ms: 34, is_error: false };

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

test("a finished check keeps the duration from the brain", () => {
  expect(play(START, END).tools).toEqual([
    { id: "1", name: "a_tool", label: "checking", status: "done", durationMs: 34 },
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
  const failed = play(START, { type: "error", message: "No internet." });
  expect(failed).toMatchObject({ status: "failed", error: "No internet." });
  expect(failed.tools[0]?.status).toBe("stopped");
});

test("trying again replaces the failed turn, and a new chat clears everything", () => {
  const failed = [play({ type: "error", message: "No internet." })];
  const retried = chatReducer(failed, { type: "retry" });
  expect(retried).toMatchObject([{ question: "q", status: "answering", tools: [] }]);
  expect(retried[0]?.id).not.toBe(failed[0]?.id);
  expect(chatReducer(retried, { type: "clear" })).toEqual([]);
});

test("only the label of a command that runs contains a command", () => {
  const run = (name: string, label: string): ToolRun => ({ id: "1", name, label, status: "done" });
  expect(commandOf(run("run_readonly", "running lspci -nnk"))).toBe("lspci -nnk");
  expect(commandOf(run("run_readonly", "asking for a command that is not allowed"))).toBeNull();
  expect(commandOf(run("services", "running checks"))).toBeNull();
});
