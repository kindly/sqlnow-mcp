from __future__ import annotations

from pathlib import Path

import duckdb
import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from sqlnow_mcp.db import DuckDBSession, MAX_ROWS
from sqlnow_mcp.server import build_local_server
from sqlnow_mcp.ui import TABLE_URI, load_table_html


def test_load_table_html() -> None:
    html = load_table_html()
    assert "<html" in html.lower()


@pytest.mark.asyncio
async def test_table_resource(mcp_server) -> None:
    async with Client(mcp_server) as client:
        result = await client.read_resource(TABLE_URI)
        assert result
        text = result[0].text if hasattr(result[0], "text") else str(result[0])
        assert "<html" in text.lower()


@pytest.mark.asyncio
async def test_tabular_tools_have_ui_meta(mcp_server) -> None:
    async with Client(mcp_server) as client:
        tools = await client.list_tools()
        by_name = {t.name: t for t in tools}
        for name in ("run_query", "sample_table", "value_counts"):
            assert by_name[name].meta is not None
            assert by_name[name].meta.get("ui", {}).get("resourceUri") == TABLE_URI
        assert "resourceUri" not in (by_name["run_query_json"].meta or {}).get("ui", {})
        assert "resourceUri" not in (by_name["execute_sql"].meta or {}).get("ui", {})
        assert by_name["fetch_table_page"].meta["ui"]["visibility"] == ["app"]
        assert "resourceUri" not in (by_name["profile_table"].meta or {}).get("ui", {})

        execute = by_name["execute_sql"]
        run = by_name["run_query"]
        assert execute.description is not None
        assert run.description is not None
        assert "CREATE" in execute.description
        assert "SELECT" in run.description
        assert "execute_sql" in run.description or "Do NOT" in run.description
        assert execute.annotations is not None
        assert execute.annotations.destructiveHint is True
        assert run.annotations is not None
        assert run.annotations.readOnlyHint is True


@pytest.mark.asyncio
async def test_execute_sql_mutating_returns_message(mcp_server) -> None:
    async with Client(mcp_server) as client:
        await client.call_tool("use_memory", {})
        result = await client.call_tool(
            "execute_sql",
            {"sql": "CREATE TABLE items (id INTEGER, name VARCHAR)"},
        )
        assert result.is_error is False
        assert result.data["ok"] is True
        assert result.data["message"]
        assert "query_id" not in result.data


@pytest.mark.asyncio
async def test_run_query_rejects_mutating_sql(mcp_server) -> None:
    async with Client(mcp_server) as client:
        await client.call_tool("use_memory", {})
        with pytest.raises(ToolError, match="execute_sql"):
            await client.call_tool(
                "run_query",
                {"sql": "CREATE TABLE items (id INTEGER, name VARCHAR)"},
            )


@pytest.mark.asyncio
async def test_run_query_returns_columns(mcp_server) -> None:
    async with Client(mcp_server) as client:
        await client.call_tool("use_memory", {})
        result = await client.call_tool(
            "run_query", {"sql": "SELECT * FROM (VALUES (1, 'a')) t(id, name)"}
        )
        assert result.is_error is False
        data = result.data
        assert "columns" in data
        assert data["columns"] == ["id", "name"]
        assert data["rows"][0]["name"] == "a"
        assert data["total_rows"] == 1
        assert "query_id" in data
        assert data["sql"] == "SELECT * FROM (VALUES (1, 'a')) t(id, name)"


@pytest.mark.asyncio
async def test_fetch_table_page_app_only(mcp_server) -> None:
    async with Client(mcp_server) as client:
        await client.call_tool("use_memory", {})
        first = await client.call_tool(
            "run_query",
            {"sql": "SELECT i AS n FROM range(2500) t(i)"},
        )
        query_id = first.data["query_id"]
        page = await client.call_tool(
            "fetch_table_page",
            {"query_id": query_id, "offset": 500, "limit": 1000},
        )
        assert len(page.data["rows"]) == 1000


def test_run_select_query_paging(session: DuckDBSession) -> None:
    session.run_query("CREATE TABLE big AS SELECT * FROM range(1200)")
    result = session.run_select_query("SELECT * FROM big", limit=500)
    assert result["query_id"]
    assert result["total_rows"] == 1200
    assert len(result["rows"]) == 500
    assert result["has_more"] is True

    page = session.fetch_table_page(result["query_id"], offset=500, limit=700)
    assert len(page["rows"]) == 700
    assert page["complete"] is True


def test_fetch_table_page_unknown_id(session: DuckDBSession) -> None:
    from sqlnow_mcp.db import DuckDBSessionError

    with pytest.raises(DuckDBSessionError, match="Unknown query_id"):
        session.fetch_table_page("deadbeef", offset=0)


def test_row_cap(session: DuckDBSession) -> None:
    # Keep test fast: cap logic uses offset/limit, not full 100k rows
    session.run_query("CREATE TABLE cap AS SELECT * FROM range(1500)")
    result = session.run_select_query("SELECT * FROM cap", limit=100)
    assert len(result["rows"]) == 100
    total = 100
    query_id = result["query_id"]
    while True:
        chunk = session.fetch_table_page(query_id, offset=total, limit=500)
        total += len(chunk["rows"])
        if chunk["complete"]:
            assert total == 1500
            break
        assert total <= MAX_ROWS
