import {
  useLayoutEffect,
  useMemo,
  useRef,
  type CSSProperties,
  type KeyboardEvent,
} from "react";
import hljs from "highlight.js/lib/core";
import sqlLang from "highlight.js/lib/languages/sql";
import "highlight.js/styles/github.css";

hljs.registerLanguage("sql", sqlLang);

const MIN_EDITOR_HEIGHT = 72;
const MAX_EDITOR_HEIGHT = 280;

type SqlControlsProps = {
  visible: boolean;
  rerunning: boolean;
  canRun: boolean;
  onToggle: () => void;
  onRerun: () => void;
};

export function SqlControls({
  visible,
  rerunning,
  canRun,
  onToggle,
  onRerun,
}: SqlControlsProps) {
  return (
    <>
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={visible}
        style={buttonStyle}
      >
        {visible ? "▾ Hide SQL" : "▸ Show SQL"}
      </button>
      {visible && (
        <button
          type="button"
          onClick={onRerun}
          disabled={rerunning || !canRun}
          style={runButtonStyle}
          title="Run query (⌘/Ctrl+Enter)"
        >
          {rerunning ? "Running…" : "▶ Run"}
        </button>
      )}
    </>
  );
}

type SqlEditorProps = {
  sql: string;
  onSqlChange: (sql: string) => void;
  onRun: () => void;
};

export function SqlEditor({ sql, onSqlChange, onRun }: SqlEditorProps) {
  const taRef = useRef<HTMLTextAreaElement>(null);
  const preRef = useRef<HTMLPreElement>(null);

  const highlighted = useMemo(() => {
    let html: string;
    try {
      html = hljs.highlight(sql, { language: "sql" }).value;
    } catch {
      html = escapeHtml(sql);
    }
    // A trailing newline is collapsed by <pre>; pad it so the highlighted
    // layer keeps the same height as the textarea's final empty line.
    if (sql.endsWith("\n")) html += " ";
    return html;
  }, [sql]);

  // Auto-grow the textarea so the highlighted layer (inset:0) always matches.
  useLayoutEffect(() => {
    const ta = taRef.current;
    if (!ta) return;
    ta.style.height = "auto";
    ta.style.height = `${Math.min(
      Math.max(ta.scrollHeight, MIN_EDITOR_HEIGHT),
      MAX_EDITOR_HEIGHT
    )}px`;
  }, [sql]);

  // Keep the highlighted layer scrolled in lockstep with the textarea.
  const syncScroll = () => {
    const ta = taRef.current;
    const pre = preRef.current;
    if (ta && pre) {
      pre.scrollTop = ta.scrollTop;
      pre.scrollLeft = ta.scrollLeft;
    }
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      onRun();
    }
  };

  return (
    <div style={panelStyle}>
      <div style={editorContainerStyle}>
        <pre ref={preRef} aria-hidden="true" style={highlightLayerStyle}>
          <code
            className="hljs language-sql"
            style={codeStyle}
            dangerouslySetInnerHTML={{ __html: highlighted }}
          />
        </pre>
        <textarea
          ref={taRef}
          value={sql}
          onChange={(e) => onSqlChange(e.target.value)}
          onScroll={syncScroll}
          onKeyDown={onKeyDown}
          spellCheck={false}
          autoCapitalize="off"
          autoCorrect="off"
          aria-label="SQL query"
          style={textareaStyle}
        />
      </div>
    </div>
  );
}

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

const buttonStyle: CSSProperties = {
  border: "1px solid #ccc",
  borderRadius: 4,
  background: "#fff",
  padding: "4px 10px",
  fontSize: 12,
  cursor: "pointer",
};

const runButtonStyle: CSSProperties = {
  ...buttonStyle,
  borderColor: "#1a7f37",
  color: "#1a7f37",
  fontWeight: 600,
};

const panelStyle: CSSProperties = {
  background: "#fafafa",
  borderBottom: "1px solid #ddd",
};

const editorContainerStyle: CSSProperties = {
  position: "relative",
  borderTop: "1px solid #eee",
  background: "#fff",
};

const sharedTextStyle: CSSProperties = {
  margin: 0,
  padding: "8px 12px 12px",
  boxSizing: "border-box",
  width: "100%",
  fontSize: 12,
  lineHeight: 1.5,
  fontFamily: "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace",
  whiteSpace: "pre-wrap",
  overflowWrap: "break-word",
  tabSize: 2,
  border: "none",
};

const highlightLayerStyle: CSSProperties = {
  ...sharedTextStyle,
  position: "absolute",
  inset: 0,
  overflow: "hidden",
  // Match the textarea's reserved scrollbar space so wrap points stay aligned.
  scrollbarGutter: "stable",
  pointerEvents: "none",
};

// The UA stylesheet forces `code { font-family: monospace }`, which overrides
// the <pre>'s font and shifts every glyph relative to the textarea (caret then
// looks offset). Force the <code> + its token spans back to the pre's metrics,
// and strip the .hljs background/padding so only the textarea's box shows.
const codeStyle: CSSProperties = {
  fontFamily: "inherit",
  fontSize: "inherit",
  fontWeight: "inherit",
  fontStyle: "inherit",
  lineHeight: "inherit",
  letterSpacing: "inherit",
  tabSize: "inherit",
  background: "transparent",
  padding: 0,
  margin: 0,
};

const textareaStyle: CSSProperties = {
  ...sharedTextStyle,
  position: "relative",
  display: "block",
  resize: "none",
  // Auto-grow up to MAX_EDITOR_HEIGHT; scroll beyond it.
  overflow: "auto",
  scrollbarGutter: "stable",
  minHeight: MIN_EDITOR_HEIGHT,
  maxHeight: MAX_EDITOR_HEIGHT,
  background: "transparent",
  color: "transparent",
  caretColor: "#111",
  outline: "none",
};
