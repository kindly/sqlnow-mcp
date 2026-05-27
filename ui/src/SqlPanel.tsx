import { useMemo, type CSSProperties } from "react";
import hljs from "highlight.js/lib/core";
import sqlLang from "highlight.js/lib/languages/sql";
import "highlight.js/styles/github.css";

hljs.registerLanguage("sql", sqlLang);

type SqlControlsProps = {
  visible: boolean;
  editing: boolean;
  rerunning: boolean;
  canRun: boolean;
  onToggle: () => void;
  onEditToggle: () => void;
  onRerun: () => void;
};

export function SqlControls({
  visible,
  editing,
  rerunning,
  canRun,
  onToggle,
  onEditToggle,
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
        <>
          <button type="button" onClick={onEditToggle} style={buttonStyle}>
            {editing ? "Done" : "Edit"}
          </button>
          <button
            type="button"
            onClick={onRerun}
            disabled={rerunning || !canRun}
            style={buttonStyle}
          >
            {rerunning ? "Running…" : "Run"}
          </button>
        </>
      )}
    </>
  );
}

type SqlEditorProps = {
  sql: string;
  editing: boolean;
  onSqlChange: (sql: string) => void;
};

export function SqlEditor({ sql, editing, onSqlChange }: SqlEditorProps) {
  const highlighted = useMemo(() => {
    try {
      return hljs.highlight(sql, { language: "sql" }).value;
    } catch {
      return sql
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;");
    }
  }, [sql]);

  return (
    <div style={panelStyle}>
      {editing ? (
        <textarea
          value={sql}
          onChange={(e) => onSqlChange(e.target.value)}
          spellCheck={false}
          aria-label="SQL query"
          style={editorStyle}
          autoFocus
        />
      ) : (
        <pre style={viewStyle}>
          <code
            className="hljs language-sql"
            dangerouslySetInnerHTML={{ __html: highlighted }}
          />
        </pre>
      )}
    </div>
  );
}

const buttonStyle: CSSProperties = {
  border: "1px solid #ccc",
  borderRadius: 4,
  background: "#fff",
  padding: "4px 10px",
  fontSize: 12,
  cursor: "pointer",
};

const panelStyle: CSSProperties = {
  background: "#fafafa",
  borderBottom: "1px solid #ddd",
};

const sharedTextStyle: CSSProperties = {
  margin: 0,
  padding: "8px 12px 12px",
  minHeight: 72,
  maxHeight: 200,
  overflow: "auto",
  fontSize: 12,
  lineHeight: 1.5,
  fontFamily: "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace",
};

const viewStyle: CSSProperties = {
  ...sharedTextStyle,
  background: "#fff",
  borderTop: "1px solid #eee",
};

const editorStyle: CSSProperties = {
  ...sharedTextStyle,
  display: "block",
  boxSizing: "border-box",
  width: "100%",
  resize: "vertical",
  background: "#fff",
  border: "none",
  borderTop: "1px solid #eee",
  outline: "none",
};
