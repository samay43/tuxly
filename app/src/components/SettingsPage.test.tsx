import type { ComponentProps } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, test } from "vitest";
import { SettingsPage } from "./SettingsPage";

function render(props: Partial<ComponentProps<typeof SettingsPage>> = {}) {
  return renderToStaticMarkup(
    <SettingsPage
      mode="expert"
      onChooseMode={() => {}}
      connection="automatic"
      onChooseConnection={() => {}}
      problem=""
      waiting={false}
      count={2}
      connected
      answering={false}
      onClear={async () => {}}
      {...props}
    />,
  );
}

/** The labels of the choices whose radio button has the attribute. */
const withAttribute = (html: string, attribute: string) =>
  [...html.matchAll(/<input ([^>]*)\/><span>([^<]*)/g)]
    .filter(([, attributes]) => attributes!.includes(`${attribute}=""`))
    .map(([, , label]) => label);

const clearDisabled = (html: string) => /disabled=""[^>]*>Clear History/.test(html);

test("the saved settings are marked, and what doesn't exist yet can't be chosen", () => {
  const html = render();
  expect(withAttribute(html, "checked")).toEqual([
    "Expert",
    "Automatic",
    "Ask Before Every Change",
  ]);
  expect(withAttribute(html, "disabled")).toEqual(["Only Read", "Allow Low-Risk Changes"]);
  expect(html.match(/Not available yet/g)).toHaveLength(2);
});

test("nothing can be changed without the brain", () => {
  const html = render({ mode: null, connection: null, connected: false });
  expect(withAttribute(html, "checked")).toEqual(["Ask Before Every Change"]);
  expect(withAttribute(html, "disabled")).toHaveLength(6);
  expect(clearDisabled(html)).toBe(true);
});

test("the history can be cleared if there is one and no answer is running", () => {
  expect(render()).toContain("2 saved chats on this computer.");
  expect(clearDisabled(render())).toBe(false);
  expect(render({ count: 1 })).toContain("1 saved chat on");
  expect(clearDisabled(render({ count: 0 }))).toBe(true);
  expect(clearDisabled(render({ count: null }))).toBe(true);
  expect(clearDisabled(render({ answering: true }))).toBe(true);
});

test("a problem and a waiting decision are shown", () => {
  const html = render({ problem: "The disk is full.", waiting: true });
  expect(html).toContain("The disk is full.");
  expect(html).toContain("waiting for your decision");
});
