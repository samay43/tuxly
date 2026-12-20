import { useEffect, useReducer, useRef } from "react";
import { type Answer, ask, type Connection } from "./brain";
import { chatReducer } from "./chat";

export function useChat(connection: Connection | null) {
  const [turns, dispatch] = useReducer(chatReducer, []);
  const answer = useRef<Answer | null>(null);

  useEffect(() => () => answer.current?.abandon(), []);

  const last = turns.at(-1);
  const answering = last?.status === "answering";

  function open(question: string) {
    if (!connection) return;
    answer.current = ask(connection, question, (event) => dispatch({ type: "event", event }));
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
    stop() {
      answer.current?.stop();
    },
    clear() {
      answer.current?.abandon();
      dispatch({ type: "clear" });
    },
  };
}
