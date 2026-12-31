import { expect, test } from "vitest";
import { groupChats } from "./history";

const NOW = new Date(2026, 11, 29, 9, 0);

/** A chat from a local time on another day. */
function chat(id: string, day: number, hour: number) {
  return { id, title: id, updated_at: new Date(2026, 11, day, hour).toISOString() };
}

test("chats are grouped by the day of the last question, in the user's time zone", () => {
  const chats = [
    chat("now", 29, 9),
    chat("midnight", 29, 0),
    chat("last night", 28, 23),
    chat("yesterday", 28, 0),
    chat("sunday", 27, 23),
    chat("a week", 22, 0),
    chat("old", 21, 23),
  ];
  const groups = groupChats(chats, NOW).map(({ label, chats }) => [label, chats.map(({ id }) => id)]);
  expect(groups).toEqual([
    ["Today", ["now", "midnight"]],
    ["Yesterday", ["last night", "yesterday"]],
    ["Previous 7 Days", ["sunday", "a week"]],
    ["Older", ["old"]],
  ]);
});

test("empty groups are left out, and a clock that was wrong hides no chat", () => {
  expect(groupChats([], NOW)).toEqual([]);
  expect(groupChats([chat("future", 31, 9)], NOW)).toMatchObject([{ label: "Today" }]);
});
