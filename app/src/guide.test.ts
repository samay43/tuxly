import { expect, test } from "vitest";
import rust from "../src-tauri/src/links.rs?raw";
import { PAGES } from "./guide";

const LINKS = PAGES.flatMap(({ text }) => [...text.matchAll(/\]\(([^)]+)\)/g)].map(([, to]) => to!));

test("the contents come first, then the chapters and the credits", () => {
  expect(PAGES.map(({ file }) => file)).toEqual([
    "README.md",
    "1-files-and-folders.md",
    "2-terminal.md",
    "3-installing-software.md",
    "4-users-and-permissions.md",
    "5-dev-tools.md",
    "SOURCES.md",
  ]);
  expect(PAGES.map(({ title }) => title)).not.toContain("");
});

test("every link goes to a page of the guide or to the web", () => {
  const files = PAGES.map(({ file }) => file);
  expect(LINKS.length).toBeGreaterThan(20);
  expect(LINKS.filter((to) => !to.startsWith("https://") && !files.includes(to))).toEqual([]);
});

test("the Rust side knows every page, so that it can open its links", () => {
  const included = [...rust.matchAll(/docs\/guide\/([^"]+)"/g)].map(([, file]) => file);
  expect(included).toEqual(PAGES.map(({ file }) => file));
});
