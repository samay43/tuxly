/** The guide from docs/guide/, built into the app so that it can be read offline. */

import { invoke } from "@tauri-apps/api/core";

export interface Page {
  /** The name of its file, which is what links between the pages use. */
  file: string;
  title: string;
  text: string;
}

const FILES = import.meta.glob<string>("../../docs/guide/*.md", {
  query: "?raw",
  import: "default",
  eager: true,
});

/** The contents, the chapters in their order, then the credits. */
function position(file: string): number {
  if (file === "README.md") return 0;
  return /^\d/.test(file) ? parseInt(file) : Infinity;
}

export const PAGES: readonly Page[] = Object.entries(FILES)
  .map(([path, text]) => ({
    file: path.slice(path.lastIndexOf("/") + 1),
    title: /^# (.+)$/m.exec(text)?.[1] ?? "",
    text,
  }))
  .sort((a, b) => position(a.file) - position(b.file));

/** Opens a link of the guide in the browser. The Rust side refuses every other address. */
export function openLink(url: string): Promise<void> {
  return invoke("open_link", { url });
}
