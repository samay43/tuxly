import type { ReactNode } from "react";
import type { Model } from "../brain";
import type { BrainState } from "../useBrain";
import { Icon } from "./Icon";

const STATUS_TEXT = {
  starting: "Starting…",
  connected: "Connected",
  down: "Not Running",
} satisfies Record<BrainState["status"], string>;

const MODELS = {
  online: { label: "Online", title: "The online model answers." },
  offline: {
    label: "Offline",
    title: "The model on this computer answers, because the online model can’t be reached.",
  },
  offline_only: {
    label: "Offline Only",
    title: "The model on this computer answers, as chosen in the settings.",
  },
} satisfies Record<Model, { label: string; title: string }>;

interface HeaderProps {
  status: BrainState["status"];
  /** Which model answers. Null while that isn't known. */
  model: Model | null;
  /** The controls on the right. */
  children: ReactNode;
}

export function Header({ status, model, children }: HeaderProps) {
  const answering = status === "connected" && model ? MODELS[model] : null;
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
        <span className="status" role="status" title={answering?.title}>
          <span className={`status-dot status-${answering ? model : status}`} />
          {answering?.label ?? STATUS_TEXT[status]}
        </span>
        {children}
      </div>
    </header>
  );
}
