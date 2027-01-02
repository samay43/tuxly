import { useEffect, useState } from "react";
import type { BrainState } from "../useBrain";
import { BrainDetails } from "./BrainDetails";
import { Icon } from "./Icon";

/** Long enough for the mark and the name to appear, so that a fast start doesn't flash. */
const MINIMUM_MS = 1400;

interface LaunchProps {
  brain: BrainState;
  onRetry: () => void;
  onDone: () => void;
}

export function Launch({ brain, onRetry, onDone }: LaunchProps) {
  const [played, setPlayed] = useState(false);

  useEffect(() => {
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const timer = setTimeout(() => setPlayed(true), reduced ? 0 : MINIMUM_MS);
    return () => clearTimeout(timer);
  }, []);

  useEffect(() => {
    if (played && brain.status === "connected") onDone();
  }, [played, brain.status, onDone]);

  return (
    <main className="launch">
      <div className="launch-mark" aria-hidden="true">
        <svg
          className="launch-chevron"
          width="34"
          height="34"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.4"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <polyline points="6 18 12 12 6 6" />
        </svg>
        <span className="launch-line" />
      </div>
      <div className="launch-words">
        <h1 translate="no">Tuxly</h1>
        <p>Understands your Linux system and explains what’s going on.</p>
      </div>
      {brain.status === "down" ? (
        <div className="notice launch-error" role="alert">
          <Icon name="warning" size={20} />
          <div>
            <h2>Tuxly couldn’t start</h2>
            <p>{brain.message}</p>
            <BrainDetails text={brain.details} />
            <button type="button" className="button-primary" onClick={onRetry}>
              Try Again
            </button>
          </div>
        </div>
      ) : (
        <div className="launch-progress" role="status">
          <div className="launch-track">
            <div className="launch-bar" />
          </div>
          <span>Starting Tuxly…</span>
        </div>
      )}
    </main>
  );
}
