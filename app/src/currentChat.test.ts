import { expect, test } from "vitest";
import { CurrentChat } from "./currentChat";

/** Something that takes until `finish` is called. */
function slow<T>(result: T) {
  let finish = () => {};
  const promise = new Promise<T>((resolve) => (finish = () => resolve(result)));
  return { work: () => promise, finish };
}

async function opened(id: string) {
  const chat = new CurrentChat();
  await chat.open(id, async () => []);
  return chat;
}

test("deleting the chat on screen asks for a new one", async () => {
  const chat = await opened("a");
  expect(await chat.remove("b", async () => null)).toEqual({ result: null, wasOpen: false });
  expect(await chat.remove("a", async () => "note")).toEqual({ result: "note", wasOpen: true });
});

test("only a new chat counts as not saved", async () => {
  const chat = new CurrentChat();
  expect(chat.saved).toBe(false);
  await chat.open("a", async () => []);
  expect(chat.saved).toBe(true);
  chat.startNew();
  expect(chat.saved).toBe(false);
});

test("a chat that can't be opened changes nothing, and is only worth a message if still wanted", async () => {
  const chat = await opened("a");
  const fail = () => Promise.reject(new Error("Not there."));
  await expect(chat.open("b", fail)).rejects.toThrow("Not there.");
  expect(chat.id).toBe("a");
  const opening = chat.open("b", fail);
  chat.stay();
  expect(await opening).toBeNull();
});

test("a chat that was started or opened during a deletion is left alone", async () => {
  for (const leave of [
    (chat: CurrentChat) => chat.startNew(),
    (chat: CurrentChat) => chat.open("b", async () => []),
  ]) {
    const chat = await opened("a");
    const { work, finish } = slow(null);
    const removing = chat.remove("a", work);
    await leave(chat);
    const { id } = chat;
    finish();
    expect((await removing).wasOpen).toBe(false);
    expect(chat.id).toBe(id);
  }
});

test("a chat that was opened during its own deletion is cleared", async () => {
  const chat = new CurrentChat();
  const { work, finish } = slow(null);
  const removing = chat.remove("a", work);
  await chat.open("a", async () => []);
  finish();
  expect((await removing).wasOpen).toBe(true);
});

test("a chat that is deleted while it is being opened doesn't show up", async () => {
  const chat = new CurrentChat();
  const { work, finish } = slow(["turn"]);
  const opening = chat.open("a", work);
  await chat.remove("a", async () => null);
  finish();
  expect(await opening).toBeNull();
  expect(chat.id).not.toBe("a");
});

test("whatever the user does is newer than the wish to open a chat", async () => {
  for (const act of [
    (chat: CurrentChat) => chat.stay(),
    (chat: CurrentChat) => chat.startNew(),
    (chat: CurrentChat) => chat.open("b", async () => []),
  ]) {
    const chat = new CurrentChat();
    const { work, finish } = slow(["turn"]);
    const opening = chat.open("a", work);
    await act(chat);
    const { id } = chat;
    finish();
    expect(await opening).toBeNull();
    expect(chat.id).toBe(id);
  }
});

test("after all chats were deleted, the one that was opened meanwhile is gone too", async () => {
  const chat = new CurrentChat();
  await chat.open("a", async () => []);
  const { work, finish } = slow(["turn"]);
  const opening = chat.open("b", work);
  expect(chat.forget(["a", "b"])).toBe(true);
  finish();
  expect(await opening).toBeNull();
  expect(chat.forget(["c"])).toBe(false);
});
