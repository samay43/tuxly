import { Activity, useCallback, useEffect, useState } from "react";
import type { LoggedAction } from "./brain";
import { revisionOf } from "./changes";
import { openApproval } from "./chat";
import { ActivityPanel } from "./components/ActivityPanel";
import { ChangesPanel } from "./components/ChangesPanel";
import { Chat } from "./components/Chat";
import { Guide } from "./components/Guide";
import { Header } from "./components/Header";
import { Launch } from "./components/Launch";
import { ModeToggle } from "./components/ModeToggle";
import { Sidebar } from "./components/Sidebar";
import { SystemPanel } from "./components/SystemPanel";
import { messageOf } from "./settings";
import { useBrain } from "./useBrain";
import { useChat } from "./useChat";
import { useHistory } from "./useHistory";
import { useNotice } from "./useNotice";
import { useSettings } from "./useSettings";

export function App() {
  const [launched, setLaunched] = useState(false);
  const { state, connection, restart } = useBrain();
  const settings = useSettings(connection);
  const chat = useChat(connection, settings.mode);
  const last = chat.turns.at(-1);
  const history = useHistory(connection, `${last?.id} ${last?.saved} ${last?.status}`);
  // The model can save the mode too, when the user asks for it in a question.
  const { refresh } = settings;
  useEffect(refresh, [refresh, last?.status]);
  // What went wrong when a chat was opened or deleted.
  const [problem, setProblem] = useState<string | null>(null);
  // Changes with each other chat, which clears the draft and moves the focus to the question box.
  const [chatKey, setChatKey] = useState(0);
  const [reading, setReading] = useState(false);
  const finishLaunch = useCallback(() => setLaunched(true), []);
  const failed = chat.turns.findLast(({ status }) => status === "failed")?.id;
  const notice = useNotice(connection, failed);

  if (!launched) return <Launch brain={state} onRetry={restart} onDone={finishLaunch} />;

  function newChat() {
    setReading(false);
    setProblem(null);
    chat.clear();
    setChatKey((key) => key + 1);
  }

  async function openChat(id: string) {
    // It's there already, maybe behind the guide. Loading it would cut off a running answer.
    if (id === chat.id) {
      setReading(false);
      return;
    }
    setProblem(null);
    try {
      if (!(await chat.open(id))) return;
      setReading(false);
      setChatKey((key) => key + 1);
    } catch (error) {
      setProblem(`The chat couldn’t be opened. ${messageOf(error)}`);
    }
  }

  async function deleteChat(id: string) {
    setProblem(null);
    try {
      const { result, cleared } = await chat.remove(id, () => history.remove(id));
      if (cleared) setChatKey((key) => key + 1);
      // Only if there is one, because something else can have gone wrong during the wait.
      if (result) setProblem(result);
    } catch (error) {
      setProblem(`The chat couldn’t be deleted. ${messageOf(error)}`);
    }
  }

  function undo(action: LoggedAction) {
    // The card that asks about it is in the chat.
    setReading(false);
    chat.undo(action);
  }

  return (
    <div className="app">
      <Header status={state.status}>
        <button type="button" className="guide-button" onClick={() => setReading(!reading)}>
          {reading ? "Back to Chat" : "Guide"}
        </button>
        <ModeToggle mode={settings.mode} onChoose={settings.chooseMode} />
      </Header>
      <div className="panels">
        <Sidebar
          chats={history.chats}
          problem={problem ?? settings.problem ?? history.problem}
          current={chat.id}
          answering={chat.answering}
          connected={connection !== null}
          onNewChat={newChat}
          onOpen={(id) => void openChat(id)}
          onDelete={(id) => void deleteChat(id)}
        />
        {/* Hidden and not removed, so that a draft and the open page are still there later. */}
        <Activity mode={reading ? "hidden" : "visible"}>
          <Chat key={chatKey} chat={chat} brain={state} notice={notice} onRestart={restart} />
        </Activity>
        <Activity mode={reading ? "visible" : "hidden"}>
          <Guide waiting={openApproval(chat.turns.at(-1)) !== undefined} />
        </Activity>
        <aside className="side side-right" aria-label="System and activity">
          <SystemPanel connection={connection} />
          <ActivityPanel turns={chat.turns} />
          <ChangesPanel
            connection={connection}
            revision={revisionOf(chat.turns)}
            answering={chat.answering}
            onUndo={undo}
          />
        </aside>
      </div>
    </div>
  );
}
