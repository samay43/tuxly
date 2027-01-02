import { isValidElement, memo, type ReactNode, useEffect, useMemo, useState } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { Icon } from "./Icon";

const COPY_TEXT = { idle: "Copy", copied: "Copied", failed: "Couldn’t Copy" };

export function CodeBlock({ children }: { children?: ReactNode }) {
  const [copy, setCopy] = useState<keyof typeof COPY_TEXT>("idle");

  useEffect(() => {
    if (copy === "idle") return;
    const timer = setTimeout(() => setCopy("idle"), 2000);
    return () => clearTimeout(timer);
  }, [copy]);

  // Markdown puts the text in a <code> element inside the <pre>.
  const code = isValidElement<{ className?: string; children?: ReactNode }>(children)
    ? children.props
    : { children };
  const text = String(code.children ?? "").replace(/\n$/, "");
  const language = /language-(\S+)/.exec(code.className ?? "")?.[1] ?? "text";

  async function copyText() {
    try {
      await navigator.clipboard.writeText(text);
      setCopy("copied");
    } catch {
      setCopy("failed");
    }
  }

  return (
    <div className="code-block">
      <div className="code-header">
        {language}
        <button type="button" onClick={() => void copyText()}>
          <Icon name={copy === "copied" ? "check" : "copy"} size={13} />
          <span aria-live="polite">{COPY_TEXT[copy]}</span>
        </button>
      </div>
      <pre tabIndex={0} translate="no">
        {text}
      </pre>
    </div>
  );
}

const COMPONENTS: Components = {
  pre: ({ children }) => <CodeBlock>{children}</CodeBlock>,
  // A link would replace Tuxly's own window with the page, so show the address instead.
  a: ({ href, children }) => (
    <>
      {children}
      {href && href !== children && (
        <>
          {" "}
          (<code>{href}</code>)
        </>
      )}
    </>
  ),
  // An image address can carry data from this computer to a server, so nothing is loaded.
  img: ({ alt }) => <>{alt}</>,
  table: ({ children }) => (
    <div className="table-scroll" tabIndex={0} role="region" aria-label="Table">
      <table>{children}</table>
    </div>
  ),
};

interface MarkdownProps {
  text: string;
  streaming: boolean;
  /** Only for text that ships with Tuxly. Without it, a link shows its address and does nothing. */
  renderLink?: (href: string, children: ReactNode) => ReactNode;
}

export const Markdown = memo(function Markdown({ text, streaming, renderLink }: MarkdownProps) {
  const components = useMemo<Components>(() => {
    if (!renderLink) return COMPONENTS;
    return { ...COMPONENTS, a: ({ href, children }) => <>{renderLink(href ?? "", children)}</> };
  }, [renderLink]);
  return (
    <div className={streaming ? "answer answer-streaming" : "answer"}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
        {text}
      </ReactMarkdown>
    </div>
  );
});
