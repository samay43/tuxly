import { renderToStaticMarkup } from "react-dom/server";
import { expect, test } from "vitest";
import type { Mode } from "../brain";
import { ModeToggle } from "./ModeToggle";

const render = (mode: Mode | null) =>
  renderToStaticMarkup(<ModeToggle mode={mode} onChoose={() => {}} />);

test("the chosen mode is marked", () => {
  expect(render("expert")).toMatch(/aria-pressed="false"[^>]*>Beginner.*aria-pressed="true"[^>]*>Expert/);
  expect(render("beginner")).toMatch(/aria-pressed="true"[^>]*>Beginner.*aria-pressed="false"/);
});

test("nothing is marked or can be chosen before the mode is known", () => {
  const html = render(null);
  expect(html).not.toContain('aria-pressed="true"');
  expect(html.match(/disabled=""/g)).toHaveLength(2);
});
