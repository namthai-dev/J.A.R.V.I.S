import type { ReactNode } from "react";

export function Dot({ className }: { className: string }) {
  return <span className={className} aria-hidden="true" />;
}

export function StatusLabel({
  dotClass,
  children,
}: {
  dotClass: string;
  children: ReactNode;
}) {
  return (
    <span className="status">
      <Dot className={dotClass} />
      <span>{children}</span>
    </span>
  );
}

export function SectionHead({ title, description }: { title: string; description?: string }) {
  return (
    <div className="section-head">
      <h2>{title}</h2>
      {description ? <p>{description}</p> : null}
    </div>
  );
}

export function Callout({
  title,
  children,
  bad = false,
}: {
  title: string;
  children: ReactNode;
  bad?: boolean;
}) {
  return (
    <div className={`callout${bad ? " callout-bad" : ""}`}>
      <div className="callout-title">{title}</div>
      <div className="callout-body">{children}</div>
    </div>
  );
}

export function KeyValueGrid({
  items,
  compact = false,
}: {
  items: Array<{ label: string; value: ReactNode }>;
  compact?: boolean;
}) {
  return (
    <div className={`kv-grid${compact ? " kv-compact" : ""}`}>
      {items.map((item, index) => (
        <div className="kv-item" key={`${item.label}-${index}`}>
          <div className="kv-label">{item.label}</div>
          <div className="kv-value">{item.value}</div>
        </div>
      ))}
    </div>
  );
}

export function CodeBlock({
  code,
  maxHeight,
  label,
}: {
  code: string;
  maxHeight?: number;
  label?: string;
}) {
  return (
    <div className="code-wrap">
      {label ? <div className="code-label">{label}</div> : null}
      <pre className="code-block" style={maxHeight ? { maxHeight } : undefined}>
        <code>{code}</code>
      </pre>
    </div>
  );
}

export function Collapsible({
  title,
  children,
  defaultOpen = false,
}: {
  title: ReactNode;
  children: ReactNode;
  defaultOpen?: boolean;
}) {
  return (
    <details className="collapsible" open={defaultOpen}>
      <summary>{title}</summary>
      <div className="collapsible-body">{children}</div>
    </details>
  );
}

export interface DataColumn<T = any> {
  key: string;
  label: string;
  render?: (row: T, index: number) => ReactNode;
  align?: "left" | "right";
  width?: string;
}

export function DataTable<T = any>({
  columns,
  rows,
  maxHeight = 520,
  selectedIndex,
  onSelect,
  emptyText = "No rows.",
}: {
  columns: DataColumn<T>[];
  rows: T[];
  maxHeight?: number;
  selectedIndex?: number;
  onSelect?: (index: number) => void;
  emptyText?: string;
}) {
  if (!rows.length) {
    return <div className="empty">{emptyText}</div>;
  }
  return (
    <div className="table-wrap" style={{ maxHeight }}>
      <table className="data-table">
        <thead>
          <tr>
            {columns.map((column) => (
              <th
                key={column.key}
                style={{ textAlign: column.align ?? "left", width: column.width }}
              >
                {column.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr
              key={index}
              className={`${onSelect ? "clickable-row" : ""}${
                selectedIndex === index ? " selected-row" : ""
              }`}
              onClick={onSelect ? () => onSelect(index) : undefined}
            >
              {columns.map((column) => (
                <td
                  key={column.key}
                  style={{ textAlign: column.align ?? "left" }}
                  className={column.align === "right" ? "num" : undefined}
                >
                  {column.render
                    ? column.render(row, index)
                    : renderCell((row as any)?.[column.key])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function renderCell(value: unknown): ReactNode {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function renderInline(text: string, keyPrefix: string): ReactNode[] {
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)]+\))/g;
  const parts = text.split(pattern).filter((part) => part.length > 0);
  return parts.map((part, index) => {
    const key = `${keyPrefix}-${index}`;
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return <strong key={key}>{part.slice(2, -2)}</strong>;
    }
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return <code key={key}>{part.slice(1, -1)}</code>;
    }
    const linkMatch = /^\[([^\]]+)\]\(([^)]+)\)$/.exec(part);
    if (linkMatch) {
      const [, label, href] = linkMatch;
      if (/^https?:\/\//i.test(href)) {
        return (
          <a key={key} href={href} target="_blank" rel="noreferrer noopener">
            {label}
          </a>
        );
      }
      return <span key={key}>{label}</span>;
    }
    return <span key={key}>{part}</span>;
  });
}

export function Markdown({ content, className }: { content: string; className?: string }) {
  const lines = String(content ?? "").replace(/\r\n/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  let paragraph: string[] = [];
  let listItems: string[] = [];
  let listOrdered = false;
  let codeLines: string[] = [];
  let inCode = false;
  let blockIndex = 0;

  const flushParagraph = () => {
    if (paragraph.length) {
      const text = paragraph.join(" ");
      blocks.push(<p key={blockIndex++}>{renderInline(text, `p-${blockIndex}`)}</p>);
      paragraph = [];
    }
  };
  const flushList = () => {
    if (listItems.length) {
      const items = listItems.map((item, index) => (
        <li key={index}>{renderInline(item, `li-${blockIndex}-${index}`)}</li>
      ));
      blocks.push(
        listOrdered ? (
          <ol key={blockIndex++}>{items}</ol>
        ) : (
          <ul key={blockIndex++}>{items}</ul>
        ),
      );
      listItems = [];
    }
  };

  for (const rawLine of lines) {
    const line = rawLine.trimEnd();
    if (line.trim().startsWith("```")) {
      if (inCode) {
        blocks.push(
          <pre className="md-code" key={blockIndex++}>
            <code>{codeLines.join("\n")}</code>
          </pre>,
        );
        codeLines = [];
        inCode = false;
      } else {
        flushParagraph();
        flushList();
        inCode = true;
      }
      continue;
    }
    if (inCode) {
      codeLines.push(rawLine);
      continue;
    }
    if (!line.trim()) {
      flushParagraph();
      flushList();
      continue;
    }
    const heading = /^(#{1,4})\s+(.*)$/.exec(line);
    if (heading) {
      flushParagraph();
      flushList();
      const level = heading[1].length;
      const text = heading[2];
      if (level <= 2) blocks.push(<h3 key={blockIndex++}>{renderInline(text, `h-${blockIndex}`)}</h3>);
      else if (level === 3) blocks.push(<h4 key={blockIndex++}>{renderInline(text, `h-${blockIndex}`)}</h4>);
      else blocks.push(<h5 key={blockIndex++}>{renderInline(text, `h-${blockIndex}`)}</h5>);
      continue;
    }
    const unordered = /^\s*[-*]\s+(.*)$/.exec(line);
    const ordered = /^\s*\d+[.)]\s+(.*)$/.exec(line);
    if (unordered || ordered) {
      flushParagraph();
      const isOrdered = Boolean(ordered);
      if (listItems.length && listOrdered !== isOrdered) flushList();
      listOrdered = isOrdered;
      listItems.push((unordered ?? ordered)![1]);
      continue;
    }
    flushList();
    paragraph.push(line.trim());
  }
  flushParagraph();
  flushList();
  if (inCode && codeLines.length) {
    blocks.push(
      <pre className="md-code" key={blockIndex++}>
        <code>{codeLines.join("\n")}</code>
      </pre>,
    );
  }
  return <div className={`markdown${className ? ` ${className}` : ""}`}>{blocks}</div>;
}

export function LoadingBlock({ label }: { label: string }) {
  return (
    <div className="loading-block">
      <span className="spinner" aria-hidden="true" />
      <span>{label}</span>
    </div>
  );
}
