import { useEffect, useReducer, useRef } from "react";
import { type Answer, ask, type Connection } from "./brain";
import { chatReducer, openApproval } from "./chat";

/** crypto.randomUUID() would be shorter, but some webviews only have it on https pages. */
function newChatId(): string {
  return crypto.getRandomValues(new Uint32Array(4)).join("-");
}

export function useChat(connection: Connection | null) {
  const [turns, dispatch] = useReducer(chatReducer, []);
  const answer = useRef<Answer | null>(null);
  // Follow-up questions work because the brain remembers the chat with this ID.
  const chat = useRef(newChatId());

  useEffect(() => () => answer.current?.abandon(), []);

  const last = turns.at(-1);
  const answering = last?.status === "answering";

  function open(question: string) {
    if (!connection) return;
    answer.current = ask(connection, chat.current, question, (event) => dispatch({ type: "event", event }));
  }

  return {
    turns,
    answering,
    send(question: string) {
      if (!connection || answering) return;
      dispatch({ type: "ask", question });
      open(question);
    },
    retry() {
      if (!connection || answering || !last) return;
      dispatch({ type: "retry" });
      open(last.question);
    },
    decide(id: string, approved: boolean) {
      if (openApproval(last)?.id !== id) return;
      dispatch({ type: "decide", id, approved });
      answer.current?.decide(id, approved);
    },
    stop() {
      answer.current?.stop();
    },
    clear() {
      answer.current?.abandon();
      chat.current = newChatId();
      dispatch({ type: "clear" });
    },
  };
}
