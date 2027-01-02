import { useEffect, useReducer, useRef, useState } from "react";
import { type Answer, ask, type Connection, fetchChat, type LoggedAction, type Mode } from "./brain";
import { chatReducer, openApproval } from "./chat";
import { CurrentChat } from "./currentChat";
import { revealHidden } from "./format";

export function useChat(connection: Connection | null, mode: Mode | null) {
  const [turns, dispatch] = useReducer(chatReducer, []);
  const answer = useRef<Answer | null>(null);
  // Follow-up questions work because the brain remembers and saves the chat with this ID.
  const [current] = useState(() => new CurrentChat());
  // The same, for what is drawn. After a wait only `current` is right.
  const [id, setId] = useState(current.id);

  useEffect(() => () => answer.current?.abandon(), []);

  const last = turns.at(-1);
  const answering = last?.status === "answering";

  function start(question: string, undo?: string) {
    if (!connection) return;
    current.stay();
    answer.current = ask(connection, current.id, current.saved, question, mode, undo, (event) => {
      if (event.type === "saved") current.saved = true;
      dispatch({ type: "event", event });
    });
  }

  function clear() {
    answer.current?.abandon();
    setId(current.startNew());
    dispatch({ type: "clear" });
  }

  function send(question: string, undo?: string) {
    if (!connection || answering) return;
    dispatch({ type: "ask", question, undo });
    start(question, undo);
  }

  return {
    id,
    turns,
    answering,
    send: (question: string) => send(question),
    /** Asks about undoing a change, with a card like for any other change. */
    undo: ({ id, command }: LoggedAction) => send(`Undo this change: ${revealHidden(command)}`, id),
    retry() {
      if (!connection || answering || !last) return;
      dispatch({ type: "retry" });
      start(last.question, last.undo);
    },
    decide(id: string, approved: boolean) {
      if (openApproval(last)?.id !== id) return;
      // Opening another chat now would cut off what was just approved.
      current.stay();
      dispatch({ type: "decide", id, approved });
      answer.current?.decide(id, approved);
    },
    stop() {
      answer.current?.stop();
    },
    /** Shows a saved chat. Returns false if the user has done something else in the meantime. */
    async open(saved: string): Promise<boolean> {
      if (!connection) return false;
      const turns = await current.open(saved, () => fetchChat(connection, saved));
      // Deleted in the very moment it was opened.
      if (!turns || current.id !== saved) return false;
      answer.current?.abandon();
      setId(saved);
      dispatch({ type: "load", turns });
      return true;
    },
    /**
     * Deletes a saved chat with `work`, and clears the screen if that chat is on it by then.
     * Returns what `work` does, and whether the screen was cleared.
     */
    async remove<T>(saved: string, work: () => Promise<T>) {
      const { result, wasOpen } = await current.remove(saved, work);
      if (wasOpen) clear();
      return { result, cleared: wasOpen };
    },
    clear,
  };
}
