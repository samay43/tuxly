import { Icon } from "./Icon";

export function Sidebar({ onNewChat }: { onNewChat: () => void }) {
  return (
    <aside className="side side-left" aria-label="Chats">
      <button type="button" className="new-chat" onClick={onNewChat}>
        <Icon name="plus" size={15} />
        New Chat
      </button>
      <p className="side-note">Chats aren’t saved yet.</p>
      <p className="side-note">
        Tuxly doesn’t remember earlier questions either, so put all the details in each one.
      </p>
    </aside>
  );
}
