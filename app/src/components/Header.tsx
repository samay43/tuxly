import type { ReactNode } from "react";
import type { BrainState } from "../useBrain";
import { Icon } from "./Icon";

const STATUS_TEXT = {
  starting: "Starting…",
  connected: "Connected",
  down: "Not Running",
} satisfies Record<BrainState["status"], string>;

interface HeaderProps {
  status: BrainState["status"];
  /** The controls on the right. */
  children: ReactNode;
}

export function Header({ status, children }: HeaderProps) {
  return (
    <header className="header">
      <div className="brand">
        <span className="mark">
          <Icon name="mark" size={16} />
        </span>
        <span className="brand-name" translate="no">
          Tuxly
        </span>
      </div>
      <div className="header-controls">
        <span className="status" role="status">
          <span className={`status-dot status-${status}`} />
          <span className={status === "connected" ? "status-text-wide" : undefined}>
            {STATUS_TEXT[status]}
          </span>
        </span>
        {children}
      </div>
    </header>
  );
}
