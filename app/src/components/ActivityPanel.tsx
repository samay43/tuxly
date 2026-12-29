import { commandOf, type ToolRun, type Turn } from "../chat";
import { formatDuration } from "../format";

function result(tool: ToolRun): string {
  if (tool.status === "running") return "Running…";
  if (tool.status === "stopped") return "Stopped";
  if (tool.status === "skipped") return "Not done";
  if (tool.status === "partial") return "Stopped early";
  const duration = tool.durationMs === undefined ? "" : formatDuration(tool.durationMs);
  return tool.status === "failed" ? `Failed · ${duration}` : duration;
}

export function ActivityPanel({ turns }: { turns: Turn[] }) {
  const runs = turns.flatMap((turn) =>
    turn.tools.map((tool) => ({ key: `${turn.id} ${tool.id}`, tool })),
  );
  return (
    <section className="card" aria-labelledby="activity-title">
      <h2 id="activity-title">Activity</h2>
      <p className="card-note">Checks Tuxly ran in this chat</p>
      {runs.length > 0 ? (
        <ol className="activity">
          {runs.map(({ key, tool }) => {
            const name = commandOf(tool) ?? tool.name;
            return (
              <li key={key}>
                <span className="mono activity-name" title={name} translate="no">
                  {name}
                </span>
                <span className={`activity-result activity-${tool.status}`}>{result(tool)}</span>
              </li>
            );
          })}
        </ol>
      ) : (
        <p className="card-empty">
          {turns.length > 0
            ? "No checks so far."
            : "Nothing checked yet. Ask a question to get started."}
        </p>
      )}
    </section>
  );
}
