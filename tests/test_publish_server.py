from __future__ import annotations

from pathlib import Path

import duckdb
import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from sqlnow_mcp.config import PublishConfig, create_publish_session
from sqlnow_mcp.db import DuckDBSession, DuckDBSessionError
from sqlnow_mcp.metadata import MetadataContext, load_metadata
from sqlnow_mcp.server import build_publish_server


@pytest.fixture
def metadata_yaml(tmp_path: Path) -> Path:
    path = tmp_path / "metadata.yaml"
    path.write_text(
        """
title: "Global Energy Monitor — Demo"
short_name: "GEM Demo"
description: "Demo publish dataset."
welcome: "This is GEM demo data."
example_questions:
  - "How many plants are operating?"
explore:
  - table: plants
    summary: "Start here"
tables:
  plants:
    description: "One row per plant."
    columns:
      status:
        description: "Plant status"
""",
        encoding="utf-8",
    )
    return path


@pytest.fixture
def publish_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "gem.db"
    con = duckdb.connect(str(db_path))
    con.execute(
        "CREATE TABLE plants AS SELECT * FROM (VALUES ('operating'), ('retired')) t(status)"
    )
    con.close()
    return db_path


@pytest.fixture
def publish_mcp_server(metadata_yaml: Path, publish_db: Path) -> object:
    session = DuckDBSession(
        data_dir=publish_db.parent,
        read_only=True,
        query_timeout_sec=10.0,
    )
    session.open_publish_database(
        publish_db,
        memory_limit="256MiB",
        threads=1,
    )
    meta_ctx = MetadataContext(load_metadata(metadata_yaml))
    return build_publish_server(session, meta_ctx)


@pytest.fixture
def slow_publish_mcp_server(metadata_yaml: Path, publish_db: Path) -> object:
    session = DuckDBSession(
        data_dir=publish_db.parent,
        read_only=True,
        query_timeout_sec=0.5,
    )
    session.open_publish_database(
        publish_db,
        memory_limit="256MiB",
        threads=1,
    )
    meta_ctx = MetadataContext(load_metadata(metadata_yaml))
    return build_publish_server(session, meta_ctx)


async def _call(client: Client, name: str, arguments: dict | None = None):
    return await client.call_tool(name, arguments or {})


@pytest.mark.asyncio
async def test_publish_database_info(publish_mcp_server) -> None:
    async with Client(publish_mcp_server) as client:
        result = await _call(client, "database_info")
        assert result.is_error is False
        assert result.data["short_name"] == "GEM Demo"
        assert result.data["welcome"] == "This is GEM demo data."
        assert result.data["example_questions"] == ["How many plants are operating?"]


@pytest.mark.asyncio
async def test_publish_list_tables_includes_description(publish_mcp_server) -> None:
    async with Client(publish_mcp_server) as client:
        result = await _call(client, "list_tables")
        plants = next(t for t in result.data if t["name"] == "plants")
        assert plants["description"] == "One row per plant."
        assert plants["explore_summary"] == "Start here"


@pytest.mark.asyncio
async def test_publish_describe_table_includes_column_docs(publish_mcp_server) -> None:
    async with Client(publish_mcp_server) as client:
        result = await _call(client, "describe_table", {"table_name": "plants"})
        status = next(c for c in result.data["columns"] if c["name"] == "status")
        assert status["description"] == "Plant status"


@pytest.mark.asyncio
async def test_publish_run_query(publish_mcp_server) -> None:
    async with Client(publish_mcp_server) as client:
        result = await _call(
            client,
            "run_query_json",
            {"sql": "SELECT status, COUNT(*) AS n FROM plants GROUP BY status"},
        )
        assert result.is_error is False
        assert len(result.data["rows"]) == 2


@pytest.mark.asyncio
async def test_publish_rejects_mutating_sql(publish_mcp_server) -> None:
    async with Client(publish_mcp_server) as client:
        with pytest.raises(ToolError, match="SELECT only"):
            await _call(client, "run_query_json", {"sql": "CREATE TABLE evil (id INT)"})


@pytest.mark.asyncio
async def test_publish_query_timeout(slow_publish_mcp_server) -> None:
    async with Client(slow_publish_mcp_server) as client:
        with pytest.raises(ToolError, match="timed out"):
            await _call(
                client,
                "run_query_json",
                {"sql": "SELECT COUNT(*) FROM range(100000000) t1, range(100) t2"},
            )


def test_publish_session_applies_resource_limits(publish_db: Path) -> None:
    session = DuckDBSession(
        data_dir=publish_db.parent,
        read_only=True,
        query_timeout_sec=10.0,
    )
    session.open_publish_database(
        publish_db,
        memory_limit="256MiB",
        threads=1,
    )
    threads = session._run_sql("SELECT current_setting('threads')").fetchone()[0]
    memory = session._run_sql("SELECT current_setting('memory_limit')").fetchone()[0]
    assert int(threads) == 1
    assert "256" in memory and "MiB" in memory


def test_create_publish_session(metadata_yaml: Path, publish_db: Path) -> None:
    session, meta_ctx = create_publish_session(
        PublishConfig(
            db_path=publish_db,
            metadata_path=metadata_yaml,
            memory_limit="256MiB",
            threads=1,
            query_timeout_sec=10.0,
        )
    )
    assert session.read_only is True
    assert session.native_tables_only is True
    assert meta_ctx.meta.short_name == "GEM Demo"
    assert session.list_tables()


def test_publish_rejects_sidecar_attachments(
    metadata_yaml: Path, publish_db: Path
) -> None:
    sidecar = publish_db.with_suffix(".db.json")
    sidecar.write_text(
        '{"attachments": [{"name": "ext", "type": "SQLITE", "connection_string": "x.db"}]}\n',
        encoding="utf-8",
    )

    session = DuckDBSession(
        data_dir=publish_db.parent,
        read_only=True,
        query_timeout_sec=10.0,
    )
    with pytest.raises(DuckDBSessionError, match="does not support attached databases"):
        session.open_publish_database(
            publish_db,
            memory_limit="256MiB",
            threads=1,
        )
