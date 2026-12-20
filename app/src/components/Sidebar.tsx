import { Icon } from "./Icon";

export function Sidebar({ onNewChat }: { onNewChat: () => void }) {
  return (
    <aside className="side side-left" aria-label="Chats">
      <button type="button" className="new-chat" onClick={onNewChat}>
        <Icon name="plus" size={15} />
        New Chat
      </button>
      <p className="side-note">
        Chats aren’t saved yet. Tuxly keeps short notes about past problems on this computer.
      </p>
    </aside>
  );
}
