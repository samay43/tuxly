import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { Model } from "./brain";
import { askForModel } from "./useModel";

beforeEach(() => void vi.useFakeTimers());
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

/** A brain that gives these answers, one after the other. Returns what the window showed. */
function start(back: boolean, ...answers: Model[]) {
  const asked = vi.fn(async () => Response.json({ model: answers.shift() }));
  vi.stubGlobal("fetch", asked);
  const shown: (Model | null)[] = [];
  const connection = { host: "127.0.0.1", port: 1, token: "t" };
  const stop = askForModel(connection, back, (model) => shown.push(model));
  return { asked, shown, stop };
}

test("the brain is asked once", async () => {
  const { asked, shown } = start(false, "offline", "online");
  await vi.advanceTimersByTimeAsync(60_000);
  expect(shown).toEqual(["offline"]);
  expect(asked).toHaveBeenCalledTimes(1);
});

test("once more if the connection is back but doesn't work yet, and only then", async () => {
  const { shown } = start(true, "offline", "offline", "online");
  await vi.advanceTimersByTimeAsync(4_900);
  expect(shown).toEqual(["offline"]);
  await vi.advanceTimersByTimeAsync(60_000);
  expect(shown).toEqual(["offline", "offline"]);

  const { asked } = start(true, "online", "offline");
  await vi.advanceTimersByTimeAsync(60_000);
  expect(asked).toHaveBeenCalledTimes(1);
});

test("nothing is asked or shown after it was stopped", async () => {
  const { asked, shown, stop } = start(true, "offline", "online");
  await vi.advanceTimersByTimeAsync(100);
  stop();
  await vi.advanceTimersByTimeAsync(60_000);
  expect(asked).toHaveBeenCalledTimes(1);
  expect(shown).toEqual(["offline"]);
});
