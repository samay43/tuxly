import { renderToStaticMarkup } from "react-dom/server";
import { expect, test } from "vitest";
import type { ApprovalStatus, Turn } from "../chat";
import { TurnView } from "./TurnView";

function render(status: ApprovalStatus) {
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
