import { useEffect, useRef } from "react";
import { openApproval } from "../chat";
import type { BrainState } from "../useBrain";
import type { useChat } from "../useChat";
import { Composer } from "./Composer";
import { EmptyState } from "./EmptyState";
import { Icon } from "./Icon";
import { TurnView } from "./TurnView";

/** Closer to the end than this counts as reading along. */
const FOLLOW_DISTANCE_PX = 80;

interface ChatProps {
  chat: ReturnType<typeof useChat>;
  brain: BrainState;
  onRestart: () => void;
}

export function Chat({ chat, brain, onRestart }: ChatProps) {
  const { turns, answering } = chat;
  const connected = brain.status === "connected";
  const scroller = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const following = useRef(true);
  const lastScrollTop = useRef(0);
  const empty = turns.length === 0;

  // Runs when the answer grows, and when a notice or a longer question makes the chat smaller.
  useEffect(() => {
    const element = scroller.current!;
    const observer = new ResizeObserver(() => {
      if (following.current) element.scrollTo({ top: element.scrollHeight });
    });
    observer.observe(element);
    observer.observe(element.firstElementChild!);
    return () => observer.disconnect();
  }, [empty]);

  function onScroll() {
    const { scrollTop, scrollHeight, clientHeight } = scroller.current!;
    // Only moving up means leaving. New text can also put the end out of reach for a moment.
    if (scrollHeight - scrollTop - clientHeight < FOLLOW_DISTANCE_PX) following.current = true;
    else if (scrollTop < lastScrollTop.current) following.current = false;
    lastScrollTop.current = scrollTop;
  }

  // The button that was pressed disappears, so the focus needs somewhere to go.
  function andFocus(action: () => void) {
    following.current = true;
    action();
    input.current?.focus();
  }

  const status = turns.at(-1)?.status;
  const open = openApproval(turns.at(-1));

  function showApproval() {
    // The card and not a button in it, so that a key pressed by habit decides nothing.
    const card = document.getElementById(`approval-${open?.id}`);
    card?.focus({ preventScroll: true });
    card?.scrollIntoView({ block: "nearest" });
  }

  return (
    <main className="chat">
      {/* Focusable, so that the keyboard can scroll it. */}
      <div
        className="chat-scroll"
        ref={scroller}
        onScroll={onScroll}
        tabIndex={empty ? undefined : 0}
        role="region"
        aria-label="Conversation"
      >
        {empty ? (
          <EmptyState
            disabled={!connected}
            onAsk={(question) => andFocus(() => chat.send(question))}
          />
        ) : (
          <div className="column turns">
            <h1 className="visually-hidden">Chat</h1>
            {turns.map((turn, index) => (
              <TurnView
                key={turn.id}
                turn={turn}
                onDecide={(id, approved) => andFocus(() => chat.decide(id, approved))}
                onRetry={
                  connected && index === turns.length - 1
                    ? () => andFocus(chat.retry)
                    : undefined
                }
              />
            ))}
          </div>
        )}
      </div>
      {/* Says how it is going, because reading out every streamed word would be noise. */}
      <p className="visually-hidden" role="status">
        {open && `Tuxly needs your decision about a change with ${open.request.risk} risk.`}
        {status === "answering" && !open && "Tuxly is answering…"}
        {status === "done" && "The answer is ready."}
        {status === "stopped" && "The answer was stopped."}
      </p>
      <div className="chat-footer">
        <div className="column">
          {brain.status === "down" && (
            <div className="notice" role="alert">
              <Icon name="warning" size={20} />
              <div>
                <h2>Tuxly isn’t running</h2>
                <p>{brain.message}</p>
                <button type="button" className="button-primary" onClick={onRestart}>
                  Start Again
                </button>
              </div>
            </div>
          )}
          <Composer
            ref={input}
            answering={answering}
            connected={connected}
            onSend={(question) => andFocus(() => chat.send(question))}
            onStop={() => andFocus(chat.stop)}
          />
          <div className="hints">
            {open ? (
              <button type="button" className="button-link" onClick={showApproval}>
                Tuxly is waiting for your decision
              </button>
            ) : (
              <span>Tuxly asks you before it changes anything.</span>
            )}
            <span>Enter to send · Shift+Enter for a new line</span>
          </div>
        </div>
      </div>
    </main>
  );
}
