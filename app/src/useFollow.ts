import { type RefObject, useEffect, useRef, useState } from "react";
import { Follow } from "./follow";

/** In small windows the chat has no scroll bar of its own, and the whole page scrolls. */
function pageScrolls(scroller: HTMLElement): boolean {
  return scroller.scrollHeight <= scroller.clientHeight + 1;
}

/** How far the end of the chat is below the visible part. */
function distanceToEnd(scroller: HTMLElement): number {
  if (pageScrolls(scroller)) {
    return scroller.parentElement!.getBoundingClientRect().bottom - innerHeight;
  }
  return scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight;
}

function visibleHeight(scroller: HTMLElement): number {
  if (!pageScrolls(scroller)) return scroller.clientHeight;
  // The question box stays at the bottom of the window, on top of the page.
  return innerHeight - (scroller.parentElement!.querySelector(".chat-footer")?.clientHeight ?? 0);
}

/**
 * Keeps the end of the chat in view, unless the user scrolled away. Never moves the focus.
 * `scroller` is the scrolling part of the chat, right inside the element that ends with the
 * question box.
 */
export function useFollow(scroller: RefObject<HTMLElement | null>, active: boolean): Follow {
  const [state] = useState(() => new Follow());
  const shown = useRef<Element>(null);

  useEffect(() => {
    if (!active) return;
    const element = scroller.current!;

    function showEnd() {
      if (!state.following) return;
      const card = element.querySelector<HTMLElement>(".approval-waiting");
      if (card && card.offsetHeight > visibleHeight(element)) {
        // Too long for the window. Start at the top, so that nobody decides without the command.
        if (shown.current !== card) card.scrollIntoView({ block: "start" });
      } else {
        const distance = distanceToEnd(element);
        if (distance > 0) (pageScrolls(element) ? window : element).scrollBy({ top: distance });
      }
      shown.current = card;
    }

    function onScroll({ target }: Event) {
      // Not the boxes inside the chat, which scroll on their own.
      if (target !== element && target !== document) return;
      const top = pageScrolls(element) ? window.scrollY : element.scrollTop;
      state.scrolled(top, distanceToEnd(element));
    }

    function onInput({ target }: Event) {
      // Typing doesn't scroll the chat.
      if (!(target instanceof HTMLTextAreaElement)) state.touch();
    }

    // Runs when the answer grows, and when a notice or a longer question makes the chat smaller.
    const observer = new ResizeObserver(showEnd);
    observer.observe(element);
    observer.observe(element.firstElementChild!);
    const inputs = ["wheel", "touchmove", "keydown", "pointerdown"];
    // Captured, because scroll events don't bubble.
    document.addEventListener("scroll", onScroll, { capture: true, passive: true });
    for (const name of inputs) {
      document.addEventListener(name, onInput, { capture: true, passive: true });
    }
    return () => {
      observer.disconnect();
      document.removeEventListener("scroll", onScroll, { capture: true });
      for (const name of inputs) document.removeEventListener(name, onInput, { capture: true });
    };
  }, [scroller, active, state]);

  return state;
}
