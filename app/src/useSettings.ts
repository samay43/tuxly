import { useCallback, useEffect, useRef, useState } from "react";
import type { Connection, Mode, ModelChoice } from "./brain";
import { Settings, UNKNOWN } from "./settings";
import { useVisits } from "./useVisits";

/** They are read again with `refresh`, and when the user comes back to the window. */
export function useSettings(connection: Connection | null) {
  const [state, setState] = useState(UNKNOWN);
  const settings = useRef<Settings | null>(null);
  const visits = useVisits();

  useEffect(() => {
    if (!connection) return;
    let current = true;
    settings.current = new Settings(connection, (state) => {
      if (current) setState(state);
    });
    return () => {
      current = false;
      settings.current = null;
    };
  }, [connection]);

  const refresh = useCallback(() => void settings.current?.refresh(), []);
  useEffect(refresh, [refresh, connection, visits]);

  return {
    ...state,
    refresh,
    chooseMode: (mode: Mode) => void settings.current?.choose(mode),
    chooseConnection: (choice: ModelChoice) => void settings.current?.chooseConnection(choice),
  };
}
