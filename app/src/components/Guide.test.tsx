import { renderToStaticMarkup } from "react-dom/server";
import { expect, test } from "vitest";
import { PAGES } from "../guide";
import { Guide } from "./Guide";
import { Markdown } from "./Markdown";

test("the first page lists every other page as a link", () => {
  const html = renderToStaticMarkup(<Guide waiting={false} />);
  const links = [...html.matchAll(/<a role="link"[^>]*>([^<]*)/g)].map(([, text]) => text);
  expect(links).toEqual(PAGES.slice(1).map(({ title }) => title));
});

test("no link of the guide can load a page in Tuxly's own window", () => {
  expect(renderToStaticMarkup(<Guide waiting={false} />)).not.toContain("href");
});

test("the guide says when the chat needs a decision", () => {
  expect(renderToStaticMarkup(<Guide waiting />)).toContain("waiting for your decision");
  expect(renderToStaticMarkup(<Guide waiting={false} />)).not.toContain("waiting for your decision");
});

test("a link in an answer still shows its address and does nothing", () => {
  const html = renderToStaticMarkup(
    <Markdown text="See [this page](https://example.com/x)." streaming={false} />,
  );
  expect(html).toContain("this page (<code>https://example.com/x</code>)");
  expect(html).not.toContain("<a");
});
