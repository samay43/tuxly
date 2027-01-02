import { renderToStaticMarkup } from "react-dom/server";
import { expect, test } from "vitest";
import { Launch } from "./Launch";

const launch = (details?: string) =>
  renderToStaticMarkup(
    <Launch
      brain={{ status: "down", message: "It closed while starting.", details }}
      onRetry={() => {}}
      onDone={() => {}}
    />,
  );

test("a brain that didn't start is explained, with what it printed to copy", () => {
  const html = launch("ModuleNotFoundError: No module named 'yaml'");
  expect(html).toContain("It closed while starting.");
  expect(html).toContain("No module named &#x27;yaml&#x27;");
  expect(html).toContain("Copy");
  expect(launch()).not.toContain("Details");
});
