import { useCallback, useEffect, useState } from "react";
import { type ChatSummary, type Connection, deleteAllChats, deleteChat, fetchChats } from "./brain";
import { messageOf } from "./settings";
import { useVisits } from "./useVisits";

/**
 * The saved chats. They are read again when `version` changes, and when the user comes back to the
 * window, because another one can have changed them.
 */
export function useHistory(connection: Connection | null, version: string) {
  /** Null until they were read for the first time. */
  const [chats, setChats] = useState<ChatSummary[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const visits = useVisits();
  const [removals, setRemovals] = useState(0);

  useEffect(() => {
    if (!connection) return;
    let cancelled = false;
    fetchChats(connection).then(
      (chats) => {
        if (cancelled) return;
        setChats(chats);
        setProblem(null);
      },
      (error: unknown) => {
        if (!cancelled) setProblem(messageOf(error));
      },
    );
    return () => {
      cancelled = true;
    };
  }, [connection, version, visits, removals]);

  /** Throws if the chat is still there. Returns what else the user should know. */
  const remove = useCallback(
    async (id: string): Promise<string | null> => {
      if (!connection) throw new Error("Tuxly isn’t running.");
      const problem = await deleteChat(connection, id);
      setChats((chats) => chats?.filter((chat) => chat.id !== id) ?? null);
      // Also drops a list that was asked for before, and could still have the chat.
      setRemovals((count) => count + 1);
      return problem;
    },
    [connection],
  );

  /** The same for all of them. Also returns the IDs of the deleted chats. */
  const clear = useCallback(async () => {
    if (!connection) throw new Error("Tuxly isn’t running.");
    const result = await deleteAllChats(connection);
    setChats([]);
    setRemovals((count) => count + 1);
    return result;
  }, [connection]);

  return { chats, problem, remove, clear };
}
