/** Sorts the saved chats for the sidebar. */

import type { ChatSummary } from "./brain";

export interface ChatGroup {
  label: string;
  chats: ChatSummary[];
}

/** Midnight, `days` days before the day of `now`. Not a multiple of 24 hours when clocks change. */
function startOfDay(now: Date, days: number): Date {
  return new Date(now.getFullYear(), now.getMonth(), now.getDate() - days);
}

/** In the order they come, which is the newest first. Groups without a chat are left out. */
export function groupChats(chats: ChatSummary[], now: Date): ChatGroup[] {
  const groups = [
    { label: "Today", since: startOfDay(now, 0) },
    { label: "Yesterday", since: startOfDay(now, 1) },
    { label: "Previous 7 Days", since: startOfDay(now, 7) },
    { label: "Older", since: new Date(0) },
  ].map((group) => ({ ...group, chats: [] as ChatSummary[] }));
  for (const chat of chats) {
    const date = new Date(chat.updated_at);
    groups.find(({ since }) => date >= since)?.chats.push(chat);
  }
  return groups.filter(({ chats }) => chats.length > 0).map(({ label, chats }) => ({ label, chats }));
}
