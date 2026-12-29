import { Activity, useCallback, useState } from "react";
import { openApproval } from "./chat";
import { ActivityPanel } from "./components/ActivityPanel";
import { Chat } from "./components/Chat";
import { Guide } from "./components/Guide";
import { Header } from "./components/Header";
import { Launch } from "./components/Launch";
import { Sidebar } from "./components/Sidebar";
import { SystemPanel } from "./components/SystemPanel";
import { useBrain } from "./useBrain";
import { useChat } from "./useChat";

export function App() {
  const [launched, setLaunched] = useState(false);
  const { state, connection, restart } = useBrain();
  const chat = useChat(connection);
  // Changes with each new chat, which clears the draft and moves the focus to the question box.
  const [chatKey, setChatKey] = useState(0);
  const [reading, setReading] = useState(false);
  const finishLaunch = useCallback(() => setLaunched(true), []);

  if (!launched) return <Launch brain={state} onRetry={restart} onDone={finishLaunch} />;

  function newChat() {
    setReading(false);
    chat.clear();
    setChatKey((key) => key + 1);
  }

  return (
    <div className="app">
      <Header status={state.status}>
        <button type="button" className="guide-button" onClick={() => setReading(!reading)}>
          {reading ? "Back to Chat" : "Guide"}
        </button>
      </Header>
      <div className="panels">
        <Sidebar onNewChat={newChat} />
        {/* Hidden and not removed, so that a draft and the open page are still there later. */}
        <Activity mode={reading ? "hidden" : "visible"}>
          <Chat key={chatKey} chat={chat} brain={state} onRestart={restart} />
        </Activity>
        <Activity mode={reading ? "visible" : "hidden"}>
          <Guide waiting={openApproval(chat.turns.at(-1)) !== undefined} />
        </Activity>
        <aside className="side side-right" aria-label="System and activity">
          <SystemPanel connection={connection} />
          <ActivityPanel turns={chat.turns} />
        </aside>
      </div>
    </div>
  );
}
