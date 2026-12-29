import type { PlannedStep, PlanRequest } from "../brain";
import { capitalize, revealHidden } from "../format";
import { stoppedAt, type StepRun, type StepStatus } from "../plan";
import { Icon } from "./Icon";
import { Command, Details, Fact } from "./PlainText";

/** Everything Tuxly knows about a step before it is made. */
function StepFacts({ step }: { step: PlannedStep }) {
  return (
    <>
      {step.command && <Command text={step.command} />}
      <dl className="approval-facts">
        <Fact label={step.command ? "What it does" : "Not known yet"} text={step.explanation} />
        {step.reason && <Fact label="Reason from the model" text={step.reason} />}
        {/* These can start with a name, such as that of a package, so they stay as they are. */}
        <Fact label="Checked afterwards" text={step.expected} />
        {step.unchecked && <Fact label="Not checked" text={step.unchecked} />}
        <Fact label="To undo it" text={capitalize(step.undo)} />
        {step.backup_first && (
          <Fact label="Backup" text="Made first. Without it, this step isn’t made." />
        )}
        {step.needs_root && (
          <Fact
            label="Password"
            text="The system may ask for it before this step. Tuxly never sees it."
          />
        )}
      </dl>
      {step.details && <Details text={step.details} folded />}
    </>
  );
}

function StepRisk({ step }: { step: PlannedStep }) {
  return (
    <span className={`step-risk step-risk-${step.risk ?? "unknown"}`}>
      {step.risk ? `${capitalize(step.risk)} risk` : "Risk not known yet"}
    </span>
  );
}

/** The whole plan, before the user has decided. */
export function PlanProposal({ plan }: { plan: PlanRequest }) {
  return (
    <>
      <dl className="approval-facts">
        <Fact label="Goal from the model" text={plan.goal} />
      </dl>
      <p className="approval-promise">
        Approving the plan changes nothing yet. Tuxly asks you again before every step, checks each
        one afterwards, and stops at the first that fails or that you deny.
      </p>
      <ol className="steps">
        {plan.steps.map((step, index) => (
          <li key={index} className="step">
            <div className="step-header">
              <h3>
                {index + 1}. {revealHidden(capitalize(step.action))}
              </h3>
              <StepRisk step={step} />
            </div>
            {step.waits_for !== null && (
              <p className="approval-note">
                Depends on step {step.waits_for}. Tuxly shows the command and the risk once that
                step is done, before it asks you.
              </p>
            )}
            <StepFacts step={step} />
          </li>
        ))}
      </ol>
    </>
  );
}

const STATES: Record<
  StepStatus,
  { icon: "spinner" | "check" | "cross" | "dash" | "warning"; text: string }
> = {
  waiting: { icon: "dash", text: "Waiting for its turn" },
  preparing: { icon: "spinner", text: "Getting ready…" },
  asking: { icon: "warning", text: "Waiting for your decision below" },
  making: { icon: "spinner", text: "Approved. Making the change…" },
  checking: { icon: "spinner", text: "Checking what is different now…" },
  done: { icon: "check", text: "Done and checked" },
  unconfirmed: { icon: "warning", text: "Done, but not confirmed" },
  failed: { icon: "cross", text: "Failed" },
  denied: { icon: "dash", text: "Not done, because you didn’t approve it" },
  unknown: { icon: "warning", text: "Cut off. It may or may not have been done" },
  not_run: { icon: "dash", text: "Not done" },
};

function StepLine({ step, run }: { step: PlannedStep; run?: StepRun }) {
  const state = run && STATES[run.status];
  return (
    <>
      <h3>{revealHidden(capitalize(step.action))}</h3>
      {state && (
        <p className={`step-state step-state-${run.status}`}>
          <Icon
            name={state.icon}
            size={14}
            strokeWidth={2.5}
            className={state.icon === "spinner" ? "spin" : undefined}
          />
          {state.text}
        </p>
      )}
      {run?.message && <p className="step-text">{revealHidden(run.message)}</p>}
      {run?.undo && (
        <p className="step-text">
          {/* Something else can have made the same change, such as the user. */}
          {(run.status === "failed" || run.status === "unknown") &&
            "A part of it may be done. Look first whether that is really from this step. "}
          {revealHidden(run.undo)}
        </p>
      )}
      <details>
        <summary>What was planned</summary>
        <div className="step-facts">
          <StepFacts step={step} />
        </div>
      </details>
    </>
  );
}

/** The steps after the decision. Without `steps`, the plan was never started. */
export function PlanProgressList({ plan, steps }: { plan: PlanRequest; steps?: StepRun[] }) {
  return (
    <>
      <dl className="approval-facts">
        <Fact label="Goal from the model" text={plan.goal} />
      </dl>
      <ol className="steps steps-running">
        {plan.steps.map((step, index) => (
          <li key={index} className="step">
            <span className="step-number">{index + 1}.</span>
            <div className="step-body">
              <StepLine step={step} run={steps?.[index]} />
            </div>
          </li>
        ))}
      </ol>
    </>
  );
}

/** How a plan that was started goes. In a live region, so it only says what is worth hearing. */
export function PlanOutcome({ steps }: { steps: StepRun[] }) {
  const done = steps.filter(({ status }) => status === "done").length;
  const last = stoppedAt(steps);
  const undo = steps.some((step) => step.undo.startsWith("To undo it"));
  let icon: "spinner" | "check" | "warning" = "spinner";
  let text = `Approved. ${done} of ${steps.length} steps are done and checked.`;
  if (done === steps.length) {
    icon = "check";
    text = `The plan is finished. All ${done} steps were done and checked.`;
  } else if (last !== null) {
    icon = "warning";
    text = `The plan stopped at step ${last} of ${steps.length}.`;
    if (last < steps.length) text += " No later step was done.";
  }
  const status = { spinner: "making", check: "done", warning: "unknown" }[icon];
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
      {icon !== "spinner" && (
        <p className="approval-note">
          {undo
            ? "To undo everything, start with the last step that was done."
            : "Nothing needs to be undone."}
        </p>
      )}
    </>
  );
}
