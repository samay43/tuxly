import { afterEach, expect, test, vi } from "vitest";
import { Settings, type SettingsState, UNKNOWN } from "./settings";

afterEach(() => vi.unstubAllGlobals());

/** A brain that keeps the mode. Its answers wait for `release` if `slow` is set. */
function start() {
  const brain = { mode: "beginner", broken: false, slow: false, saved: [] as string[] };
  let release = () => {};
  vi.stubGlobal("fetch", async (_url: string, { method, body }: RequestInit) => {
    const answer =
      method === "GET" ? { mode: brain.mode, problem: null } : { error: "The disk is full." };
    if (brain.slow) await new Promise<void>((resolve) => (release = resolve));
    if (method === "GET") return Response.json(answer);
    if (brain.broken) return Response.json(answer, { status: 503 });
    brain.mode = (JSON.parse(body as string) as { mode: string }).mode;
    brain.saved.push(brain.mode);
    return Response.json({ mode: brain.mode, problem: null });
  });
  const shown: SettingsState[] = [UNKNOWN];
  const connection = { host: "127.0.0.1", port: 1, token: "t" };
  const settings = new Settings(connection, (state) => shown.push(state));
  return { brain, settings, now: () => shown.at(-1)!, release: () => release() };
}

test("the saved mode is shown, also when something else changed it", async () => {
  const { brain, settings, now } = start();
  expect(now().mode).toBeNull();
  await settings.refresh();
  expect(now()).toEqual({ mode: "beginner", problem: null });
  brain.mode = "expert";
  await settings.refresh();
  expect(now().mode).toBe("expert");
});

test("a choice shows at once, and the last one is saved last", async () => {
  const { brain, settings, now } = start();
  void settings.choose("expert");
  expect(now().mode).toBe("expert");
  void settings.choose("beginner");
  await settings.choose("expert");
  expect(brain.saved).toEqual(["expert", "beginner", "expert"]);
  expect(now()).toEqual({ mode: "expert", problem: null });
});

test("an older answer doesn't undo a choice", async () => {
  const { brain, settings, now, release } = start();
  brain.slow = true;
  const reading = settings.refresh();
  await Promise.resolve();
  const choosing = settings.choose("expert");
  brain.slow = false;
  release();
  await reading;
  expect(now().mode).toBe("expert");
  await choosing;
  expect(now().mode).toBe("expert");
});

test("a choice that couldn't be saved holds, and the user is told", async () => {
  const { brain, settings, now } = start();
  brain.broken = true;
  await settings.choose("expert");
  await settings.refresh();
  expect(now().mode).toBe("expert");
  expect(now().problem).toContain("couldn’t be saved. The disk is full.");
  brain.broken = false;
  await settings.choose("expert");
  expect(now()).toEqual({ mode: "expert", problem: null });
  brain.mode = "beginner";
  await settings.refresh();
  expect(now().mode).toBe("beginner");
});
