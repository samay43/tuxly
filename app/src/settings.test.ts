import { afterEach, expect, test, vi } from "vitest";
import { Settings, type SettingsState, UNKNOWN } from "./settings";

afterEach(() => vi.unstubAllGlobals());

/** A brain that keeps the settings. Its answers wait for `release` if `slow` is set. */
function start() {
  const brain = {
    mode: "beginner",
    connection: "automatic",
    broken: false,
    slow: false,
    saved: [] as string[],
  };
  const all = () => ({ mode: brain.mode, connection: brain.connection, problem: null });
  let release = () => {};
  vi.stubGlobal("fetch", async (_url: string, { method, body }: RequestInit) => {
    const answer = method === "GET" ? all() : { error: "The disk is full." };
    if (brain.slow) await new Promise<void>((resolve) => (release = resolve));
    if (method === "GET") return Response.json(answer);
    if (brain.broken) return Response.json(answer, { status: 503 });
    const change = JSON.parse(body as string) as { mode?: string; connection?: string };
    Object.assign(brain, change);
    brain.saved.push(...Object.values(change));
    return Response.json(all());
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
  expect(now()).toEqual({ mode: "beginner", connection: "automatic", problem: null });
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
  expect(now()).toEqual({ mode: "expert", connection: null, problem: null });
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
  // Another window can still change the connection, and that has to show.
  brain.connection = "offline_only";
  await settings.refresh();
  expect(now().mode).toBe("expert");
  expect(now().connection).toBe("offline_only");
  expect(now().problem).toContain("couldn’t be saved. The disk is full.");
  brain.broken = false;
  await settings.chooseConnection("automatic");
  expect(now().connection).toBe("automatic");
  expect(now().problem).toContain("couldn’t be saved. The disk is full.");
  await settings.choose("expert");
  expect(now()).toEqual({ mode: "expert", connection: "automatic", problem: null });
  brain.mode = "beginner";
  await settings.refresh();
  expect(now().mode).toBe("beginner");
});

test("the connection is only shown as changed once it is saved", async () => {
  const { brain, settings, now } = start();
  await settings.refresh();
  const choosing = settings.chooseConnection("offline_only");
  expect(now().connection).toBe("automatic");
  await choosing;
  expect(now()).toEqual({ mode: "beginner", connection: "offline_only", problem: null });

  brain.broken = true;
  await settings.chooseConnection("automatic");
  expect(now().connection).toBe("offline_only");
  expect(now().problem).toBe("The connection couldn’t be changed. The disk is full.");
  // It was saved, but the answer about it got lost.
  brain.connection = "automatic";
  await settings.chooseConnection("automatic");
  expect(now().connection).toBe("automatic");
});
