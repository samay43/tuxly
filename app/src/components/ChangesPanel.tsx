import { type FormEvent, useEffect, useId, useRef, useState } from "react";
import {
  type Connection,
  type ExportFolder,
  exportLog,
  fetchActivity,
  type LoggedAction,
} from "../brain";
import { isOpen, markOf, titleOf } from "../changes";
import { formatTime, revealHidden } from "../format";
import { Icon } from "./Icon";
import { Command, Fact, Output } from "./PlainText";
import "./changes.css";

/** The rest is one click away, so that the panel stays short. */
const SHOWN_AT_FIRST = 5;
/** The brain saves the end of a change a moment after the chat hears of it. */
const SETTLE_MS = 400;
const CHECK_AGAIN_MS = 5000;

interface UndoProps {
  /** Tuxly does one thing at a time, so nothing can be undone during an answer. */
  answering: boolean;
  onUndo: (action: LoggedAction) => void;
}

function Entry({ action, answering, onUndo }: { action: LoggedAction } & UndoProps) {
  const { icon, text, tone } = markOf(action);
  const time = action.asked_at && formatTime(action.asked_at);
  return (
    <li>
      <details className="change">
        <summary>
          <Icon
            name={icon}
            size={14}
            strokeWidth={2.5}
            className={`change-${tone}${icon === "spinner" ? " spin" : ""}`}
          />
          <span className="change-title" translate="no">
            {revealHidden(titleOf(action))}
          </span>
          <span className="change-note">
            {text}
            {time && action.step === null && ` · ${time}`}
          </span>
        </summary>
        <div className="change-body">
          <p>{action.summary}.</p>
          {action.command && <Command text={action.command} />}
          <dl className="approval-facts">
            {action.kind === "plan" && <Fact label="Goal from the model" text={action.goal} />}
            {action.explanation && <Fact label="What it does" text={action.explanation} />}
            {action.reason && <Fact label="Reason from the model" text={action.reason} />}
            {action.risk && (
              <Fact
                label="Risk"
                text={action.risk + (action.needs_root ? ", needed administrator rights" : "")}
              />
            )}
            {action.decided_at && <Fact label="Decided" text={formatTime(action.decided_at)} />}
            {action.ended_at && <Fact label="Ended" text={formatTime(action.ended_at)} />}
            {action.found && <Fact label="What the check found" text={action.found} />}
            {action.undo && !action.can_undo && <Fact label="Undo" text={action.undo} />}
            {action.old_version && <Fact label="Old version" text={action.old_version} />}
          </dl>
          {action.result && (
            <details>
              <summary>What the tool reported</summary>
              <Output label="What the tool reported" text={action.result} />
            </details>
          )}
          {action.can_undo && (
            <button
              type="button"
              className="change-button"
              disabled={answering}
              onClick={() => onUndo(action)}
            >
              Undo…
            </button>
          )}
          {action.can_undo && answering && (
            <p className="card-note">You can undo this once Tuxly has finished its answer.</p>
          )}
          {action.steps.length > 0 && (
            <ChangeList actions={action.steps} answering={answering} onUndo={onUndo} />
          )}
        </div>
      </details>
    </li>
  );
}

export function ChangeList({ actions, ...undo }: { actions: LoggedAction[] } & UndoProps) {
  return (
    <ol className="changes">
      {actions.map((action) => (
        <Entry key={action.id} action={action} {...undo} />
      ))}
    </ol>
  );
}

const FOLDERS: Record<ExportFolder, string> = {
  home: "Home folder",
  documents: "Documents",
  downloads: "Downloads",
};

function ExportForm({ connection }: { connection: Connection }) {
  const [folder, setFolder] = useState<ExportFolder>("home");
  const [writing, setWriting] = useState(false);
  const [result, setResult] = useState("");
  const shown = useRef<HTMLParagraphElement>(null);
  const id = useId();

  // In a narrow window, it would appear below what can be seen.
  useEffect(() => {
    if (result) shown.current?.scrollIntoView({ block: "nearest" });
  }, [result]);

  function submit(event: FormEvent) {
    event.preventDefault();
    if (writing) return;
    setWriting(true);
    setResult("");
    exportLog(connection, folder)
      .then(
        (path) => setResult(`Written to ${path}`),
        (error: Error) => setResult(error.message),
      )
      .finally(() => setWriting(false));
  }

  return (
    <details className="change-export">
      <summary>Export</summary>
      <form onSubmit={submit}>
        <label htmlFor={id}>New text file in</label>
        <select
          id={id}
          value={folder}
          onChange={(event) => {
            setFolder(event.target.value as ExportFolder);
            setResult("");
          }}
        >
          {Object.entries(FOLDERS).map(([value, name]) => (
            <option key={value} value={value}>
              {name}
            </option>
          ))}
        </select>
        <p className="card-note">
          It holds everything in the log. Passwords and keys that Tuxly recognises are hidden, but
          read it before you share it.
        </p>
        <button type="submit" className="change-button">
          Export
        </button>
        <p ref={shown} className="change-result" aria-live="polite">
          {revealHidden(result)}
        </p>
      </form>
    </details>
  );
}

interface ChangesPanelProps extends UndoProps {
  connection: Connection | null;
  /** Another value means that there may be something new. */
  revision: string;
}

/** The activity log: what Tuxly asked the user to approve, also in earlier chats. */
export function ChangesPanel({ connection, revision, ...undo }: ChangesPanelProps) {
  const [actions, setActions] = useState<LoggedAction[] | null>(null);
  const [problem, setProblem] = useState("");
  const [refreshes, setRefreshes] = useState(0);
  const [all, setAll] = useState(false);

  useEffect(() => {
    if (!connection) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;
    function load() {
      fetchActivity(connection!).then(
        (loaded) => {
          if (cancelled) return;
          setActions(loaded);
          setProblem("");
          if (loaded.some(isOpen)) timer = setTimeout(load, CHECK_AGAIN_MS);
        },
        (error: Error) => {
          if (!cancelled) setProblem(error.message);
        },
      );
    }
    timer = setTimeout(load, SETTLE_MS);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [connection, revision, refreshes]);

  const shown = all ? actions : actions?.slice(0, SHOWN_AT_FIRST);
  return (
    <section className="card" aria-labelledby="changes-title">
      <div className="card-header changes-header">
        <h2 id="changes-title">Changes</h2>
        <button
          type="button"
          className="button-icon"
          aria-label="Refresh changes"
          disabled={!connection}
          onClick={() => setRefreshes((count) => count + 1)}
        >
          <Icon name="refresh" size={14} />
        </button>
      </div>
      <p className="card-note">What Tuxly asked you to approve, also in earlier chats</p>
      {problem && (
        <p className="card-empty change-problem" role="alert">
          {revealHidden(problem)}
          {actions && " What you see here may be out of date."}
        </p>
      )}
      {shown && shown.length > 0 && <ChangeList actions={shown} {...undo} />}
      {actions && actions.length > SHOWN_AT_FIRST && (
        <button
          type="button"
          className="button-link change-more"
          aria-expanded={all}
          onClick={() => setAll(!all)}
        >
          {all ? "Show fewer" : `Show the last ${actions.length}`}
        </button>
      )}
      {actions?.length === 0 && (
        <p className="card-empty">Nothing yet. Tuxly asks you before it changes anything.</p>
      )}
      {!actions && !problem && <p className="card-empty">Loading…</p>}
      {connection && actions && actions.length > 0 && <ExportForm connection={connection} />}
    </section>
  );
}
