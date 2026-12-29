/** Text on a card that the user decides about: never markup, and with nothing out of sight. */

import { useEffect, useRef, useState } from "react";
import { countLines, revealHidden } from "../format";

/** One by one, so that the rest of a long line is indented and isn't taken for a new line. */
export function Lines({ text }: { text: string }) {
  return revealHidden(text)
    .replace(/\n$/, "")
    .split("\n")
    .map((line, index) => (
      <span key={index} className="approval-line">
        {/* An empty one would have no height. */}
        {line || "\n"}
      </span>
    ));
}

/** Always plain text. Focusable, so that the keyboard can scroll it. */
export function Output({ label, text }: { label: string; text: string }) {
  const box = useRef<HTMLPreElement>(null);
  const [scrolls, setScrolls] = useState(false);
  const [atEnd, setAtEnd] = useState(false);

  // Many desktops hide the scroll bar, so the end of a long text could go unnoticed.
  function look() {
    const { scrollTop, scrollHeight, clientHeight } = box.current!;
    setScrolls(scrollHeight - clientHeight > 4);
    setAtEnd(scrollHeight - scrollTop - clientHeight <= 4);
  }

  useEffect(() => {
    const observer = new ResizeObserver(look);
    observer.observe(box.current!);
    return () => observer.disconnect();
  }, [text]);

  return (
    <>
      <pre
        className="approval-details"
        ref={box}
        onScroll={look}
        tabIndex={0}
        role="region"
        aria-label={label}
      >
        <Lines text={text} />
      </pre>
      {scrolls && (
        // Keeps its place at the end of the text, so that the buttons don't move while scrolling.
        <p className={`approval-more${atEnd ? " approval-more-seen" : ""}`} aria-hidden="true">
          ↓ There is more. Scroll down in the box to see all of it.
        </p>
      )}
    </>
  );
}

export function Command({ text }: { text: string }) {
  return (
    <pre className="approval-command" translate="no">
      <code>
        <Lines text={text} />
      </code>
    </pre>
  );
}

/** One line of a list of facts. */
export function Fact({ label, text }: { label: string; text: string }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>{revealHidden(text)}</dd>
    </div>
  );
}

/** What exactly changes. `folded` leaves only the heading, with the text one click away. */
export function Details({ text, folded }: { text: string; folded: boolean }) {
  const heading = `What changes, ${countLines(text)}`;
  return folded ? (
    <details>
      <summary>{heading}</summary>
      <Output label={heading} text={text} />
    </details>
  ) : (
    <div>
      <h3>{heading}</h3>
      <Output label={heading} text={text} />
    </div>
  );
}
