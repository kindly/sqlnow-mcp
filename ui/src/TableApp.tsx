import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  DataEditor,
  GridCellKind,
  type GridColumn,
  type Item,
} from "@glideapps/glide-data-grid";
import "@glideapps/glide-data-grid/dist/index.css";
import { App } from "@modelcontextprotocol/ext-apps";
import type { TablePayload, TableRow } from "./types";
import { SqlControls, SqlEditor } from "./SqlPanel";

const ROW_CAP = 100_000;
const CHUNK_SIZE = 2_000;
const ROW_HEIGHT = 32;
const HEADER_HEIGHT = 36;
const PAD_ROWS = 1;
const MAX_GRID_HEIGHT = 504;
const MAX_VIEWER_HEIGHT = 560;
const CHROME_HEIGHT = 48;

function gridLayout(dataRows: number): { rows: number; height: number } {
  if (dataRows <= 0) {
    return { rows: 0, height: 0 };
  }
  const maxDataRowsInView = Math.floor((MAX_GRID_HEIGHT - HEADER_HEIGHT) / ROW_HEIGHT);
  if (dataRows + PAD_ROWS <= maxDataRowsInView) {
    const rows = dataRows + PAD_ROWS;
    return { rows, height: HEADER_HEIGHT + ROW_HEIGHT * rows };
  }
  return { rows: dataRows, height: MAX_GRID_HEIGHT };
}

function viewerTarget(totalRows?: number, rowCap = ROW_CAP): number | undefined {
  if (totalRows === undefined) return undefined;
  return Math.min(totalRows, rowCap);
}

function loadingStatus(
  displayed: number,
  totalRows?: number,
  rowCap = ROW_CAP
): string {
  const target = viewerTarget(totalRows, rowCap);
  if (target === undefined) {
    return `Displaying ${displayed.toLocaleString()} — loading more…`;
  }
  const remaining = Math.max(target - displayed, 0);
  if (remaining === 0) {
    return `Displaying ${displayed.toLocaleString()} of ${target.toLocaleString()} rows.`;
  }
  return `Displaying ${displayed.toLocaleString()} — loading ${remaining.toLocaleString()} more…`;
}

function completeStatus(
  displayed: number,
  totalRows?: number,
  rowCap = ROW_CAP,
  capped?: boolean
): string {
  const cap = rowCap;
  if (
    capped ||
    (totalRows !== undefined && totalRows > cap)
  ) {
    const shown = displayed.toLocaleString();
    const total = totalRows?.toLocaleString() ?? shown;
    return `Displaying ${shown} of ${total} rows (${cap.toLocaleString()} row cap).`;
  }
  const target = viewerTarget(totalRows, cap);
  if (target !== undefined) {
    return `Displaying ${displayed.toLocaleString()} of ${target.toLocaleString()} rows.`;
  }
  return `Displaying ${displayed.toLocaleString()} rows.`;
}

function columnTitle(name: string, type?: string) {
  return type ? `${name} (${type})` : name;
}

function rowsToMatrix(columns: string[], rows: TableRow[]): string[][] {
  return rows.map((row) => columns.map((col) => row[col] ?? ""));
}

