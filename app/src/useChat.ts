import { useEffect, useReducer, useRef, useState } from "react";
import { type Answer, ask, type Connection, fetchChat, type Mode } from "./brain";
import { chatReducer, openApproval } from "./chat";

/** crypto.randomUUID() would be shorter, but some webviews only have it on https pages. */
function newChatId(): string {
  return crypto.getRandomValues(new Uint32Array(4)).join("-");
}

export function useChat(connection: Connection | null, mode: Mode | null) {
  const [turns, dispatch] = useReducer(chatReducer, []);
  const answer = useRef<Answer | null>(null);
  // Follow-up questions work because the brain remembers and saves the chat with this ID.
  const [id, setId] = useState(newChatId);
  // Whatever the user does while a chat is being fetched is newer than the wish to open it.
  const latest = useRef(0);

  useEffect(() => () => answer.current?.abandon(), []);

  const last = turns.at(-1);
  const answering = last?.status === "answering";

  function start(question: string) {
    if (!connection) return;
    latest.current += 1;
    answer.current = ask(connection, id, question, mode, (event) =>
      dispatch({ type: "event", event }),
    );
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
      dispatch({ type: "decide", id, approved });
      answer.current?.decide(id, approved);
    },
    stop() {
      answer.current?.stop();
    },
    /** Shows a saved chat. Returns false if the user has done something else in the meantime. */
    async open(saved: string): Promise<boolean> {
      if (!connection) return false;
      latest.current += 1;
      const wish = latest.current;
      const turns = await fetchChat(connection, saved);
      if (wish !== latest.current) return false;
      answer.current?.abandon();
      setId(saved);
      dispatch({ type: "load", turns });
      return true;
    },
    clear() {
      latest.current += 1;
      answer.current?.abandon();
      setId(newChatId());
      dispatch({ type: "clear" });
    },
  };
}
