import { Icon } from "./Icon";

const EXAMPLES = [
  "Why is my Wi-Fi not working?",
  "What’s taking up my disk space?",
  "Are any services failing?",
  "Give me an overview of my system",
];

interface EmptyStateProps {
  disabled: boolean;
  onAsk: (question: string) => void;
}

export function EmptyState({ disabled, onAsk }: EmptyStateProps) {
  return (
    <div className="column empty">
      <div className="welcome">
        <span className="mark mark-large">
          <Icon name="mark" size={24} />
        </span>
        <h1>What’s going on with your system?</h1>
        <p>
          Tuxly checks your computer and explains what it finds in plain language. It never changes
          anything without asking you first.
        </p>
      </div>
      <div className="examples">
        {EXAMPLES.map((question) => (
          <button
            key={question}
            type="button"
            className="example"
            disabled={disabled}
            onClick={() => onAsk(question)}
          >
            {question}
          </button>
        ))}
      </div>
    </div>
  );
}