export function TableApp() {
  const appRef = useRef<App | null>(null);
  const loadingRef = useRef(false);
  const gridWrapRef = useRef<HTMLDivElement>(null);

  const [columns, setColumns] = useState<string[]>([]);
  const [types, setTypes] = useState<string[]>([]);
  const [matrix, setMatrix] = useState<string[][]>([]);
  const [columnWidths, setColumnWidths] = useState<number[]>([]);
  const [gridWidth, setGridWidth] = useState(0);
  const [status, setStatus] = useState("Waiting for query results…");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sql, setSql] = useState<string | undefined>();
  const [sqlResultKey, setSqlResultKey] = useState<string>("");
  const [sqlVisible, setSqlVisible] = useState(false);
  const [sqlEditing, setSqlEditing] = useState(false);
  const [rerunning, setRerunning] = useState(false);

  const gridColumns: GridColumn[] = useMemo(() => {
    return columns.map((col, i) => ({
      title: columnTitle(col, types[i]),
      id: col,
      width: columnWidths[i] ?? 150,
    }));
  }, [columns, types, columnWidths]);

  const layout = useMemo(() => gridLayout(matrix.length), [matrix.length]);
  const errorBand = error ? 36 : 0;
  const viewerHeight = CHROME_HEIGHT + errorBand + layout.height;
  const shellMinHeight =
    layout.height >= MAX_GRID_HEIGHT
      ? MAX_VIEWER_HEIGHT
      : Math.max(viewerHeight, layout.height > 0 ? viewerHeight : 160);

  const getCellContent = useCallback(
    ([col, row]: Item) => {
      const value = matrix[row]?.[col] ?? "";
      return {
        kind: GridCellKind.Text as const,
        data: value,
        displayData: value,
        allowOverlay: false,
      };
    },
    [matrix]
  );

  const onColumnResize = useCallback((_: GridColumn, newSize: number, colIndex: number) => {
    setColumnWidths((prev) => {
      const next = [...prev];
      next[colIndex] = newSize;
      return next;
    });
  }, []);

  const showTable = useCallback((cols: string[], typeList: string[], records: TableRow[]) => {
    setColumns(cols);
    setTypes(typeList);
    setMatrix(rowsToMatrix(cols, records));
    setColumnWidths(Array(cols.length).fill(150));
  }, []);

  const loadRemaining = useCallback(
    async (
      app: App,
      queryId: string,
      cols: string[],
      typeList: string[],
      initialRows: TableRow[],
      totalRows?: number,
      rowCap = ROW_CAP
    ) => {
      if (loadingRef.current) return;
      loadingRef.current = true;
      setLoading(true);

      let buffer = [...initialRows];
      let offset = buffer.length;
      let hasMore = true;
      let capped = false;

      try {
        showTable(cols, typeList, buffer);
        setStatus(loadingStatus(buffer.length, totalRows, rowCap));

        while (hasMore && buffer.length < ROW_CAP) {
          const result = await app.callServerTool({
            name: "fetch_table_page",
            arguments: {
              query_id: queryId,
              offset,
              limit: CHUNK_SIZE,
            },
          });
          if (result.isError) {
            throw new Error(
              result.content?.find((c) => c.type === "text")?.text ??
                "fetch_table_page failed"
            );
          }
          const chunk = (result.structuredContent ?? {}) as TablePayload;
          const chunkRows = chunk.rows ?? [];
          if (chunk.total_rows !== undefined) {
            totalRows = chunk.total_rows;
          }
          buffer = buffer.concat(chunkRows);
          offset = buffer.length;
          hasMore = Boolean(chunk.has_more);
          capped = Boolean(chunk.capped);
          showTable(cols, typeList, buffer);
          setStatus(loadingStatus(buffer.length, totalRows, rowCap));
          if (chunkRows.length === 0) break;
        }

        setStatus(completeStatus(buffer.length, totalRows, rowCap, capped));
      } catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        setError(msg);
        setStatus(
          `Displaying ${buffer.length.toLocaleString()} rows (stopped: ${msg}).`
        );
        showTable(cols, typeList, buffer);
      } finally {
        loadingRef.current = false;
        setLoading(false);
      }
    },
    [showTable]
  );

  const processPayload = useCallback(
    (payload: TablePayload, app: App) => {
      setError(null);

      const cols = payload.columns ?? [];
      const typeList = payload.types ?? [];
      const rows = payload.rows ?? [];
      const totalRows = payload.total_rows;
      const rowCap = payload.row_cap ?? ROW_CAP;
      if (payload.sql) {
        setSql(payload.sql);
        setSqlResultKey(payload.query_id ?? payload.sql);
        setSqlEditing(false);
      }
      showTable(cols, typeList, rows);

      if (payload.query_id && payload.loading && payload.has_more) {
        setStatus(loadingStatus(rows.length, totalRows, rowCap));
        void loadRemaining(
          app,
          payload.query_id,
          cols,
          typeList,
          rows,
          totalRows,
          rowCap
        );
      } else if (payload.capped) {
        setStatus(completeStatus(rows.length, totalRows, rowCap, true));
      } else {
        setStatus(completeStatus(rows.length, totalRows, rowCap));
      }
    },
    [showTable, loadRemaining]
  );

  const processToolError = useCallback((text: string) => {
    setError(text);
    setStatus(text);
  }, []);

  const rerunQuery = useCallback(async () => {
    const app = appRef.current;
    if (!app || !sql || rerunning || loadingRef.current) return;

    setRerunning(true);
    setError(null);
    setStatus("Re-running query…");

    try {
      const result = await app.callServerTool({
        name: "run_query",
        arguments: { sql },
      });
      if (result.isError) {
        processToolError(
          result.content?.find((c) => c.type === "text")?.text ?? "run_query failed"
        );
        return;
      }
      processPayload((result.structuredContent ?? {}) as TablePayload, app);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      processToolError(msg);
    } finally {
      setRerunning(false);
    }
  }, [sql, rerunning, processPayload, processToolError]);

  useEffect(() => {
    const el = gridWrapRef.current;
    if (!el) return;

    const update = () => {
      const width = Math.floor(el.clientWidth);
      if (width > 0) {
        setGridWidth(width);
      }
    };

    update();
    const observer = new ResizeObserver(update);
    observer.observe(el);
    return () => observer.disconnect();
  }, [columns.length]);

  useEffect(() => {
    const app = new App(
      { name: "sqlnow-table", version: "0.1.0" },
      { availableDisplayModes: ["inline", "fullscreen"] },
      { autoResize: true }
    );
    appRef.current = app;

    app.ontoolresult = (result) => {
      if (result.isError) {
        const text =
          result.content?.find((c) => c.type === "text")?.text ?? "Tool error";
        processToolError(text);
        return;
      }
      processPayload((result.structuredContent ?? {}) as TablePayload, app);
    };

    void app.connect();
    return () => {
      appRef.current = null;
    };
  }, [processPayload, processToolError]);

  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        minHeight: shellMinHeight,
        height: layout.height >= MAX_GRID_HEIGHT ? "100%" : "auto",
        fontFamily: "system-ui, sans-serif",
      }}
    >
      <header
        style={{
          padding: "8px 12px",
          borderBottom: "1px solid #ddd",
          display: "flex",
          alignItems: "center",
          gap: 8,
          flexWrap: "wrap",
        }}
      >
        {sql && (
          <SqlControls
            visible={sqlVisible}
            editing={sqlEditing}
            rerunning={rerunning}
            canRun={sql.trim().length > 0}
            onToggle={() => {
              setSqlVisible((v) => {
                if (v) setSqlEditing(false);
                return !v;
              });
            }}
            onEditToggle={() => setSqlEditing((v) => !v)}
            onRerun={() => void rerunQuery()}
          />
        )}
        <span style={{ flex: 1, color: "#444", fontSize: 13 }}>{status}</span>
        {loading && <span className="spinner">⟳</span>}
      </header>
      {sql && sqlVisible && (
        <SqlEditor
          key={sqlResultKey}
          sql={sql}
          editing={sqlEditing}
          onSqlChange={setSql}
        />
      )}
      {error && (
        <div style={{ padding: "8px 12px", color: "#b00020", background: "#fdecea" }}>
          {error}
        </div>
      )}
      <div
        ref={gridWrapRef}
        style={{ height: layout.height, width: "100%", position: "relative" }}
      >
        {columns.length > 0 && gridWidth > 0 && layout.height > 0 && (
          <DataEditor
            columns={gridColumns}
            rows={layout.rows}
            getCellContent={getCellContent}
            onColumnResize={onColumnResize}
            getCellsForSelection={true}
            keybindings={{ search: true }}
            width={gridWidth}
            height={layout.height}
            rowHeight={ROW_HEIGHT}
            headerHeight={HEADER_HEIGHT}
            theme={{
              baseFontStyle: "13px",
              headerFontStyle: "bold 13px",
              lineHeight: 1.2,
            }}
          />
        )}
      </div>
      <style>{`
        html, body, #root { margin: 0; height: 100%; min-height: ${shellMinHeight}px; }
        .spinner { display: inline-block; animation: spin 1s linear infinite; }
        @keyframes spin { to { transform: rotate(360deg); } }
      `}</style>
    </div>
  );
}
