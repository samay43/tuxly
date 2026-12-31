import { useEffect, useRef, useState } from "react";
import type { ChatSummary } from "../brain";
import { groupChats } from "../history";
import { ConfirmDialog } from "./ConfirmDialog";
import { Icon } from "./Icon";

interface SidebarProps {
  /** Null until they were read. */
  chats: ChatSummary[] | null;
  /** What went wrong with the saved chats. */
  problem: string | null;
  current: string;
  /** Is the current chat being answered? */
  answering: boolean;
  connected: boolean;
  onNewChat: () => void;
  onOpen: (id: string) => void;
  onDelete: (id: string) => void;
}

export function Sidebar(props: SidebarProps) {
  const { chats, problem, current, answering, connected } = props;
  const [deleting, setDeleting] = useState<ChatSummary | null>(null);
  // Only matters in small windows, where the list would push the chat out of sight.
  const [expanded, setExpanded] = useState(false);
  const newChat = useRef<HTMLButtonElement>(null);

  const deleted = useRef(false);

  // The button that was pressed goes away with the chat, so the focus needs somewhere to go.
  useEffect(() => {
    if (deleted.current && document.activeElement === document.body) newChat.current?.focus();
    deleted.current = false;
  }, [chats]);

  function confirmDelete(id: string) {
    setDeleting(null);
    deleted.current = true;
    props.onDelete(id);
  }

  return (
    <aside className="side side-left" aria-label="Chats">
      <div className="side-actions">
        <button
          ref={newChat}
          type="button"
          className="new-chat"
          onClick={() => {
            setExpanded(false);
            props.onNewChat();
          }}
        >
          <Icon name="plus" size={15} />
          New Chat
        </button>
        <button
          type="button"
          className="chats-toggle"
          aria-expanded={expanded}
          aria-controls="chats"
          onClick={() => setExpanded(!expanded)}
        >
          Saved Chats{chats && ` (${chats.length})`}
        </button>
      </div>
      <nav
        id="chats"
        className={`chats${expanded ? " chats-expanded" : ""}`}
        aria-label="Saved chats"
      >
        {groupChats(chats ?? [], new Date()).map(({ label, chats }) => (
          <section key={label} aria-label={label}>
            <h2>{label}</h2>
            <ul>
              {chats.map((chat) => (
                <li
                  key={chat.id}
                  className={`saved-chat${chat.id === current ? " saved-chat-current" : ""}`}
                >
                  <button
                    type="button"
                    className="saved-chat-open"
                    aria-current={chat.id === current || undefined}
                    title={chat.title}
                    disabled={!connected}
                    onClick={() => {
                      setExpanded(false);
                      if (chat.id !== current) props.onOpen(chat.id);
                    }}
                  >
                    {chat.title}
                  </button>
                  <button
                    type="button"
                    className="button-icon saved-chat-delete"
                    aria-label={`Delete the chat “${chat.title}”`}
                    disabled={!connected}
                    onClick={() => setDeleting(chat)}
                  >
                    <Icon name="trash" size={14} />
                  </button>
                </li>
              ))}
            </ul>
          </section>
        ))}
        {chats?.length === 0 && !problem && (
          <p className="side-note">
            No chats yet. They will show up here, and are saved only on this computer.
          </p>
        )}
      </nav>
      {/* Always there, because a live region only announces what changes inside it. */}
      <p className="side-problem" role="alert">
        {problem}
      </p>
      {deleting && (
        <ConfirmDialog
          title="Delete this chat?"
          confirm="Delete Chat"
          onConfirm={() => confirmDelete(deleting.id)}
          onClose={() => setDeleting(null)}
        >
          <p className="dialog-quote">{deleting.title}</p>
          <p>
            It is removed from this computer, and you can’t get it back. Changes that Tuxly made
            stay, and so do its notes about them.
          </p>
          {answering && deleting.id === current && (
            <p>Tuxly is still answering in this chat. Deleting it also stops the answer.</p>
          )}
        </ConfirmDialog>
      )}
    </aside>
  );
}
