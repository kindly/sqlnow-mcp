from __future__ import annotations

from typing import Any, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.tools.base import ToolResult
from mcp.types import TextContent, ToolAnnotations

from sqlnow_mcp.config import LocalConfig, PublishConfig, create_publish_session, create_session
from sqlnow_mcp.db import DuckDBSession, DuckDBSessionError
from sqlnow_mcp.metadata import MetadataContext
from sqlnow_mcp.table_result import (
    TablePayloadError,
    fit_table_response,
    normalize_sample_table,
    normalize_select_query,
    normalize_value_counts,
    table_summary_text,
)
from sqlnow_mcp.ui import FETCH_PAGE_APP, TABLE_APP, register_table_ui

SERVER_INSTRUCTIONS = """\
sqlnow-mcp: DuckDB session server for data exploration and SQL.

IMPORTANT — choose the SQL tool from the statement keyword (check BEFORE calling):
- execute_sql: CREATE, DROP, ALTER, INSERT, UPDATE, DELETE, COPY, ATTACH, DETACH, \
SET, PRAGMA, and any other DDL/DML
- run_query_json: SELECT and WITH ... SELECT for **small** result sets you need as \
JSON in context (aggregations, counts, spot checks) — not for large exports
- run_query: SELECT and WITH ... SELECT only when the user should see results in \
the interactive table viewer

Never call run_query or run_query_json for CREATE/INSERT/UPDATE/DELETE/DROP/ALTER — \
they will fail. Use execute_sql for those instead.

Schema exploration — do NOT use run_query for this:
- After list_tables(), each table already includes column names and types.
- Call describe_table(table_name) for one table's schema (same column/type info).
- Use profile_table(), value_counts(), or sample_table() to understand data \
distribution before writing SQL.
- Never run run_query("SELECT ... LIMIT 2") (or similar) just to peek at columns \
or sample rows — that opens the table viewer unnecessarily.

When to use each SELECT tool:
- run_query_json(sql, limit?) — smallish results only: validation, aggregations, \
counts, GROUP BY summaries, or a few sample rows. Every row is returned as JSON in \
the tool response (model context). Prefer low limits and aggregate in SQL; do NOT \
use for large result sets.
- run_query(sql) — larger results or when presenting final output the user asked to \
see or should browse in the interactive table viewer (paginated; viewer loads rows)
- sample_table() / value_counts() — small previews shown in the table viewer

Workflow:
1. list_databases() — discover .db files in the data directory
2. create_database(db_name) — create a new empty .db file in the data directory
3. use_database(db_name) or use_memory() — open a session before schema/query tools
4. list_tables() then describe_table() as needed — inspect schema (no SELECT)
5. attach_file() / attach_database() — load external data
6. sample_table(), profile_table(), value_counts() — build context before writing SQL
7. execute_sql() — DDL/DML (schema changes, inserts, updates, deletes)
8. run_query_json() — small SELECT for model-side analysis (full JSON in context)
9. run_query() — larger or user-visible SELECT results (opens table viewer)

run_query() viewer semantics:
- Opens the interactive table viewer in the host.
- structured_content.total_rows is the full query row count.
- structured_content.rows is only a preview sample for the model; the interactive \
table viewer loads remaining rows automatically (fetch_table_page is viewer-only).
- When stating how many rows a query returned, always use total_rows — never \
len(rows) from the tool result.

run_query_json() returns full JSON (columns, types, rows) in the tool result text. \
Use only for smallish results — keep ``limit`` low and aggregate in SQL when \
possible. Large payloads are truncated or rejected; use ``run_query`` for bigger \
result sets the user should browse.

execute_sql() returns a text summary only (no table viewer).

Session state persists across tool calls. Call use_database or use_memory first \
before list_tables, run_query, run_query_json, execute_sql, or other tools that \
need an active connection.
"""


