import type { Mode } from "../brain";

const MODES: { mode: Mode; label: string; title: string }[] = [
  { mode: "beginner", label: "Beginner", title: "Plain explanations" },
  { mode: "expert", label: "Expert", title: "Exact commands and short explanations" },
];

interface ModeToggleProps {
  /** Null while it isn't known yet. */
  mode: Mode | null;
  onChoose: (mode: Mode) => void;
}

export function ModeToggle({ mode, onChoose }: ModeToggleProps) {
  return (
    <div className="toggle" role="group" aria-label="Explanation style">
      {MODES.map((choice) => (
        <button
          key={choice.mode}
          type="button"
          title={choice.title}
          aria-pressed={choice.mode === mode}
          disabled={mode === null}
          onClick={() => onChoose(choice.mode)}
        >
          {choice.label}
        </button>
      ))}
    </div>
  );
}
