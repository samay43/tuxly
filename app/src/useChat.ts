import { useEffect, useReducer, useRef, useState } from "react";
import { type Answer, ask, type Connection, fetchChat, type Mode, type Model } from "./brain";
import { chatReducer, openApproval } from "./chat";
import { CurrentChat } from "./currentChat";

export function useChat(
  connection: Connection | null,
  mode: Mode | null,
  onModel: (model: Model) => void,
) {
  const [turns, dispatch] = useReducer(chatReducer, []);
  const answer = useRef<Answer | null>(null);
  // Follow-up questions work because the brain remembers and saves the chat with this ID.
  const [current] = useState(() => new CurrentChat());
  // The same, for what is drawn. After a wait only `current` is right.
  const [id, setId] = useState(current.id);

  useEffect(() => () => answer.current?.abandon(), []);

  const last = turns.at(-1);
  const answering = last?.status === "answering";

  function start(question: string) {
    if (!connection) return;
    current.stay();
    answer.current = ask(connection, current.id, current.saved, question, mode, (event) => {
      if (event.type === "saved") current.saved = true;
      if (event.type === "model") onModel(event.model);
      dispatch({ type: "event", event });
    });
  }

  function clear() {
    answer.current?.abandon();
    setId(current.startNew());
    dispatch({ type: "clear" });
  }

  /**
   * Deletes a saved chat with `work`, and clears the screen if that chat is on it by then.
   * Returns what `work` does, and whether the screen was cleared.
   */
  async function remove<T>(saved: string | null, work: () => Promise<T>) {
    const { result, wasOpen } = await current.remove(saved, work);
    if (wasOpen) clear();
    return { result, cleared: wasOpen };
  }

  return {
    id,
    turns,
    answering,
    send(question: string) {
      if (!connection || answering) return;
      dispatch({ type: "ask", question });
      start(question);
    },
    retry() {
      if (!connection || answering || !last) return;
      dispatch({ type: "retry" });
      start(last.question);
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
    remove,
    /** The same for all saved chats. One that isn't saved stays on the screen. */
    removeAll<T>(work: () => Promise<T>) {
      return remove(current.saved ? current.id : null, work);
    },
    clear,
  };
}
