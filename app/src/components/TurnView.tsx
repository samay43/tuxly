import {
  type Approval,
  commandOf,
  hasUnknownChange,
  openApproval,
  planOf,
  type ToolRun,
  type Turn,
} from "../chat";
import { capitalize, formatDuration } from "../format";
import { ApprovalCard } from "./ApprovalCard";
import { Icon } from "./Icon";
import { Markdown } from "./Markdown";

const TOOL_ICONS = {
  running: "spinner",
  done: "check",
  failed: "cross",
  skipped: "dash",
  partial: "warning",
  stopped: "dash",
} as const;

const ERROR_TITLES: Record<NonNullable<Turn["error"]>["kind"], string> = {
  offline: "Can’t reach the online model",
  login: "You need to log in first",
  key: "Your API key doesn’t work",
  internal: "Something went wrong in Tuxly",
  other: "Tuxly couldn’t answer",
  cut_off: "This answer isn’t complete",
};

function ToolLine({ tool }: { tool: ToolRun }) {
  const command = commandOf(tool);
  return (
    <li className={`tool tool-${tool.status}`}>
      <Icon
        name={TOOL_ICONS[tool.status]}
        size={14}
        strokeWidth={2.5}
        className={tool.status === "running" ? "spin" : undefined}
      />
      <span>
        {command ? (
          <>
            {tool.status === "done" ? "Ran" : "Running"}{" "}
            <code translate="no">{command}</code>
          </>
        ) : (
          capitalize(tool.label)
        )}
        {tool.status === "running" && "…"}
        {tool.status === "failed" && " — didn’t work"}
        {tool.status === "skipped" && " — not done"}
        {tool.status === "partial" && " — stopped early"}
        {tool.status === "stopped" && " — stopped"}
      </span>
      {tool.durationMs !== undefined && tool.status !== "skipped" && (
        <span className="duration">{formatDuration(tool.durationMs)}</span>
      )}
    </li>
  );
}

function goalOf(turn: Turn, approval: Approval): string | undefined {
  const plan = planOf(turn, approval)?.request;
  return plan?.kind === "plan" ? plan.goal : undefined;
}

interface TurnViewProps {
  turn: Turn;
  onDecide: (id: string, approved: boolean) => void;
  onRetry?: () => void;
}

export function TurnView({ turn, onDecide, onRetry }: TurnViewProps) {
  const answering = turn.status === "answering";
  const toolRunning = turn.tools.some((tool) => tool.status === "running");
  return (
    <article className="turn">
      <p className="question">{turn.question}</p>
      {turn.modelNote && (
        <p className="fine-print" role="status">
          {turn.modelNote}
        </p>
      )}
      {turn.tools.length > 0 && (
        <ul className="tools" aria-live="polite">
          {turn.tools.map((tool) => (
            <ToolLine key={tool.id} tool={tool} />
          ))}
        </ul>
      )}
      {turn.before && <Markdown text={turn.before} streaming={false} />}
      {turn.approvals.map((approval) => (
        <ApprovalCard
          key={approval.id}
          approval={approval}
          goal={goalOf(turn, approval)}
          onDecide={(approved) => onDecide(approval.id, approved)}
        />
      ))}
      {turn.text && <Markdown text={turn.text} streaming={answering} />}
      {answering && !turn.text && !toolRunning && !openApproval(turn) && (
        <p className="tool tool-running">
          <Icon name="spinner" size={14} strokeWidth={2.5} className="spin" />
          Thinking…
        </p>
      )}
      {turn.status === "done" && turn.text.includes("```") && (
        <p className="fine-print">
          Tuxly doesn’t run the commands in its answers. Copy the ones you want and run them in a
          terminal.
        </p>
      )}
      {turn.status === "stopped" && <p className="fine-print">You stopped this answer.</p>}
      {turn.notSaved && (
        <p className="fine-print" role="status">
          This answer isn’t saved, or only a part of it. {turn.notSaved}
        </p>
      )}
      {turn.status === "failed" && (
        <div className="notice" role="alert">
          <Icon name="warning" size={20} />
          <div>
            <h2>{ERROR_TITLES[turn.error?.kind ?? "other"]}</h2>
            <p>{turn.error?.message}</p>
            {hasUnknownChange(turn) && (
              <p>
                Before you try again, check whether the change above was made. Otherwise it could be
                made twice.
              </p>
            )}
            {onRetry && (
              <button type="button" className="button-primary" onClick={onRetry}>
                Try Again
              </button>
            )}
          </div>
        </div>
      )}
    </article>
  );
}
