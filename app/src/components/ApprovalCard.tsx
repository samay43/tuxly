import { type ReactNode, useEffect, useId, useState } from "react";
import type { ApprovalRequest, ChangeRequest } from "../brain";
import type { Approval, ApprovalStatus } from "../chat";
import { capitalize, formatWait, revealHidden } from "../format";
import { riskOf } from "../plan";
import { Icon } from "./Icon";
import { Command, Details, Fact, Output } from "./PlainText";
import { PlanOutcome, PlanProgressList, PlanProposal } from "./PlanBody";

/** A click meant for whatever was here a moment ago, such as the last card, must not approve. */
const ARMING_MS = 700;

const RISKS = { low: "Low risk", medium: "Medium risk", high: "High risk" } as const;

/** `partial` is only for plans, which have their own texts once they run. */
type Decided = Exclude<ApprovalStatus, "waiting" | "partial">;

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
  lost: { icon: "warning", text: "It isn’t known what came of this, because it wasn’t saved." },
};

/** For a request that changes nothing. The others are the same. */
const READING_OUTCOMES: Partial<Record<Decided, string>> = {
  making: "Approved. Reading…",
  done: "Approved. It was read, and nothing was changed.",
  unknown: "Approved, but cut off, so there is no result.",
  denied: "Denied. Nothing was read.",
  expired: "Expired without an answer. Nothing was read.",
  stopped: "The answer ended before you decided. Nothing was read.",
  lost: "It isn’t known whether this was read, because it wasn’t saved.",
};

interface OutcomeProps {
  approval: Approval;
  needsRoot: boolean;
  onlyReads: boolean;
}

function Outcome({ approval, needsRoot, onlyReads }: OutcomeProps) {
  const { status, result } = approval;
  if (status === "waiting" || status === "partial") return null;
  const { icon } = OUTCOMES[status];
  const text = (onlyReads && READING_OUTCOMES[status]) || OUTCOMES[status].text;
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
      {status === "unknown" && !onlyReads && (
        <p className="approval-note">
          A change can’t be undone halfway, so it may still finish on its own. Check before you try
          again.
          {needsRoot && " If the system is still asking for your password, cancel that to prevent it."}
        </p>
      )}
      {status === "unknown" && onlyReads && needsRoot && (
        <p className="approval-note">
          If the system is still asking for your password, you can cancel that.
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

function ChangeBody({ change, decided }: { change: ChangeRequest; decided: boolean }) {
  return (
    <>
      <Command text={change.command} />
      <dl className="approval-facts">
        <Fact label="What it does" text={change.explanation} />
        {change.reason && <Fact label="Reason from the model" text={change.reason} />}
        {change.undo && <Fact label="To undo it" text={capitalize(change.undo)} />}
      </dl>
      {change.details && <Details text={change.details} folded={decided} />}
    </>
  );
}

/** Which plan this change belongs to, and what is not as the plan showed it. */
function PlaceInPlan({ step, goal }: { step: NonNullable<ChangeRequest["step"]>; goal: string }) {
  return (
    <>
      <dl className="approval-facts">
        <Fact label="Part of the plan with this goal from the model" text={goal} />
      </dl>
      {step.difference && (
        <p className="approval-difference">
          <Icon name="warning" size={16} />
          <span>{revealHidden(step.difference)}</span>
        </p>
      )}
    </>
  );
}

function titleOf(request: ApprovalRequest, waiting: boolean): string {
  if (request.kind === "plan") {
    const count = `${request.steps.length} steps`;
    return waiting ? `Tuxly proposes a plan with ${count}` : `Plan with ${count}`;
  }
  const high = request.risk === "high";
  if (request.step) {
    const place = `Step ${request.step.number} of ${request.step.total} of the plan`;
    return waiting && high ? `Careful: ${place} is risky` : place;
  }
  if (request.only_reads) return waiting ? "Tuxly wants to read something" : "A look at your system";
  if (!waiting) return "Change to your system";
  return high ? "Careful: this change is risky" : "Tuxly wants to make a change";
}

function riskText(request: ApprovalRequest): string {
  if (request.kind === "change") return RISKS[request.risk];
  const known = request.steps.every(({ risk }) => risk !== null);
  return `Highest ${known ? "" : "known "}risk: ${riskOf(request)}`;
}

interface ApprovalCardProps {
  approval: Approval;
  /** For a step of a plan: the goal of that plan. */
  goal?: string;
  onDecide: (approved: boolean) => void;
}

/** Asks about one request, and then stays in the chat as a record of what came of it. */
export function ApprovalCard({ approval, goal, onDecide }: ApprovalCardProps) {
  const { request, status } = approval;
  const waiting = status === "waiting";
  const risk = riskOf(request);
  const high = risk === "high";
  const isPlan = request.kind === "plan";
  const needsRoot = request.kind === "change" && request.needs_root;
  const onlyReads = request.kind === "change" && request.only_reads;
  // A plan that was started has its own words for how it goes.
  const started = isPlan && ["making", "done", "partial"].includes(status);
  const showSteps = started || status === "lost";
  const titleId = useId();
  const [armed, setArmed] = useState(false);

  useEffect(() => {
    const timer = setTimeout(() => setArmed(true), ARMING_MS);
    return () => clearTimeout(timer);
  }, []);

  let body: ReactNode;
  switch (request.kind) {
    case "change":
      body = (
        <>
          {request.step && <PlaceInPlan step={request.step} goal={goal ?? ""} />}
          <ChangeBody change={request} decided={!waiting} />
        </>
      );
      break;
    case "plan":
      body = waiting ? (
        <PlanProposal plan={request} />
      ) : (
        <PlanProgressList plan={request} steps={showSteps ? approval.steps : undefined} />
      );
      break;
  }

  return (
    <section
      id={`approval-${approval.id}`}
      className={`approval approval-${risk}${waiting ? " approval-waiting" : ""}`}
      aria-labelledby={titleId}
      tabIndex={-1}
    >
      <div className="approval-header">
        <h2 id={titleId}>{titleOf(request, waiting)}</h2>
        <span className="approval-risk">
          {risk !== "low" && <Icon name="warning" size={14} strokeWidth={2.2} />}
          {riskText(request)}
        </span>
      </div>
      {body}
      {waiting && request.not_logged && (
        <p className="approval-difference">
          <Icon name="warning" size={16} />
          <span>This can’t be noted in the activity log. {revealHidden(request.not_logged)}.</span>
        </p>
      )}
      {waiting && high && (
        <p className="approval-warning">
          {isPlan
            ? "A step of this plan can break something or be hard to undo. Tuxly warns you again before that step."
            : "This can break something or be hard to undo. Only approve it if you understand what it does."}
        </p>
      )}
      {waiting && needsRoot && (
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
            {isPlan ? "Approve Plan" : high ? "Approve Anyway" : "Approve"}
          </button>
          <span className="approval-note">
            Without an answer in {formatWait(approval.timeoutS)}, nothing is {onlyReads ? "read" : "changed"}.
          </span>
        </div>
      )}
      {/* Always there, because a live region only announces what changes inside it. */}
      <div className="approval-result" aria-live="polite">
        {started ? (
          <PlanOutcome steps={approval.steps ?? []} />
        ) : (
          <Outcome approval={approval} needsRoot={needsRoot} onlyReads={onlyReads} />
        )}
        {approval.notLogged && (
          <p className="approval-note">
            How this ended is missing in the activity log. {revealHidden(approval.notLogged)}. That
            doesn’t change what was done, so don’t do it again because of this.
          </p>
        )}
      </div>
    </section>
  );
}