def _call(session: DuckDBSession, fn: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return fn(*args, **kwargs)
    except DuckDBSessionError as exc:
        raise ToolError(str(exc)) from exc


def _prepare_select_json_payload(raw: dict[str, Any], *, limit: int) -> dict[str, Any]:
    payload = normalize_select_query(raw, limit=limit)
    try:
        return fit_table_response(payload)
    except TablePayloadError as exc:
        raise ToolError(str(exc)) from exc


def _table_tool_result(payload: dict[str, Any]) -> ToolResult:
    try:
        payload = fit_table_response(payload)
    except TablePayloadError as exc:
        raise ToolError(str(exc)) from exc
    return ToolResult(
        content=[TextContent(type="text", text=table_summary_text(payload))],
        structured_content=payload,
    )


def build_local_server(session: DuckDBSession) -> FastMCP:
    mcp = FastMCP("sqlnow-mcp", instructions=SERVER_INSTRUCTIONS)
    register_table_ui(mcp)

    @mcp.tool
    def list_databases() -> list[dict[str, Any]]:
        """List all .db files in the data directory."""
        return _call(session, session.list_databases)

    @mcp.tool
    def create_database(db_name: str) -> dict[str, Any]:
        """Create a new empty .db file in the data directory."""
        return _call(session, session.create_database, db_name)

    @mcp.tool
    def current_database() -> dict[str, Any]:
        """Return the active database name, path, and attached sources."""
        return _call(session, session.current_database)

    @mcp.tool
    def use_database(db_name: str) -> dict[str, Any]:
        """Open a named .db file and re-attach saved external connections."""
        return _call(session, session.use_database, db_name)

    @mcp.tool
    def use_memory() -> dict[str, bool | str]:
        """Open an in-memory DuckDB session (scratch work, nothing persists)."""
        _call(session, session.use_memory)
        return {"status": "ok", "in_memory": True}

    @mcp.tool
    def attach_file(
        path: str,
        name: str | None = None,
        mode: Literal["view", "load"] = "view",
    ) -> dict[str, Any]:
        """Attach a CSV, Parquet, JSON, or XLSX file as a view or table."""
        return _call(session, session.attach_file, path, name=name, mode=mode)

    @mcp.tool
    def attach_database(
        connection_string: str,
        name: str,
        tables: list[str] | None = None,
    ) -> dict[str, Any]:
        """Attach an external Postgres, SQLite, or MySQL database."""
        return _call(
            session,
            session.attach_database,
            connection_string,
            name,
            tables=tables,
        )

    @mcp.tool
    def detach_source(name: str) -> dict[str, Any]:
        """Drop an attached file view/table or detach an external database."""
        return _call(session, session.detach_source, name)

    @mcp.tool
    def list_tables() -> list[dict[str, Any]]:
        """List tables with column names and types in the active database.

        Each entry includes ``name`` and ``columns`` (name + type). Use this for
        schema discovery — do NOT run ``run_query("SELECT ... LIMIT n")`` to peek
        at structure. Call ``describe_table(table_name)`` for a single table.
        """
        return _call(session, session.list_tables)

    @mcp.tool
    def describe_table(table_name: str) -> dict[str, Any]:
        """Return column names and types for one table.

        Prefer this (or ``list_tables``) over ``run_query`` with a small LIMIT when
        exploring schema. Does not open the table viewer.
        """
        return _call(session, session.describe_table, table_name)

    @mcp.tool(app=TABLE_APP)
    def sample_table(table_name: str, n: int = 10) -> ToolResult:
        """Return up to n sample rows from a table (opens the table viewer).

        For schema/column types only, use ``list_tables`` or ``describe_table``.
        """
        raw = _call(session, session.sample_table, table_name, n=n)
        return _table_tool_result(normalize_sample_table(raw))

    @mcp.tool
    def profile_table(
        table_name: str,
        sample_threshold: int = 100_000,
    ) -> dict[str, Any]:
        """Profile a table using DuckDB SUMMARIZE (with sampling for large tables)."""
        return _call(
            session,
            session.profile_table,
            table_name,
            sample_threshold=sample_threshold,
        )

    @mcp.tool(app=TABLE_APP)
    def value_counts(
        table_name: str,
        column_name: str,
        limit: int = 20,
    ) -> ToolResult:
        """Return top N value frequencies for a column."""
        raw = _call(
            session,
            session.value_counts,
            table_name,
            column_name,
            limit=limit,
        )
        return _table_tool_result(normalize_value_counts(raw))

    @mcp.tool(
        annotations=ToolAnnotations(
            title="Execute DDL/DML SQL",
            destructiveHint=True,
            idempotentHint=False,
        )
    )
    def execute_sql(sql: str) -> ToolResult:
        """Run DDL/DML that changes schema or data. Do NOT use for SELECT.

        Call this (not run_query) when SQL starts with any of:
        CREATE, DROP, ALTER, INSERT, UPDATE, DELETE, COPY, ATTACH, DETACH, SET, PRAGMA.

        Examples: CREATE TABLE t (...); INSERT INTO t VALUES (...);
        UPDATE t SET ...; DELETE FROM t; DROP TABLE t.

        For SELECT or WITH ... SELECT:
        - ``run_query_json`` — rows for model analysis (no table viewer)
        - ``run_query`` — when the user should see results in the table viewer
        """
        if not DuckDBSession._is_mutating_sql(sql):
            raise ToolError(
                "execute_sql is for DDL/DML only (CREATE, INSERT, UPDATE, DELETE, "
                "DROP, ALTER, etc.). Use run_query_json or run_query for SELECT statements."
            )
        result = _call(session, session.run_mutating_query, sql)
        return ToolResult(
            content=[TextContent(type="text", text=result["message"])],
            structured_content=result,
        )

    @mcp.tool(
        annotations=ToolAnnotations(
            title="Run SELECT query (JSON, no viewer)",
            readOnlyHint=True,
            destructiveHint=False,
        )
    )
    def run_query_json(sql: str, limit: int = 500) -> dict[str, Any]:
        """Run a read-only SELECT and return rows as JSON (no table viewer).

        **For smallish result sets only.** Every row is inlined in the tool response
        (model context). Prefer aggregations, ``COUNT(*)``, ``GROUP BY``, and low
        ``limit`` values — not wide/large exports. For bigger results the user
        should browse, use ``run_query`` instead (paginated table viewer).

        Returns ``columns``, ``types``, ``rows``, ``row_count``, ``limit``, and
        ``truncated``. Use for validation, spot checks, and intermediate analysis
        when the user should NOT see an interactive table. Prefer ``list_tables`` /
        ``describe_table`` for schema.

        Accepts SELECT ... or WITH ... SELECT only. For DDL/DML use ``execute_sql``.
        """
        if DuckDBSession._is_mutating_sql(sql):
            keyword = sql.strip().split(maxsplit=1)[0].upper() if sql.strip() else "?"
            raise ToolError(
                f"SQL starts with {keyword} — use execute_sql for DDL/DML, not "
                "run_query_json. run_query_json accepts SELECT (and WITH ... SELECT) only."
            )
        raw = _call(session, session.run_query, sql, limit=limit)
        return _prepare_select_json_payload(raw, limit=limit)

    @mcp.tool(
        app=TABLE_APP,
        annotations=ToolAnnotations(
            title="Run SELECT query (table viewer)",
            readOnlyHint=True,
            destructiveHint=False,
        ),
    )
    def run_query(sql: str, limit: int = 500) -> ToolResult:
        """Run a SELECT query and open the interactive table viewer for the user.

        Use ONLY when the user asked to see query results or you are presenting
        final output they should browse — especially for larger result sets.
        Do NOT use for schema exploration (``list_tables`` / ``describe_table``)
        or small intermediate checks (``run_query_json`` with a low limit).

        Accepts SELECT ... or WITH ... SELECT only. For DDL/DML use ``execute_sql``.
        """
        if DuckDBSession._is_mutating_sql(sql):
            keyword = sql.strip().split(maxsplit=1)[0].upper() if sql.strip() else "?"
            raise ToolError(
                f"SQL starts with {keyword} — use execute_sql for DDL/DML, not run_query. "
                "run_query accepts SELECT (and WITH ... SELECT) only."
            )
        page = _call(session, session.run_select_query, sql, limit=limit)
        return _table_tool_result(page)

    @mcp.tool(app=FETCH_PAGE_APP)
    def fetch_table_page(
        query_id: str,
        offset: int,
        limit: int = 2_000,
    ) -> ToolResult:
        """Fetch the next page of rows for an in-flight SELECT (table UI only)."""
        page = _call(session, session.fetch_table_page, query_id, offset, limit=limit)
        return _table_tool_result(page)

    return mcp


def build_publish_server(
    session: DuckDBSession,
    meta_ctx: MetadataContext,
) -> FastMCP:
    mcp = FastMCP(
        meta_ctx.meta.server_name,
        instructions=meta_ctx.build_server_instructions(),
    )
    register_table_ui(mcp)

    @mcp.tool
    def database_info() -> dict[str, Any]:
        """Return dataset title, welcome text, example questions, and table index."""
        tables = _call(session, session.list_tables)
        return meta_ctx.database_info(tables)

    @mcp.tool
    def list_tables() -> list[dict[str, Any]]:
        """List tables with column names, types, and metadata descriptions."""
        tables = _call(session, session.list_tables)
        return meta_ctx.enrich_table_list(tables)

    @mcp.tool
    def describe_table(table_name: str) -> dict[str, Any]:
        """Return column schema plus metadata descriptions and precomputed stats."""
        table = _call(session, session.describe_table, table_name)
        return meta_ctx.enrich_table_describe(table)

    @mcp.tool(app=TABLE_APP)
    def value_counts(
        table_name: str,
        column_name: str,
        limit: int = 20,
    ) -> ToolResult:
        """Return top N value frequencies for a column."""
        raw = _call(
            session,
            session.value_counts,
            table_name,
            column_name,
            limit=limit,
        )
        return _table_tool_result(normalize_value_counts(raw))

    @mcp.tool(
        annotations=ToolAnnotations(
            title="Run SELECT query (JSON, no viewer)",
            readOnlyHint=True,
            destructiveHint=False,
        )
    )
    def run_query_json(sql: str, limit: int = 500) -> dict[str, Any]:
        """Run a read-only SELECT and return rows as JSON (no table viewer)."""
        if DuckDBSession._is_mutating_sql(sql):
            keyword = sql.strip().split(maxsplit=1)[0].upper() if sql.strip() else "?"
            raise ToolError(
                f"SQL starts with {keyword} — publish mode accepts SELECT only."
            )
        raw = _call(session, session.run_query, sql, limit=limit)
        return _prepare_select_json_payload(raw, limit=limit)

    @mcp.tool(
        app=TABLE_APP,
        annotations=ToolAnnotations(
            title="Run SELECT query (table viewer)",
            readOnlyHint=True,
            destructiveHint=False,
        ),
    )
    def run_query(sql: str, limit: int = 500) -> ToolResult:
        """Run a SELECT query and open the interactive table viewer."""
        if DuckDBSession._is_mutating_sql(sql):
            keyword = sql.strip().split(maxsplit=1)[0].upper() if sql.strip() else "?"
            raise ToolError(
                f"SQL starts with {keyword} — publish mode accepts SELECT only."
            )
        page = _call(session, session.run_select_query, sql, limit=limit)
        return _table_tool_result(page)

    @mcp.tool(app=FETCH_PAGE_APP)
    def fetch_table_page(
        query_id: str,
        offset: int,
        limit: int = 2_000,
    ) -> ToolResult:
        """Fetch the next page of rows for an in-flight SELECT (table UI only)."""
        page = _call(session, session.fetch_table_page, query_id, offset, limit=limit)
        return _table_tool_result(page)

    return mcp


def run_publish_server(cfg: PublishConfig) -> None:
    session, meta_ctx = create_publish_session(cfg)
    mcp = build_publish_server(session, meta_ctx)
    if cfg.transport == "stdio":
        mcp.run(transport=cfg.transport)
    else:
        mcp.run(
            transport=cfg.transport,
            host=cfg.host,
            port=cfg.port,
        )


def run_local_server(cfg: LocalConfig) -> None:
    session = create_session(cfg)
    mcp = build_local_server(session)
    if cfg.transport == "stdio":
        mcp.run(transport=cfg.transport)
    else:
        mcp.run(
            transport=cfg.transport,
            host=cfg.host,
            port=cfg.port,
        )
