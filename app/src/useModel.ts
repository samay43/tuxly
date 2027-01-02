import { useEffect, useState } from "react";
import { type Connection, fetchModel, type Model, type ModelChoice } from "./brain";

const AGAIN_MS = 5_000;

/**
 * Asks the brain once which model would answer. `back`: the connection has just come back. It can
 * take a moment until it works, so this asks once more if the answer is still "offline".
 * Returns a function that stops it.
 */
export function askForModel(
  connection: Connection,
  back: boolean,
  onModel: (model: Model | null) => void,
): () => void {
  let stopped = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  async function look(again: boolean) {
    const model = await fetchModel(connection).catch(() => null);
    if (stopped) return;
    onModel(model);
    if (again && model === "offline") timer = setTimeout(() => void look(false), AGAIN_MS);
  }
  void look(back);
  return () => {
    stopped = true;
    clearTimeout(timer);
  };
}

/**
 * Which model answers, or null while that isn't known. The brain is only asked at the start, after
 * another choice in the settings, and when the system says that the connection was lost or is back.
 * Each answer then says which model really gave it.
 */
export function useModel(connection: Connection | null, choice: ModelChoice | null) {
  const [model, setModel] = useState<Model | null>(null);
  // A new object for each event, so that the same one twice also counts.
  const [network, setNetwork] = useState({ back: false });

  useEffect(() => {
    const onChange = ({ type }: Event) => setNetwork({ back: type === "online" });
    window.addEventListener("online", onChange);
    window.addEventListener("offline", onChange);
    return () => {
      window.removeEventListener("online", onChange);
      window.removeEventListener("offline", onChange);
    };
  }, []);

  useEffect(() => {
    if (connection && choice) return askForModel(connection, network.back, setModel);
  }, [connection, choice, network]);

  return { model, setModel };
}
