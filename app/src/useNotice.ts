import { useEffect, useState } from "react";
import { flushSync } from "react-dom";
import { type Connection, confirmNotice, fetchNotice, type Notice } from "./brain";

/**
 * What the user has to confirm before the brain answers anything. `failures` is any value that
 * changes when an answer fails, because the brain may have refused it for this reason.
 */
export function useNotice(connection: Connection | null, failures: unknown) {
  // With its connection, because a brain that was started again wants it confirmed again.
  const [known, setKnown] = useState<{ connection: Connection; notice: Notice | null } | null>(
    null,
  );

  useEffect(() => {
    if (!connection) return;
    let cancelled = false;
    fetchNotice(connection).then(
      (notice) => {
        if (!cancelled) setKnown({ connection, notice });
      },
      // Then the brain refuses the next question, and this runs again.
      () => {},
    );
    return () => {
      cancelled = true;
    };
  }, [connection, failures]);

  const notice = known?.connection === connection ? (known?.notice ?? null) : null;
  return {
    notice,
    /**
     * Returns whether questions can be asked now, once the page shows it. Rejects if the brain
     * can't be reached.
     */
    async confirm(): Promise<boolean> {
      if (!connection || !notice) return false;
      const open = await confirmNotice(connection, notice.id);
      flushSync(() => setKnown({ connection, notice: open }));
      return open === null;
    },
  };
}
