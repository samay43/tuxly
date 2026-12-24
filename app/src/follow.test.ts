import { expect, test } from "vitest";
import { Follow } from "./follow";

test("the chat follows until the user scrolls up", () => {
  const follow = new Follow();
  follow.scrolled(500, 0);
  follow.touch();
  follow.scrolled(300, 200);
  expect(follow.following).toBe(false);
  // New text only makes the end further away.
  follow.scrolled(300, 900);
  expect(follow.following).toBe(false);
  follow.scrolled(1180, 20);
  expect(follow.following).toBe(true);
});

test("leaving in small steps after a single touch still counts", () => {
  const follow = new Follow();
  follow.scrolled(500, 0);
  follow.touch();
  for (const moved of [30, 60, 90, 120]) follow.scrolled(500 - moved, moved);
  expect(follow.following).toBe(false);
});

test("a chat that got shorter and grew again before the browser said so is still followed", () => {
  const follow = new Follow();
  follow.scrolled(171, 0);
  // A denied card folds up, and the next question adds a new one.
  follow.scrolled(8, 440);
  expect(follow.following).toBe(true);
});

test("asking brings the end back, whatever was touched before", () => {
  const follow = new Follow();
  follow.scrolled(500, 0);
  follow.touch();
  follow.scrolled(100, 400);
  follow.resume();
  follow.scrolled(20, 900);
  expect(follow.following).toBe(true);
});

test("growing past the end is not leaving", () => {
  const follow = new Follow();
  follow.scrolled(500, 0);
  follow.touch();
  follow.scrolled(500, 300);
  expect(follow.following).toBe(true);
});
