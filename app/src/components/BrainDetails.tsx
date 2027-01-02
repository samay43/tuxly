import { CodeBlock } from "./Markdown";

/** What the brain printed before it ended, to copy into a bug report. */
export function BrainDetails({ text }: { text?: string }) {
  if (!text) return null;
  return (
    <details className="notice-details">
      <summary>Details</summary>
      <CodeBlock>{text}</CodeBlock>
    </details>
  );
}
