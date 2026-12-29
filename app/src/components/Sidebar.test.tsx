import { renderToStaticMarkup } from "react-dom/server";
import { expect, test } from "vitest";
import type { ChatSummary } from "../brain";
import { Sidebar } from "./Sidebar";

const CHAT: ChatSummary = {
  id: "a",
  title: "Is <b>sound</b> broken?",
  updated_at: new Date().toISOString(),
};

function render(chats: ChatSummary[] | null, problem: string | null = null) {
  return renderToStaticMarkup(
    <Sidebar
      chats={chats}
      problem={problem}
      current="a"
      answering={false}
      connected
      onNewChat={() => {}}
      onOpen={() => {}}
      onDelete={async () => {}}
    />,
  );
}

test("saved chats are listed as plain text, and the open one is marked", () => {
  const html = render([CHAT, { ...CHAT, id: "b", title: "Other" }]);
  expect(html).toContain("Is &lt;b&gt;sound&lt;/b&gt; broken?</button>");
  expect(html.match(/aria-current="true"/g)).toHaveLength(1);
  expect(html).toContain("Delete the chat “Other”");
  expect(html).toContain("Saved Chats (2)");
  expect(html).not.toContain("No chats yet");
});

test("no chats, not read yet and a problem are three different things", () => {
  expect(render([])).toContain("No chats yet");
  expect(render(null)).not.toContain("No chats yet");
  const broken = render([], "The file is damaged.");
  expect(broken).toContain("The file is damaged.");
  expect(broken).not.toContain("No chats yet");
});
