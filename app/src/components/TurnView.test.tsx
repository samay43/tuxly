import { renderToStaticMarkup } from "react-dom/server";
import { expect, test } from "vitest";
import type { ApprovalStatus, Turn } from "../chat";
import { TurnView } from "./TurnView";

function render(status: ApprovalStatus, onlyReads = false) {
  const turn: Turn = {
    id: 1,
    question: "q",
    before: "",
    text: "",
    tools: [],
    approvals: [
      {
        id: "r1",
        request: {
          kind: "change",
          command: "touch a",
          explanation: "Creates a.",
          risk: "low",
          needs_root: false,
          reason: "",
          details: "",
          only_reads: onlyReads,
        },
        timeoutS: 600,
        status,
      },
    ],
    status: "failed",
    saved: true,
    error: { message: "Tuxly lost the connection.", kind: "other" },
  };
  return renderToStaticMarkup(<TurnView turn={turn} onDecide={() => {}} onRetry={() => {}} />);
}

test("the error agrees with a card that doesn't know how the change ended", () => {
  expect(render("unknown")).toContain("Before you try again, check whether the change above was made");
  expect(render("lost")).toContain("Before you try again, check whether the change above was made");
  expect(render("stopped")).not.toContain("Before you try again");
  expect(render("done")).not.toContain("Before you try again");
});

test("reading something twice does no harm, so there is nothing to check first", () => {
  for (const status of ["unknown", "lost"] as const) {
    const html = render(status, true);
    expect(html).toContain("Try Again");
    expect(html).not.toContain("Before you try again");
    expect(html).not.toContain("made twice");
  }
});

test("the reason for another model is shown only if there is one", () => {
  const turn: Turn = {
    id: 1,
    question: "q",
    before: "",
    text: "",
    tools: [],
    approvals: [],
    status: "answering",
    saved: true,
  };
  const show = (modelNote: string) =>
    renderToStaticMarkup(<TurnView turn={{ ...turn, modelNote }} onDecide={() => {}} />);
  expect(show("The offline model answers.")).toContain('role="status">The offline model answers.');
  expect(show("")).not.toContain('role="status"');
});
