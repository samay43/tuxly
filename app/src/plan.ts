/** Follows the steps of a plan on screen, built only from the brain's events. */

import type { ApprovalRequest, PlanProgress, PlanRequest } from "./brain";

/**
 * - `waiting`: a later step, while the plan goes on
 * - `preparing`, `asking`, `making`, `checking`: what the current step is doing
 * - `done`: made, and the check found what it should have led to
 * - `unconfirmed`: made, but not found by the check, or never checked
 * - `failed`: the tool reported a problem, so a part of it may be done
 * - `denied`: no, or no answer in time
 * - `unknown`: it was cut off, so it may or may not have been made
 * - `not_run`: the plan ended before it
 */
export type StepStatus =
  | "waiting"
  | "preparing"
  | "asking"
  | "making"
  | "checking"
  | "done"
  | "unconfirmed"
  | "failed"
  | "denied"
  | "unknown"
  | "not_run";

export interface StepRun {
  status: StepStatus;
  /** What the check found, or what went wrong. */
  message: string;
  /** How to undo what the step did, as a whole sentence. Empty if it did nothing. */
  undo: string;
}

/** Statuses after which the brain says nothing more about a step. */
const ENDED: ReadonlySet<StepStatus> = new Set([
  "done",
  "unconfirmed",
  "failed",
  "denied",
  "unknown",
  "not_run",
]);

export function newSteps(plan: PlanRequest): StepRun[] {
  return plan.steps.map(() => ({ status: "waiting", message: "", undo: "" }));
}

export function setStep(steps: StepRun[], number: number, update: Partial<StepRun>): StepRun[] {
  return steps.map((step, index) => (index === number - 1 ? { ...step, ...update } : step));
}

/** The first step that ends without being done ends the plan. */
export function stoppedAt(steps: StepRun[]): number | null {
  const index = steps.findIndex(({ status }) => ENDED.has(status) && status !== "done");
  return index < 0 ? null : index + 1;
}

export function allDone(steps: StepRun[]): boolean {
  return steps.every(({ status }) => status === "done");
}

const PROGRESS = {
  running: "preparing",
  done: "done",
  unconfirmed: "unconfirmed",
  failed: "failed",
  declined: "denied",
} as const satisfies Record<PlanProgress["status"], StepStatus>;

export function applyProgress(steps: StepRun[], event: PlanProgress): StepRun[] {
  const { number, message, undo } = event;
  const updated = setStep(steps, number, { status: PROGRESS[event.status], message, undo });
  return stoppedAt(updated) === null ? updated : skipRest(updated);
}

function skipRest(steps: StepRun[]): StepRun[] {
  return steps.map((step) => (step.status === "waiting" ? { ...step, status: "not_run" } : step));
}

/**
 * What is left of the steps when the answer ends before the plan does. `made` says for a step
 * whether its change was made, as far as its own card knows.
 */
export function cutOffSteps(
  plan: PlanRequest,
  steps: StepRun[],
  made: (number: number) => "yes" | "no" | "failed" | "unknown",
): StepRun[] {
  return steps.map((step, index) => {
    if (ENDED.has(step.status) && step.status !== "unknown") return step;
    // The brain can't say any more what is different, so this is what was known beforehand.
    const undo = `To undo it, if needed: ${plan.steps[index]!.undo}.`;
    switch (made(index + 1)) {
      case "yes":
        return {
          status: "unconfirmed",
          message: "The answer ended before Tuxly could check this step.",
          undo,
        };
      case "failed":
        return { ...step, status: "failed", undo };
      case "unknown":
        return { ...step, status: "unknown", undo };
      case "no":
        return { ...step, status: "not_run" };
    }
  });
}

const ORDER = { low: 0, medium: 1, high: 2 } as const;

/** For a plan, the highest risk of its steps, as far as it is known. */
export function riskOf(request: ApprovalRequest): "low" | "medium" | "high" {
  if (request.kind === "change") return request.risk;
  return request.steps.reduce<"low" | "medium" | "high">(
    (highest, { risk }) => (risk && ORDER[risk] > ORDER[highest] ? risk : highest),
    "low",
  );
}
