import { createElement, memo, type CSSProperties, type ReactNode } from "react";

const BLOCK_TAGS = new Set([
  "p",
  "div",
  "section",
  "article",
  "blockquote",
  "pre",
  "ul",
  "ol",
  "li",
  "h1",
  "h2",
  "h3",
  "h4",
  "h5",
  "h6",
  "table",
  "thead",
  "tbody",
  "tfoot",
  "tr",
  "td",
  "th",
  "hr",
]);

const INLINE_TAGS = new Set([
  "a",
  "b",
  "strong",
  "i",
  "em",
  "u",
  "s",
  "del",
  "span",
  "code",
  "sub",
  "sup",
  "small",
  "mark",
  "br",
  "img",
]);

// 题目里偶尔带 MathML；保留常用标签，样式交给浏览器/全局 CSS。
const MATH_TAGS = new Set([
  "math",
  "mi",
  "mn",
  "mo",
  "mrow",
  "msup",
  "msub",
  "mfrac",
  "msqrt",
  "mroot",
  "mtext",
  "mspace",
  "munder",
  "mover",
  "mtable",
  "mtr",
  "mtd",
  "semantics",
  "annotation",
]);

function safeUrl(value: string, base: string): string | null {
  const text = value.trim();
  if (!text) return null;
  if (text.startsWith("data:image/")) return text;
  if (text.startsWith("//")) return `https:${text}`;
  try {
    const url = new URL(text, base);
    if (url.protocol !== "http:" && url.protocol !== "https:") return null;
    return url.href;
  } catch {
    return null;
  }
}

function safeStyle(value: string): CSSProperties | undefined {
  const allowed = new Set([
    "color",
    "background-color",
    "font-weight",
    "font-style",
    "text-decoration",
    "font-size",
    "text-align",
    "vertical-align",
  ]);
  const style: Record<string, string> = {};
  for (const declaration of value.split(";")) {
    const [rawName, ...rest] = declaration.split(":");
    const name = rawName?.trim().toLowerCase();
    const setting = rest.join(":").trim();
    if (!name || !setting || !allowed.has(name)) continue;
    if (/url\s*\(/i.test(setting) || /expression/i.test(setting)) continue;
    const camel = name.replace(/-([a-z])/g, (_, char: string) => char.toUpperCase());
    style[camel] = setting;
  }
  return Object.keys(style).length ? (style as CSSProperties) : undefined;
}

interface RichTextProps {
  html: string;
  className?: string;
  inline?: boolean;
  imageProxy?: (url: string) => string;
  onImageClick?: (url: string) => void;
}

function looksLikeHtml(value: string) {
  return /<[a-z][\s\S]*>/i.test(value);
}

export const RichText = memo(function RichText({
  html,
  className,
  inline = false,
  imageProxy,
  onImageClick,
}: RichTextProps) {
  const text = html || "";
  if (!looksLikeHtml(text)) {
    const Wrapper = inline ? "span" : "div";
    return (
      <Wrapper className={`rich-text${inline ? " rich-inline" : ""}${className ? ` ${className}` : ""}`}>
        {text}
      </Wrapper>
    );
  }

  const base = typeof window === "undefined" ? "https://yuketang.cn" : window.location.href;
  const doc = new DOMParser().parseFromString(`<div>${text}</div>`, "text/html");
  const root = doc.body.firstElementChild;

  function renderNode(node: Node, key: string): ReactNode {
    if (node.nodeType === Node.TEXT_NODE) {
      return node.textContent;
    }
    if (node.nodeType !== Node.ELEMENT_NODE) {
      return null;
    }
    const element = node as HTMLElement;
    const tag = element.tagName.toLowerCase();
    if (tag === "script" || tag === "style" || tag === "iframe" || tag === "object") {
      return null;
    }
    if (tag === "br") {
      return <br key={key} />;
    }
    if (tag === "img") {
      const source = safeUrl(element.getAttribute("src") || "", base);
      if (!source) return null;
      const shown = imageProxy ? imageProxy(source) : source;
      return (
        <button
          type="button"
          className="rich-image-button"
          key={key}
          onClick={() => onImageClick?.(source)}
          title="查看原图"
        >
          <img src={shown} alt={element.getAttribute("alt") || "题图"} loading="lazy" />
        </button>
      );
    }

    const children = Array.from(element.childNodes).map((child, index) =>
      renderNode(child, `${key}-${index}`),
    );

    if (tag === "a") {
      const href = safeUrl(element.getAttribute("href") || "", base);
      if (!href) return <span key={key}>{children}</span>;
      return (
        <a key={key} href={href} target="_blank" rel="noreferrer noopener">
          {children}
        </a>
      );
    }

    if (!BLOCK_TAGS.has(tag) && !INLINE_TAGS.has(tag) && !MATH_TAGS.has(tag)) {
      return <span key={key}>{children}</span>;
    }

    const props: Record<string, unknown> = { key };
    const style = element.getAttribute("style");
    if (style) {
      const cleaned = safeStyle(style);
      if (cleaned) props.style = cleaned;
    }
    if (tag === "td" || tag === "th") {
      const colspan = Number(element.getAttribute("colspan") || 0);
      const rowspan = Number(element.getAttribute("rowspan") || 0);
      if (colspan > 1) props.colSpan = colspan;
      if (rowspan > 1) props.rowSpan = rowspan;
    }
    return createElement(tag, props, children);
  }

  const content = root
    ? Array.from(root.childNodes).map((node, index) => renderNode(node, `n${index}`))
    : text;

  const Wrapper = inline ? "span" : "div";
  return (
    <Wrapper className={`rich-text${inline ? " rich-inline" : ""}${className ? ` ${className}` : ""}`}>
      {content}
    </Wrapper>
  );
});
