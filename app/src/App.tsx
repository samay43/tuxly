import { useCallback, useState } from "react";
import { ActivityPanel } from "./components/ActivityPanel";
import { Chat } from "./components/Chat";
import { Header } from "./components/Header";
import { Launch } from "./components/Launch";
import { Sidebar } from "./components/Sidebar";
import { SystemPanel } from "./components/SystemPanel";
import { useBrain } from "./useBrain";
import { useChat } from "./useChat";
import { useNotice } from "./useNotice";

export function App() {
  const [launched, setLaunched] = useState(false);
  const { state, connection, restart } = useBrain();
  const chat = useChat(connection);
  // Changes with each new chat, which clears the draft and moves the focus to the question box.
  const [chatKey, setChatKey] = useState(0);
  const finishLaunch = useCallback(() => setLaunched(true), []);
  const failed = chat.turns.findLast(({ status }) => status === "failed")?.id;
  const notice = useNotice(connection, failed);

  if (!launched) return <Launch brain={state} onRetry={restart} onDone={finishLaunch} />;

  function newChat() {
    chat.clear();
    setChatKey((key) => key + 1);
  }

  return (
    <div className="app">
      <Header status={state.status} />
      <div className="panels">
        <Sidebar onNewChat={newChat} />
        <Chat key={chatKey} chat={chat} brain={state} notice={notice} onRestart={restart} />
        <aside className="side side-right" aria-label="System and activity">
          <SystemPanel connection={connection} />
          <ActivityPanel turns={chat.turns} />
        </aside>
      </div>
    </div>
  );
}
