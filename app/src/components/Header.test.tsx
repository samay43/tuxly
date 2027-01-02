import { renderToStaticMarkup } from "react-dom/server";
import { expect, test } from "vitest";
import type { Model } from "../brain";
import type { BrainState } from "../useBrain";
import { Header } from "./Header";

/** What the status says in words. */
function shown(status: BrainState["status"], model: Model | null) {
  const html = renderToStaticMarkup(
    <Header status={status} model={model}>
      {null}
    </Header>,
  );
  return /<span class="status-dot[^>]*><\/span>([^<]*)/.exec(html)?.[1];
}

test("the header says in words which model answers", () => {
  expect(shown("connected", "online")).toBe("Online");
  expect(shown("connected", "offline")).toBe("Offline");
  expect(shown("connected", "offline_only")).toBe("Offline Only");
  expect(shown("connected", null)).toBe("Connected");
});

test("without the brain, no model answers", () => {
  expect(shown("down", "online")).toBe("Not Running");
  expect(shown("starting", "offline")).toBe("Starting…");
});
