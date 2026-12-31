import { useEffect, useId, useRef, useState } from "react";
import type { Notice } from "../brain";
import { Icon } from "./Icon";
import { Fact } from "./PlainText";

interface NoticeCardProps {
  notice: Notice;
  onConfirm: () => Promise<void>;
}

/** Tells the user something that they have to know before the first question, such as the cost. */
export function NoticeCard({ notice, onConfirm }: NoticeCardProps) {
  const id = useId();
  const card = useRef<HTMLElement>(null);
  const [state, setState] = useState<"open" | "confirming" | "failed">("open");

  // The card and not the button, so that it is read out, and a key pressed by habit confirms
  // nothing.
  useEffect(() => card.current!.focus({ preventScroll: true }), []);

  async function confirm() {
    if (state === "confirming") return;
    setState("confirming");
    try {
      await onConfirm();
    } catch {
      setState("failed");
    }
  }

  return (
    <section
      ref={card}
      // Looks and scrolls like a request for approval, which also waits for the user.
      className="approval approval-medium approval-waiting"
      aria-labelledby={`${id}-title`}
      aria-describedby={`${id}-facts`}
      tabIndex={-1}
    >
      <div className="approval-header">
        <h2 id={`${id}-title`}>{notice.title}</h2>
        <span className="approval-risk">
          <Icon name="warning" size={14} strokeWidth={2.2} />
          Before you start
        </span>
      </div>
      <dl id={`${id}-facts`} className="approval-facts">
        {notice.facts.map(({ label, text }) => (
          <Fact key={label} label={label} text={text} />
        ))}
      </dl>
      <div className="approval-actions">
        <button type="button" className="button-approve" onClick={() => void confirm()}>
          I Understand
        </button>
        <span className="approval-note">Nothing is sent before that.</span>
      </div>
      {/* Always there, because a live region only announces what changes inside it. */}
      <div className="approval-result" aria-live="polite">
        {state === "failed" && (
          <p className="approval-note">Tuxly’s background service didn’t answer. Try again.</p>
        )}
      </div>
    </section>
  );
}
