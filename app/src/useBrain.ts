import { useCallback, useEffect, useState } from "react";
import { type Connection, isHealthy, startBrain } from "./brain";

const START_TIMEOUT_MS = 20_000;
const START_POLL_MS = 200;
const HEALTH_POLL_MS = 5_000;

export type BrainState =
  | { status: "starting" }
  | { status: "connected"; connection: Connection }
  | { status: "down"; message: string; details?: string };

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

async function waitUntilHealthy(connection: Connection): Promise<void> {
  const deadline = Date.now() + START_TIMEOUT_MS;
  while (!(await isHealthy(connection))) {
    if (Date.now() > deadline) {
      throw new Error("Tuxly’s background service started but isn’t responding. Start it again.");
    }
    await sleep(START_POLL_MS);
  }
}

/** Starts the brain when the app opens, then keeps checking that it is still there. */
export function useBrain() {
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<BrainState>({ status: "starting" });

  useEffect(() => {
    let cancelled = false;
    async function start() {
      try {
        const connection = await startBrain(attempt > 0);
        await waitUntilHealthy(connection);
        if (!cancelled) setState({ status: "connected", connection });
      } catch (error) {
        // From the Rust side with details, and from here as an Error without them.
        const { message, details } = error as { message: string; details?: string };
        if (!cancelled) setState({ status: "down", message, details });
      }
    }
    void start();
    return () => {
      cancelled = true;
    };
  }, [attempt]);

  const connection = state.status === "connected" ? state.connection : null;
  useEffect(() => {
    if (!connection) return;
    let cancelled = false;
    async function watch(current: Connection) {
      while (!cancelled) {
        await sleep(HEALTH_POLL_MS);
        if (cancelled || (await isHealthy(current)) || cancelled) continue;
        setState({
          status: "down",
          message: "Tuxly’s background service stopped. Start it again to keep asking questions.",
        });
        return;
      }
    }
    void watch(connection);
    return () => {
      cancelled = true;
    };
  }, [connection]);

  const restart = useCallback(() => {
    setState({ status: "starting" });
    setAttempt((previous) => previous + 1);
  }, []);

  return { state, connection, restart };
}
