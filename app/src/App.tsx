import { Activity, useCallback, useEffect, useState } from "react";
import { revisionOf } from "./changes";
import { openApproval } from "./chat";
import { ActivityPanel } from "./components/ActivityPanel";
import { ChangesPanel } from "./components/ChangesPanel";
import { Chat } from "./components/Chat";
import { Guide } from "./components/Guide";
import { Header } from "./components/Header";
import { Launch } from "./components/Launch";
import { ModeToggle } from "./components/ModeToggle";
import { SettingsPage } from "./components/SettingsPage";
import { Sidebar } from "./components/Sidebar";
import { SystemPanel } from "./components/SystemPanel";
import { messageOf } from "./settings";
import { useBrain } from "./useBrain";
import { useChat } from "./useChat";
import { useHistory } from "./useHistory";
import { useModel } from "./useModel";
import { useNotice } from "./useNotice";
import { useSettings } from "./useSettings";

export function App() {
  const [launched, setLaunched] = useState(false);
  const { state, connection, restart } = useBrain();
  const settings = useSettings(connection);
  const { model, setModel } = useModel(connection, settings.connection);
  const chat = useChat(connection, settings.mode, setModel);
  const last = chat.turns.at(-1);
  const history = useHistory(connection, `${last?.id} ${last?.saved} ${last?.status}`);
  // The model can save the mode too, when the user asks for it in a question.
  const { refresh } = settings;
  useEffect(refresh, [refresh, last?.status]);
  // What went wrong when a chat was opened or deleted.
  const [problem, setProblem] = useState<string | null>(null);
  // Changes with each other chat, which clears the draft and moves the focus to the question box.
  const [chatKey, setChatKey] = useState(0);
  const [page, setPage] = useState<"chat" | "guide" | "settings">("chat");
  const finishLaunch = useCallback(() => setLaunched(true), []);
  const failed = chat.turns.findLast(({ status }) => status === "failed")?.id;
  const notice = useNotice(connection, failed);

  if (!launched) return <Launch brain={state} onRetry={restart} onDone={finishLaunch} />;

  function newChat() {
    setPage("chat");
    setProblem(null);
    chat.clear();
    setChatKey((key) => key + 1);
  }

  async function openChat(id: string) {
    // It's there already, maybe behind another page. Loading it would cut off a running answer.
    if (id === chat.id) {
      setPage("chat");
      return;
    }
    setProblem(null);
    try {
      if (!(await chat.open(id))) return;
      setPage("chat");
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

  async function clearHistory() {
    setProblem(null);
    try {
      const { deleted, problem } = await history.clear();
      if (chat.forget(deleted)) setChatKey((key) => key + 1);
      if (problem) setProblem(problem);
    } catch (error) {
      setProblem(`The history couldn’t be cleared. ${messageOf(error)}`);
    }
  }

  function pageButton(name: "guide" | "settings", label: string) {
    return (
      <button
        type="button"
        className="page-button"
        onClick={() => setPage(page === name ? "chat" : name)}
      >
        {page === name ? (
          <>
            <span className="wide-only">Back to </span>Chat
          </>
        ) : (
          label
        )}
      </button>
    );
  }

  const waiting = openApproval(last) !== undefined;

  return (
    <div className="app">
      <Header status={state.status} model={model}>
        {pageButton("guide", "Guide")}
        {pageButton("settings", "Settings")}
        <ModeToggle mode={settings.mode} onChoose={settings.chooseMode} />
      </Header>
      <div className="panels">
        <Sidebar
          chats={history.chats}
          // The settings page shows it too, and in a small window this is far away from there.
          problem={page === "settings" ? null : (problem ?? settings.problem ?? history.problem)}
          current={chat.id}
          answering={chat.answering}
          connected={connection !== null}
          onNewChat={newChat}
          onOpen={(id) => void openChat(id)}
          onDelete={(id) => void deleteChat(id)}
        />
        {/* Hidden and not removed, so that a draft and the open page are still there later. */}
        <Activity mode={page === "chat" ? "visible" : "hidden"}>
          <Chat key={chatKey} chat={chat} brain={state} notice={notice} onRestart={restart} />
        </Activity>
        <Activity mode={page === "guide" ? "visible" : "hidden"}>
          <Guide waiting={waiting} />
        </Activity>
        {page === "settings" && (
          <SettingsPage
            mode={settings.mode}
            onChooseMode={settings.chooseMode}
            connection={settings.connection}
            onChooseConnection={settings.chooseConnection}
            problem={[settings.problem, problem ?? history.problem].filter(Boolean).join(" ")}
            waiting={waiting}
            count={history.chats?.length ?? null}
            connected={connection !== null}
            answering={chat.answering}
            onClear={clearHistory}
          />
        )}
        <aside className="side side-right" aria-label="System and activity">
          <SystemPanel connection={connection} />
          <ActivityPanel turns={chat.turns} />
          <ChangesPanel connection={connection} revision={revisionOf(chat.turns)} />
        </aside>
      </div>
    </div>
  );
}
