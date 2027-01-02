import { useEffect, useId, useRef, useState } from "react";
import type { Mode, ModelChoice } from "../brain";
import { ConfirmDialog } from "./ConfirmDialog";
import "../settings.css";

interface Option<Value> {
  value: Value;
  label: string;
  text: string;
  /** The feature behind it doesn't exist yet. */
  unavailable?: boolean;
}

const MODES: Option<Mode>[] = [
  {
    value: "beginner",
    label: "Beginner",
    text: "Explains in plain language what things mean.",
  },
  {
    value: "expert",
    label: "Expert",
    text: "Gives exact commands and short explanations.",
  },
];

const CONNECTIONS: Option<ModelChoice>[] = [
  {
    value: "automatic",
    label: "Automatic",
    text:
      "Your questions, the earlier messages of the chat, and what the checks and Tuxly’s notes " +
      "say are sent to Claude, an online model from Anthropic. Without internet, the offline " +
      "model answers, if it is set up on this computer.",
  },
  {
    value: "offline_only",
    label: "Offline Only",
    text:
      "A model on this computer always answers, with or without internet, and nothing is sent to " +
      "an online model. It has to be set up first: see “Offline use” in Tuxly’s documentation. " +
      "Looking up and installing software still uses the internet.",
  },
];

const PERMISSIONS: Option<string>[] = [
  {
    value: "read",
    label: "Only Read",
    text: "Tuxly looks at things and never changes any.",
    unavailable: true,
  },
  {
    value: "ask",
    label: "Ask Before Every Change",
    text: "You see exactly what would happen, and nothing changes without your yes.",
  },
  {
    value: "low_risk",
    label: "Allow Low-Risk Changes",
    text: "Tuxly makes changes with a low risk without asking.",
    unavailable: true,
  },
];

interface ChoiceProps<Value> {
  title: string;
  options: Option<Value>[];
  /** Null while it isn't known. */
  value: Value | null;
  disabled?: boolean;
  onChoose?: (value: Value) => void;
}

function Choice<Value extends string>(props: ChoiceProps<Value>) {
  const { title, options, value, disabled, onChoose } = props;
  const id = useId();
  return (
    <fieldset className="setting">
      <legend>{title}</legend>
      {options.map((option) => (
        <label key={option.value} className="setting-option">
          <input
            type="radio"
            name={id}
            checked={option.value === value}
            disabled={disabled || option.unavailable}
            aria-describedby={`${id}-${option.value}`}
            onChange={() => onChoose?.(option.value)}
          />
          <span>
            {option.label}
            {option.unavailable && <span className="setting-later">Not available yet</span>}
          </span>
          <span id={`${id}-${option.value}`} className="setting-text">
            {option.text}
          </span>
        </label>
      ))}
    </fieldset>
  );
}

const chats = (count: number) => `${count} saved ${count === 1 ? "chat" : "chats"}`;

interface ClearHistoryProps {
  /** How many chats are saved. Null if that isn't known. */
  count: number | null;
  connected: boolean;
  answering: boolean;
  onClear: () => Promise<void>;
}

function ClearHistory({ count, connected, answering, onClear }: ClearHistoryProps) {
  const [asking, setAsking] = useState(false);
  const [clearing, setClearing] = useState(false);
  const state = useRef<HTMLParagraphElement>(null);

  async function clear() {
    setAsking(false);
    setClearing(true);
    await onClear();
    setClearing(false);
    // The button was disabled meanwhile, so the focus needs somewhere to go.
    state.current?.focus();
  }

  return (
    <section className="setting" aria-labelledby="history">
      <h2 id="history">History</h2>
      <p ref={state} tabIndex={-1} role="status">
        {count === 0 && "There are no saved chats."}
        {!!count && `${chats(count)} on this computer.`}
        {!!count && answering && " You can clear the history when Tuxly has finished its answer."}
      </p>
      <p className="setting-text">
        Tuxly’s notes about earlier problems stay. You can delete them with{" "}
        <code>tuxly memory clear</code>. The log of its changes and the backups of files that it
        edited stay too. To delete those, close Tuxly and remove <code>activity.db</code> and{" "}
        <code>backups</code> in <code>~/.local/share/tuxly</code>.
      </p>
      <button
        type="button"
        className="button-plain"
        disabled={!connected || answering || clearing || !count}
        onClick={() => setAsking(true)}
      >
        Clear History…
      </button>
      {asking && count !== null && (
        <ConfirmDialog
          title={`Delete ${chats(count)}?`}
          confirm="Delete All"
          onConfirm={() => void clear()}
          onClose={() => setAsking(false)}
        >
          <p>
            This removes all saved chats from this computer, and you can’t get them back. Changes
            that Tuxly made stay.
          </p>
        </ConfirmDialog>
      )}
    </section>
  );
}

interface SettingsPageProps extends ClearHistoryProps {
  mode: Mode | null;
  onChooseMode: (mode: Mode) => void;
  connection: ModelChoice | null;
  onChooseConnection: (connection: ModelChoice) => void;
  /** What went wrong, or empty. */
  problem: string;
  /** True while Tuxly needs a decision in the chat, which is out of sight here. */
  waiting: boolean;
}

export function SettingsPage(props: SettingsPageProps) {
  const { mode, onChooseMode, connection, onChooseConnection, problem, waiting, ...history } =
    props;
  const disabled = !history.connected;
  const scroller = useRef<HTMLDivElement>(null);

  useEffect(() => {
    scroller.current?.focus({ preventScroll: true });
    scroller.current?.scrollIntoView({ block: "start" });
  }, []);

  return (
    <main className="chat">
      <p className="page-waiting" role="status">
        {waiting && "Tuxly is waiting for your decision in the chat."}
      </p>
      <div
        className="chat-scroll"
        ref={scroller}
        tabIndex={0}
        role="region"
        aria-labelledby="settings"
      >
        <div className="column settings">
          <h1 id="settings">Settings</h1>
          <Choice
            title="Explanations"
            options={MODES}
            value={mode}
            disabled={disabled}
            onChoose={onChooseMode}
          />
          <Choice
            title="Connection"
            options={CONNECTIONS}
            value={connection}
            disabled={disabled}
            onChoose={onChooseConnection}
          />
          <Choice title="Permissions" options={PERMISSIONS} value="ask" />
          <ClearHistory {...history} />
        </div>
      </div>
      <p className="page-problem" role="alert">
        {problem}
      </p>
    </main>
  );
}
