import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, expect, test, vi } from "vitest";
import { confirmNotice, fetchNotice, type Notice } from "../brain";
import { NoticeCard } from "./NoticeCard";

const NOTICE: Notice = {
  id: "n/1",
  title: "Every answer is charged",
  facts: [
    { label: "Which model answers", text: "claude-opus-5-6 <b>online</b>" },
    { label: "What is sent", text: "Your questions." },
  ],
};
const CONNECTION = { host: "127.0.0.1", port: 1, token: "t" };

afterEach(() => vi.unstubAllGlobals());

test("everything from the brain is shown, as plain text", () => {
  const html = renderToStaticMarkup(<NoticeCard notice={NOTICE} onConfirm={async () => {}} />);
  for (const part of [NOTICE.title, "Which model answers", "Your questions.", "I Understand"]) {
    expect(html).toContain(part);
  }
  expect(html).toContain("&lt;b&gt;online");
});

test("a screen reader hears the title and all facts when the card gets the focus", () => {
  const html = renderToStaticMarkup(<NoticeCard notice={NOTICE} onConfirm={async () => {}} />);
  const [, title] = /aria-labelledby="([^"]+)"/.exec(html)!;
  const [, facts] = /aria-describedby="([^"]+)"/.exec(html)!;
  expect(html).toContain(`<h2 id="${title}">`);
  expect(html).toContain(`<dl id="${facts}"`);
  expect(html).toContain('tabindex="-1"');
});

test("confirming sends the ID of what was shown, and returns what is still open", async () => {
  const fetch = vi.fn(async () => Response.json({ notice: null }));
  vi.stubGlobal("fetch", fetch);
  expect(await fetchNotice(CONNECTION)).toBeNull();
  expect(await confirmNotice(CONNECTION, NOTICE.id)).toBeNull();
  const calls = fetch.mock.calls as unknown as [string, RequestInit][];
  expect(calls.map(([url, { method }]) => [method, url])).toEqual([
    ["GET", "http://127.0.0.1:1/notice"],
    ["POST", "http://127.0.0.1:1/notice/n%2F1"],
  ]);
  expect(calls[1]![1].headers).toEqual({ Authorization: "Bearer t" });
});
