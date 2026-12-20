import { commandOf, type ToolRun, type Turn } from "../chat";
import { capitalize, formatDuration } from "../format";
import { Icon } from "./Icon";
import { Markdown } from "./Markdown";

const TOOL_ICONS = {
  running: "spinner",
  done: "check",
  failed: "cross",
  stopped: "dash",
} as const;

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
            Running{" "}
            <code translate="no">{command}</code>
          </>
        ) : (
          capitalize(tool.label)
        )}
        {tool.status === "running" && "…"}
        {tool.status === "failed" && " — didn’t work"}
        {tool.status === "stopped" && " — stopped"}
      </span>
      {tool.durationMs !== undefined && (
        <span className="duration">{formatDuration(tool.durationMs)}</span>
      )}
    </li>
  );
}

interface TurnViewProps {
  turn: Turn;
  onRetry?: () => void;
}

export function TurnView({ turn, onRetry }: TurnViewProps) {
  const answering = turn.status === "answering";
  const toolRunning = turn.tools.some((tool) => tool.status === "running");
  return (
    <article className="turn">
      <p className="question">{turn.question}</p>
      {turn.tools.length > 0 && (
        <ul className="tools" aria-live="polite">
          {turn.tools.map((tool) => (
            <ToolLine key={tool.id} tool={tool} />
          ))}
        </ul>
      )}
      {turn.text && <Markdown text={turn.text} streaming={answering} />}
      {answering && !turn.text && !toolRunning && (
        <p className="tool tool-running">
          <Icon name="spinner" size={14} strokeWidth={2.5} className="spin" />
          Thinking…
        </p>
      )}
      {turn.status === "done" && turn.text.includes("```") && (
        <p className="fine-print">
          Tuxly doesn’t run fixes yet — copy the command and run it yourself.
        </p>
      )}
      {turn.status === "stopped" && <p className="fine-print">You stopped this answer.</p>}
      {turn.status === "failed" && (
        <div className="notice" role="alert">
          <Icon name="warning" size={20} />
          <div>
            <h2>Tuxly couldn’t answer</h2>
            <p>{turn.error}</p>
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
