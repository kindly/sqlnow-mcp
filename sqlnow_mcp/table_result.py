from __future__ import annotations

import json
from typing import Any

MAX_CELL_CHARS = 100
MAX_ROW_BYTES = 1_000_000
MAX_TOOL_PAYLOAD_BYTES = 950_000


class TablePayloadError(Exception):
    """Tabular MCP payload could not be built within size limits."""


def truncate_cell(value: str, max_chars: int = MAX_CELL_CHARS) -> str:
    if len(value) <= max_chars:
        return value
    return value[:max_chars] + "…"


def row_json_bytes(row: dict[str, str]) -> int:
    return len(json.dumps(row, ensure_ascii=False).encode("utf-8"))


def payload_json_bytes(payload: dict[str, Any]) -> int:
    return len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def prepare_row(cells: dict[str, Any]) -> dict[str, str]:
    """Ensure a row fits the 1MB per-row limit, truncating cells when needed."""
    normalized = {k: "" if v is None else str(v) for k, v in cells.items()}
    if row_json_bytes(normalized) <= MAX_ROW_BYTES:
        return normalized

    truncated = {k: truncate_cell(v) for k, v in normalized.items()}
    if row_json_bytes(truncated) <= MAX_ROW_BYTES:
        return truncated

    raise TablePayloadError(
        "Row is too big: exceeds 1MB even after truncating column values to "
        f"{MAX_CELL_CHARS} characters"
    )


def prepare_rows(rows: list[dict[str, Any]]) -> list[dict[str, str]]:
    return [prepare_row(row) for row in rows]


def fit_table_response(payload: dict[str, Any]) -> dict[str, Any]:
    """Truncate oversized rows and shrink the page to fit the MCP tool payload limit."""
    rows_in = payload.get("rows")
    if not rows_in:
        return payload

    prepared = prepare_rows(list(rows_in))
    base = {k: v for k, v in payload.items() if k != "rows"}
    kept: list[dict[str, str]] = []

    for row in prepared:
        trial = {**base, "rows": kept + [row]}
        size = payload_json_bytes(trial)
        if size <= MAX_TOOL_PAYLOAD_BYTES:
            kept.append(row)
        elif not kept:
            if size <= MAX_ROW_BYTES:
                kept.append(row)
            else:
                raise TablePayloadError(
                    "Row is too big: a single row exceeds the MCP tool response limit"
                )
            break
        else:
            break

    out = {**payload, "rows": kept}
    if len(kept) < len(prepared):
        out["has_more"] = True
        if "complete" in out:
            out["complete"] = False
        if out.get("query_id"):
            out["loading"] = True
    return out


def table_from_headers_rows(
    headers: list[str],
    rows: list[list[Any]],
    *,
    title: str | None = None,
    types: list[str] | None = None,
    complete: bool = True,
    loading: bool = False,
    **extra: Any,
) -> dict[str, Any]:
    columns = list(headers)
    record_rows = [dict(zip(columns, row, strict=True)) for row in rows]
    payload: dict[str, Any] = {
        "columns": columns,
        "rows": record_rows,
        "complete": complete,
        "loading": loading,
    }
    if title is not None:
        payload["title"] = title
    if types is not None:
        payload["types"] = list(types)
    payload.update(extra)
    return payload


def table_from_records(
    columns: list[str],
    records: list[dict[str, Any]],
    *,
    title: str | None = None,
    types: list[str] | None = None,
    complete: bool = True,
    **extra: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "columns": list(columns),
        "rows": list(records),
        "complete": complete,
        "loading": False,
    }
    if title is not None:
        payload["title"] = title
    if types is not None:
        payload["types"] = list(types)
    payload.update(extra)
    return payload


def _format_count(n: int) -> str:
    return f"{n:,}"


def table_summary_text(payload: dict[str, Any]) -> str:
    columns = payload.get("columns") or []
    rows = payload.get("rows") or []
    n_cols = len(columns)
    n_preview = len(rows)
    total_rows = payload.get("total_rows")
    row_cap = payload.get("row_cap")
    query_id = payload.get("query_id")
    title = payload.get("title")
    has_more = payload.get("has_more")
    complete = payload.get("complete", True)
    capped = payload.get("capped")

    if query_id is not None and total_rows is not None:
        viewer_limit = int(row_cap) if row_cap is not None else total_rows
        rows_in_viewer = min(total_rows, viewer_limit)
        is_partial = bool(
            has_more or not complete or n_preview < rows_in_viewer
        )
        if is_partial:
            remaining = max(rows_in_viewer - n_preview, 0)
            lines = [
                "Interactive table result (preview only — not the full export).",
                (
                    f"Query matched {_format_count(total_rows)} row(s)"
                    f" across {n_cols} column(s)."
                ),
                (
                    f"This tool response includes {_format_count(n_preview)} preview "
                    f"row(s) only."
                ),
                (
                    f"The table viewer automatically loads "
                    f"{_format_count(remaining)} more row(s) in the background"
                    if remaining
                    else "The table viewer may load additional rows in the background"
                ),
            ]
            if total_rows > viewer_limit:
                lines.append(
                    f"Viewer row cap: {_format_count(viewer_limit)} "
                    f"(query matched {_format_count(total_rows)})."
                )
            lines.append(
                f"When reporting result size, use total_rows={total_rows} — "
                f"not {n_preview}."
            )
            if capped:
                lines.append(f"Viewer stopped at the {_format_count(viewer_limit)} row cap.")
            return " ".join(lines)

        return (
            f"Complete interactive table result: {n_cols} column(s), "
            f"{_format_count(total_rows)} row(s) (all rows returned)."
        )

    parts = [f"{n_cols} column(s)", f"{_format_count(n_preview)} row(s)"]
    if title:
        parts.append(f"source: {title}")
    if capped and row_cap is not None:
        parts.append(f"row cap {_format_count(int(row_cap))} reached")
    return "; ".join(parts) + "."


def normalize_select_query(data: dict[str, Any], *, limit: int) -> dict[str, Any]:
    headers = data.get("headers") or []
    types = data.get("types") or []
    rows = data.get("rows") or []
    n = len(rows)
    return table_from_headers_rows(
        headers,
        rows,
        types=types,
        complete=True,
        row_count=n,
        limit=limit,
        truncated=bool(limit and n >= limit),
    )


def normalize_sample_table(data: dict[str, Any]) -> dict[str, Any]:
    records = data.get("rows") or []
    extra: dict[str, Any] = {}
    if data.get("sql"):
        extra["sql"] = data["sql"]
    if not records:
        return table_from_records([], [], title=data.get("table"), complete=True, **extra)
    columns = list(records[0].keys())
    return table_from_records(
        columns,
        records,
        title=data.get("table"),
        complete=True,
        **extra,
    )


def normalize_value_counts(data: dict[str, Any]) -> dict[str, Any]:
    records = data.get("rows") or []
    title = data.get("table")
    if data.get("column"):
        title = f"{title}.{data['column']}" if title else str(data["column"])
    extra: dict[str, Any] = {}
    if data.get("sql"):
        extra["sql"] = data["sql"]
    if not records:
        return table_from_records([], [], title=title, complete=True, **extra)
    columns = list(records[0].keys())
    return table_from_records(columns, records, title=title, complete=True, **extra)
