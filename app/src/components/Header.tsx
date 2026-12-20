import type { BrainState } from "../useBrain";
import { Icon } from "./Icon";

const STATUS_TEXT = {
  starting: "Starting…",
  connected: "Connected",
  down: "Not Running",
} satisfies Record<BrainState["status"], string>;

export function Header({ status }: { status: BrainState["status"] }) {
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
      <span className="status" role="status">
        <span className={`status-dot status-${status}`} />
        {STATUS_TEXT[status]}
      </span>
    </header>
  );
}
