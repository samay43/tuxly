import { type ReactNode, useEffect, useId, useRef, useState } from "react";
import type { ChangeRequest } from "../brain";
import type { Approval, ApprovalStatus } from "../chat";
import { countLines, formatWait, revealHidden } from "../format";
import { Icon } from "./Icon";

/** A click meant for whatever was here a moment ago, such as the last card, must not approve. */
const ARMING_MS = 700;

const RISKS = { low: "Low risk", medium: "Medium risk", high: "High risk" } as const;

type Decided = Exclude<ApprovalStatus, "waiting">;

const OUTCOMES: Record<Decided, { icon: "spinner" | "check" | "cross" | "dash" | "warning"; text: string }> = {
  approving: { icon: "spinner", text: "Approving…" },
  denying: { icon: "spinner", text: "Denying…" },
  making: { icon: "spinner", text: "Approved. Making the change…" },
  done: { icon: "check", text: "Approved. The change was made." },
  failed: { icon: "cross", text: "Approved, but it didn’t work." },
  unknown: { icon: "warning", text: "Approved, but cut off. The change may or may not have been made." },
  denied: { icon: "dash", text: "Denied. Nothing was changed." },
  expired: { icon: "dash", text: "Expired without an answer. Nothing was changed." },
  stopped: { icon: "dash", text: "The answer ended before you decided. Nothing was changed." },
};

function Outcome({ approval, needsRoot }: { approval: Approval; needsRoot: boolean }) {
  const { status, result } = approval;
  if (status === "waiting") return null;
  const { icon, text } = OUTCOMES[status];
  return (
    <>
      <p className={`approval-outcome approval-outcome-${status}`}>
        <Icon
          name={icon}
          size={16}
          strokeWidth={2.5}
          className={icon === "spinner" ? "spin" : undefined}
        />
        {text}
      </p>
      {status === "making" && needsRoot && (
        <p className="approval-note">
          If the system asks for your password, type it there. Tuxly never sees it.
        </p>
      )}
      {status === "unknown" && (
        <p className="approval-note">
          A change can’t be undone halfway, so it may still finish on its own. Check before you try
          again.
          {needsRoot && " If the system is still asking for your password, cancel that to prevent it."}
        </p>
      )}
      {result && status === "failed" && <Output label="What went wrong" text={result} />}
      {result && status === "done" && (
        <details>
          <summary>Result</summary>
          <Output label="Result" text={result} />
        </details>
      )}
    </>
  );
}

/** One by one, so that the rest of a long line is indented and isn't taken for a new line. */
function Lines({ text }: { text: string }) {
  return revealHidden(text)
    .replace(/\n$/, "")
    .split("\n")
    .map((line, index) => (
      <span key={index} className="approval-line">
        {/* An empty one would have no height. */}
        {line || "\n"}
      </span>
    ));
}

/** Always plain text. Focusable, so that the keyboard can scroll it. */
function Output({ label, text }: { label: string; text: string }) {
  const box = useRef<HTMLPreElement>(null);
  const [scrolls, setScrolls] = useState(false);
  const [atEnd, setAtEnd] = useState(false);

  // Many desktops hide the scroll bar, so the end of a long text could go unnoticed.
  function look() {
    const { scrollTop, scrollHeight, clientHeight } = box.current!;
    setScrolls(scrollHeight - clientHeight > 4);
    setAtEnd(scrollHeight - scrollTop - clientHeight <= 4);
  }

  useEffect(() => {
    const observer = new ResizeObserver(look);
    observer.observe(box.current!);
    return () => observer.disconnect();
  }, [text]);

  return (
    <>
      <pre
        className="approval-details"
        ref={box}
        onScroll={look}
        tabIndex={0}
        role="region"
        aria-label={label}
      >
        <Lines text={text} />
      </pre>
      {scrolls && (
        // Keeps its place at the end of the text, so that the buttons don't move while scrolling.
        <p className={`approval-more${atEnd ? " approval-more-seen" : ""}`} aria-hidden="true">
          ↓ There is more. Scroll down in the box to see all of it.
        </p>
      )}
    </>
  );
}

function ChangeBody({ change, decided }: { change: ChangeRequest; decided: boolean }) {
  const heading = `What changes, ${countLines(change.details)}`;
  return (
    <>
      <pre className="approval-command" translate="no">
        <code>
          <Lines text={change.command} />
        </code>
      </pre>
      <dl className="approval-facts">
        <div>
          <dt>What it does</dt>
          <dd>{revealHidden(change.explanation)}</dd>
        </div>
        {change.reason && (
          <div>
            <dt>Reason from the model</dt>
            <dd>{revealHidden(change.reason)}</dd>
          </div>
        )}
      </dl>
      {change.details &&
        (decided ? (
          <details>
            <summary>{heading}</summary>
            <Output label={heading} text={change.details} />
          </details>
        ) : (
          <div>
            <h3>{heading}</h3>
            <Output label={heading} text={change.details} />
          </div>
        ))}
    </>
  );
}

interface ApprovalCardProps {
  approval: Approval;
  onDecide: (approved: boolean) => void;
}

/** Asks about one request, and then stays in the chat as a record of what came of it. */
export function ApprovalCard({ approval, onDecide }: ApprovalCardProps) {
  const { request, status } = approval;
  const waiting = status === "waiting";
  const high = request.risk === "high";
  const titleId = useId();
  const [armed, setArmed] = useState(false);

  useEffect(() => {
    const timer = setTimeout(() => setArmed(true), ARMING_MS);
    return () => clearTimeout(timer);
  }, []);

  let title: string = "Change to your system";
  if (waiting) title = high ? "Careful: this change is risky" : "Tuxly wants to make a change";

  let body: ReactNode;
  switch (request.kind) {
    case "change":
      body = <ChangeBody change={request} decided={!waiting} />;
      break;
  }

  return (
    <section
      id={`approval-${approval.id}`}
      className={`approval approval-${request.risk}${waiting ? " approval-waiting" : ""}`}
      aria-labelledby={titleId}
      tabIndex={-1}
    >
      <div className="approval-header">
        <h2 id={titleId}>{title}</h2>
        <span className="approval-risk">
          {request.risk !== "low" && <Icon name="warning" size={14} strokeWidth={2.2} />}
          {RISKS[request.risk]}
        </span>
      </div>
      {body}
      {waiting && high && (
        <p className="approval-warning">
          This can break something or be hard to undo. Only approve it if you understand what it
          does.
        </p>
      )}
      {waiting && request.needs_root && (
        <p className="approval-note">
          The system may ask for your password next. Tuxly never sees it.
        </p>
      )}
      {waiting && (
        <div className="approval-actions">
          <button type="button" className="button-deny" onClick={() => onDecide(false)}>
            Deny
          </button>
          <button
            type="button"
            className="button-approve"
            disabled={!armed}
            onClick={() => onDecide(true)}
          >
            {high ? "Approve Anyway" : "Approve"}
          </button>
          <span className="approval-note">
            Without an answer in {formatWait(approval.timeoutS)}, nothing is changed.
          </span>
        </div>
      )}
      {/* Always there, because a live region only announces what changes inside it. */}
      <div className="approval-result" aria-live="polite">
        <Outcome approval={approval} needsRoot={request.needs_root} />
      </div>
    </section>
  );
}
