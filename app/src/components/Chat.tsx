import { useCallback, useEffect, useRef } from "react";
import type { ApprovalRequest } from "../brain";
import { openApproval } from "../chat";
import type { BrainState } from "../useBrain";
import type { useChat } from "../useChat";
import type { useNotice } from "../useNotice";
import { useFollow } from "../useFollow";
import { Composer } from "./Composer";
import { EmptyState } from "./EmptyState";
import { Icon } from "./Icon";
import { NoticeCard } from "./NoticeCard";
import { TurnView } from "./TurnView";

function describe(request: ApprovalRequest): string {
  if (request.kind === "plan") return `a plan with ${request.steps.length} steps`;
  const { step, risk } = request;
  const what = step ? `step ${step.number} of ${step.total} of the plan` : "a change";
  return `${what} with ${risk} risk`;
}

interface ChatProps {
  chat: ReturnType<typeof useChat>;
  brain: BrainState;
  notice: ReturnType<typeof useNotice>;
  onRestart: () => void;
}

export function Chat({ chat, brain, notice: { notice, confirm }, onRestart }: ChatProps) {
  const { turns, answering } = chat;
  const last = turns.at(-1);
  // The brain itself refuses questions until the notice is confirmed. This only says so earlier.
  const ready = brain.status === "connected" && !notice;
  const scroller = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const empty = turns.length === 0 && !notice;
  const follow = useFollow(scroller, !empty);

  // For when the button that was pressed is gone or off, so that the focus needs somewhere to go.
  const showEnd = useCallback(() => {
    input.current?.focus({ preventScroll: true });
    scroller.current?.parentElement?.scrollIntoView({ block: "end" });
  }, []);

  // An undo starts in another panel, which is below the chat in small windows.
  const undoing = last?.undo && last.id;
  useEffect(() => {
    if (!undoing) return;
    follow.resume();
    showEnd();
  }, [undoing, follow, showEnd]);

  // The button that was pressed disappears, so the focus needs somewhere to go.
  function andFocus(action: () => void) {
    follow.resume();
    action();
    input.current?.focus();
  }

  const status = last?.status;
  const open = openApproval(last);

  function showApproval() {
    // The card and not a button in it, so that a key pressed by habit decides nothing.
    const card = document.getElementById(`approval-${open?.id}`);
    card?.focus({ preventScroll: true });
    card?.scrollIntoView({ block: "nearest" });
  }

  async function confirmNotice() {
    // In small windows the page is shorter without the card, and would be scrolled past the end of
    // the chat.
    if (await confirm()) showEnd();
  }

  return (
    <main className="chat">
      {/* Focusable, so that the keyboard can scroll it. */}
      <div
        className="chat-scroll"
        ref={scroller}
        tabIndex={empty ? undefined : 0}
        role="region"
        aria-label="Conversation"
      >
        {empty ? (
          <EmptyState
            disabled={!ready}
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
                  ready && index === turns.length - 1
                    ? () => andFocus(chat.retry)
                    : undefined
                }
              />
            ))}
            {notice && <NoticeCard key={notice.id} notice={notice} onConfirm={confirmNotice} />}
          </div>
        )}
      </div>
      {/* Says how it is going, because reading out every streamed word would be noise. */}
      <p className="visually-hidden" role="status">
        {open && `Tuxly needs your decision about ${describe(open.request)}.`}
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
            connected={ready}
            onSend={(question) => andFocus(() => chat.send(question))}
            onStop={() => andFocus(chat.stop)}
          />
          <div className="hints">
            {open ? (
              <button type="button" className="button-link" onClick={showApproval}>
                Tuxly is waiting for your decision
              </button>
            ) : (
              <span>
                {notice
                  ? "Read and confirm the message above to ask a question."
                  : "Tuxly asks you before it changes anything."}
              </span>
            )}
            <span>Enter to send · Shift+Enter for a new line</span>
          </div>
        </div>
      </div>
    </main>
  );
}
