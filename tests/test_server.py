from __future__ import annotations

from pathlib import Path

import duckdb
import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from sqlnow_mcp.db import DuckDBSession
from sqlnow_mcp.server import build_local_server


@pytest.fixture
def mcp_server(data_dir: Path) -> object:
    session = DuckDBSession(data_dir=data_dir, allow_external=True)
    return build_local_server(session)


async def _call(client: Client, name: str, arguments: dict | None = None):
    return await client.call_tool(name, arguments or {})


@pytest.mark.asyncio
async def test_list_databases(mcp_server, data_dir: Path) -> None:
    db_path = data_dir / "demo.db"
    duckdb.connect(str(db_path)).close()

    async with Client(mcp_server) as client:
        result = await _call(client, "list_databases")
        assert result.is_error is False
        names = {db["name"] for db in result.data}
        assert "demo" in names


@pytest.mark.asyncio
async def test_create_database(mcp_server, data_dir: Path) -> None:
    async with Client(mcp_server) as client:
        result = await _call(client, "create_database", {"db_name": "fresh"})
        assert result.is_error is False
        assert result.data["name"] == "fresh"
        assert (data_dir / "fresh.db").is_file()

        list_result = await _call(client, "list_databases")
        assert "fresh" in {db["name"] for db in list_result.data}


@pytest.mark.asyncio
async def test_session_persistence(mcp_server, data_dir: Path) -> None:
    db_path = data_dir / "demo.db"
    con = duckdb.connect(str(db_path))
    con.execute("CREATE TABLE t (id INTEGER)")
    con.close()

    async with Client(mcp_server) as client:
        use_result = await _call(client, "use_database", {"db_name": "demo"})
        assert use_result.is_error is False
        assert "t" in use_result.data["tables"]

        tables_result = await _call(client, "list_tables")
        assert tables_result.is_error is False
        table_names = {t["name"] for t in tables_result.data}
        assert "t" in table_names


@pytest.mark.asyncio
async def test_use_memory_attach_and_query(mcp_server, data_dir: Path) -> None:
    csv_path = data_dir / "items.csv"
    csv_path.write_text("id,name\n1,alpha\n", encoding="utf-8")

    async with Client(mcp_server) as client:
        mem = await _call(client, "use_memory")
        assert mem.data == {"status": "ok", "in_memory": True}

        attach = await _call(
            client,
            "attach_file",
            {"path": str(csv_path), "name": "items", "mode": "view"},
        )
        assert attach.is_error is False
        assert attach.data["name"] == "items"

        query = await _call(client, "run_query", {"sql": "SELECT * FROM items"})
        assert query.is_error is False
        assert query.data["columns"] == ["id", "name"]
        assert query.data["rows"] == [{"id": "1", "name": "alpha"}]


@pytest.mark.asyncio
async def test_use_database_missing_raises(mcp_server) -> None:
    async with Client(mcp_server) as client:
        with pytest.raises(ToolError, match="Database not found"):
            await _call(client, "use_database", {"db_name": "missing"})


@pytest.mark.asyncio
async def test_list_tables_without_connection_raises(mcp_server) -> None:
    async with Client(mcp_server) as client:
        with pytest.raises(ToolError, match="No active database connection"):
            await _call(client, "list_tables")


@pytest.mark.asyncio
async def test_attach_file_rejects_outside_paths(mcp_server, data_dir: Path) -> None:
    outside = data_dir.parent / "outside.csv"
    outside.write_text("a\n1\n", encoding="utf-8")

    async with Client(mcp_server) as client:
        await _call(client, "use_memory")
        with pytest.raises(ToolError, match="Path not allowed"):
            await _call(client, "attach_file", {"path": str(outside)})


@pytest.mark.asyncio
async def test_current_database(mcp_server) -> None:
    async with Client(mcp_server) as client:
        result = await _call(client, "current_database")
        assert result.data["name"] is None
        assert result.data["in_memory"] is False

        await _call(client, "use_memory")
        current = await _call(client, "current_database")
        assert current.data["in_memory"] is True


@pytest.mark.asyncio
async def test_profile_and_value_counts(mcp_server) -> None:
    async with Client(mcp_server) as client:
        await _call(client, "use_memory")
        await _call(
            client,
            "execute_sql",
            {
                "sql": (
                    "CREATE TABLE colors AS SELECT * FROM "
                    "(VALUES ('red'), ('red'), ('blue')) t(c)"
                )
            },
        )

        profile = await _call(client, "profile_table", {"table_name": "colors"})
        assert profile.data["row_count"] == 3
        assert profile.data["sampled"] is False

        counts = await _call(
            client,
            "value_counts",
            {"table_name": "colors", "column_name": "c"},
        )
        assert len(counts.data["rows"]) == 2


@pytest.mark.asyncio
async def test_describe_table(mcp_server) -> None:
    async with Client(mcp_server) as client:
        await _call(client, "use_memory")
        await _call(
            client,
            "execute_sql",
            {"sql": "CREATE TABLE t (id INTEGER, name VARCHAR)"},
        )
        result = await _call(client, "describe_table", {"table_name": "t"})
        col_names = {c["name"] for c in result.data["columns"]}
        assert col_names == {"id", "name"}


@pytest.mark.asyncio
async def test_sample_table(mcp_server) -> None:
    async with Client(mcp_server) as client:
        await _call(client, "use_memory")
        await _call(
            client,
            "execute_sql",
            {"sql": "CREATE TABLE nums AS SELECT * FROM range(5)"},
        )
        result = await _call(client, "sample_table", {"table_name": "nums", "n": 3})
        assert len(result.data["rows"]) == 3


@pytest.mark.asyncio
async def test_run_query_json_returns_rows_without_viewer(mcp_server) -> None:
    async with Client(mcp_server) as client:
        await _call(client, "use_memory")
        await _call(
            client,
            "execute_sql",
            {"sql": "CREATE TABLE t AS SELECT * FROM (VALUES (1, 'a'), (2, 'b')) v(id, name)"},
        )
        result = await _call(
            client,
            "run_query_json",
            {"sql": "SELECT * FROM t ORDER BY id"},
        )
        assert result.is_error is False
        assert result.data["columns"] == ["id", "name"]
        assert result.data["rows"] == [{"id": "1", "name": "a"}, {"id": "2", "name": "b"}]
        assert "query_id" not in result.data
        assert result.content
        assert '"rows"' in result.content[0].text
        assert '"name":"a"' in result.content[0].text.replace(" ", "")


@pytest.mark.asyncio
async def test_run_query_json_rejects_mutating_sql(mcp_server) -> None:
    async with Client(mcp_server) as client:
        await _call(client, "use_memory")
        with pytest.raises(ToolError, match="execute_sql"):
            await _call(
                client,
                "run_query_json",
                {"sql": "CREATE TABLE items (id INTEGER)"},
            )
