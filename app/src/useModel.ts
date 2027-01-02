import { useEffect, useState } from "react";
import { type Connection, fetchModel, type Model, type ModelChoice } from "./brain";

/**
 * Which model answers, or null while that isn't known. The brain is only asked at the start, after
 * another choice in the settings, and when the system says that the connection was lost or is back.
 * Each answer then says which model really gave it.
 */
export function useModel(connection: Connection | null, choice: ModelChoice | null) {
  const [model, setModel] = useState<Model | null>(null);
  const [changes, setChanges] = useState(0);

  useEffect(() => {
    const onChange = () => setChanges((count) => count + 1);
    window.addEventListener("online", onChange);
    window.addEventListener("offline", onChange);
    return () => {
      window.removeEventListener("online", onChange);
      window.removeEventListener("offline", onChange);
    };
  }, []);

  useEffect(() => {
    if (!connection || !choice) return;
    let cancelled = false;
    fetchModel(connection).then(
      (model) => {
        if (!cancelled) setModel(model);
      },
      () => {
        if (!cancelled) setModel(null);
      },
    );
    return () => {
      cancelled = true;
    };
  }, [connection, choice, changes]);

  return { model, setModel };
}
