/** Decides whether the chat keeps showing its end while it grows. */

/** Closer to the end than this counts as reading along. */
const NEAR_END_PX = 80;

/**
 * The position alone can't tell whether the user scrolled away. It also moves up when the chat
 * gets shorter, for example when a card folds up, and the browser may only say so after the chat
 * has grown again. So only a move up after the user touched something counts as leaving.
 */
export class Follow {
  following = true;
  private touched = false;
  private top = 0;

  /** The user did something that should bring the end back into view, such as asking. */
  resume() {
    this.following = true;
    this.touched = false;
  }

  /** The user used something that can scroll: the wheel, a finger, a key or the scroll bar. */
  touch() {
    this.touched = true;
  }

  /** `distance` is how far the end is below the visible part. */
  scrolled(top: number, distance: number) {
    // Stays touched, because one key press or pull at the scroll bar can move in many small steps.
    if (distance < NEAR_END_PX) this.following = true;
    else if (this.touched && top < this.top) this.following = false;
    this.top = top;
  }
}
