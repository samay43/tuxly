import { type KeyboardEvent, type Ref, useImperativeHandle, useLayoutEffect, useRef, useState } from "react";
import { MAX_QUESTION_LENGTH } from "../brain";
import { Icon } from "./Icon";

interface ComposerProps {
  ref: Ref<HTMLTextAreaElement>;
  answering: boolean;
  connected: boolean;
  onSend: (question: string) => void;
  onStop: () => void;
}

export function Composer({ ref, answering, connected, onSend, onStop }: ComposerProps) {
  const [draft, setDraft] = useState("");
  const input = useRef<HTMLTextAreaElement>(null);
  useImperativeHandle(ref, () => input.current!);

  // Grow with the text, up to the maximum height in the stylesheet.
  useLayoutEffect(() => {
    const element = input.current!;
    element.style.height = "auto";
    element.style.height = `${element.scrollHeight}px`;
  }, [draft]);

  function send() {
    const question = draft.trim();
    if (!question || answering || !connected) return;
    onSend(question);
    setDraft("");
  }

  function onKeyDown(event: KeyboardEvent) {
    // While composing, for example in Japanese, Enter picks a word.
    if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
    event.preventDefault();
    send();
  }

  return (
    <form
      className="composer"
      onSubmit={(event) => {
        event.preventDefault();
        send();
      }}
    >
      {/* Stays editable during an answer, so that the next question can be prepared. */}
      <textarea
        ref={input}
        name="question"
        aria-label="Ask Tuxly"
        rows={1}
        autoFocus
        autoComplete="off"
        maxLength={MAX_QUESTION_LENGTH}
        placeholder={answering ? "Tuxly is answering…" : "Ask Tuxly about your system…"}
        value={draft}
        onChange={(event) => setDraft(event.target.value)}
        onKeyDown={onKeyDown}
      />
      {answering ? (
        <button type="button" className="button-stop" onClick={onStop}>
          <Icon name="stop" size={12} />
          Stop
        </button>
      ) : (
        <button
          type="submit"
          className="button-send"
          aria-label="Send"
          disabled={!connected || !draft.trim()}
        >
          <Icon name="send" size={16} strokeWidth={2.2} />
        </button>
      )}
    </form>
  );
}
