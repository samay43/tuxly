/** crypto.randomUUID() would be shorter, but some webviews only have it on https pages. */
function newChatId(): string {
  return crypto.getRandomValues(new Uint32Array(4)).join("-");
}

/**
 * Which chat is on screen at this moment.
 *
 * Opening and deleting take a while, and the user can do something else in the meantime. A value
 * that React gave to a component before the wait is then out of date, so what happens after it is
 * decided here.
 */
export class CurrentChat {
  id = newChatId();
  /** Whether it was saved. Someone can have deleted it since. */
  saved = false;
  /** The chat that is being opened. */
  private wish: { id: string } | null = null;

  /** The user did something in the chat on screen, which is newer than the wish to open another. */
  stay(): void {
    this.wish = null;
  }

  startNew(): string {
    this.wish = null;
    this.saved = false;
    this.id = newChatId();
    return this.id;
  }

  /** Returns null if the chat isn't wanted any more. */
  async open<T>(id: string, load: () => Promise<T>): Promise<T | null> {
    const wish = { id };
    this.wish = wish;
    try {
      const loaded = await load();
      if (this.wish !== wish) return null;
      this.id = id;
      this.saved = true;
      this.wish = null;
      return loaded;
    } catch (error) {
      if (this.wish !== wish) return null;
      throw error;
    }
  }

  /** `wasOpen` says whether the deleted chat is on screen now. Then a new one is needed. */
  async remove<T>(id: string, work: () => Promise<T>): Promise<{ result: T; wasOpen: boolean }> {
    const result = await work();
    return { result, wasOpen: this.forget([id]) };
  }

  /** These chats were deleted. Returns whether one of them is on screen now. */
  forget(ids: string[]): boolean {
    if (this.wish && ids.includes(this.wish.id)) this.wish = null;
    return ids.includes(this.id);
  }
}
