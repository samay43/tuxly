import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { openLink, PAGES } from "../guide";
import { Markdown } from "./Markdown";
import "../guide.css";

interface LinkProps {
  onOpen: () => void;
  /** The address, for a link that leaves the app. */
  external?: string;
  children?: ReactNode;
}

/** Without href, because the web view could then load the page in place of Tuxly's own window. */
function Link({ onOpen, external, children }: LinkProps) {
  return (
    <a
      role="link"
      tabIndex={0}
      className="guide-link"
      title={external}
      onClick={onOpen}
      onKeyDown={(event) => {
        if (event.key === "Enter") onOpen();
      }}
    >
      {children}
      {external && (
        <>
          <span aria-hidden="true">{"\u00a0↗"}</span>
          <span className="visually-hidden"> (opens in the browser)</span>
        </>
      )}
    </a>
  );
}

/** `waiting` is true while Tuxly needs a decision in the chat, which is out of sight here. */
export function Guide({ waiting }: { waiting: boolean }) {
  const [index, setIndex] = useState(0);
  const [failed, setFailed] = useState<string | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const page = PAGES[index]!;
  const previous = PAGES[index - 1];
  const next = PAGES[index + 1];

  // Also when the guide is opened. The arrow keys then scroll the page straight away.
  useEffect(() => {
    scroller.current?.focus({ preventScroll: true });
    scroller.current?.scrollIntoView({ block: "start" });
  }, [index]);

  const open = useCallback((to: number) => {
    setFailed(null);
    setIndex(to);
  }, []);

  // Always the same function, because a new one would replace the links and lose the focus.
  const renderLink = useCallback(
    (href: string, children: ReactNode) => {
      const to = PAGES.findIndex(({ file }) => file === href);
      if (to >= 0) return <Link onOpen={() => open(to)}>{children}</Link>;

      async function openInBrowser() {
        setFailed(null);
        try {
          await openLink(href);
        } catch {
          setFailed(href);
        }
      }
      return (
        <Link external={href} onOpen={() => void openInBrowser()}>
          {children}
        </Link>
      );
    },
    [open],
  );

  return (
    <main className="chat guide">
      <p className="guide-waiting" role="status">
        {waiting && "Tuxly is waiting for your decision in the chat."}
      </p>
      {/* A new element for each page, so that it starts at the top. */}
      <div
        key={page.file}
        className="chat-scroll"
        ref={scroller}
        tabIndex={0}
        role="region"
        aria-label={page.title}
      >
        <div className="column">
          <Markdown text={page.text} streaming={false} renderLink={renderLink} />
          <nav className="guide-pages" aria-label="Pages of the guide">
            {previous && (
              <button type="button" onClick={() => open(index - 1)}>
                <span>Previous</span>
                {previous.title}
              </button>
            )}
            {next && (
              <button type="button" className="guide-next" onClick={() => open(index + 1)}>
                <span>Next</span>
                {next.title}
              </button>
            )}
          </nav>
          {index > 0 && (
            <button type="button" className="button-link" onClick={() => open(0)}>
              All chapters
            </button>
          )}
        </div>
      </div>
      <p className="guide-problem" role="alert">
        {failed && (
          <>
            The browser couldn’t be opened. The address is <code>{failed}</code>
          </>
        )}
      </p>
    </main>
  );
}
