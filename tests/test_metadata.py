from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from sqlnow_mcp.db import DuckDBSession
from sqlnow_mcp.metadata import (
    ColumnMeta,
    DatasetMeta,
    MetadataContext,
    TableMeta,
    build_metadata_template,
    generate_stats,
    load_metadata,
    load_stats,
    validate_metadata,
    write_stats,
)


@pytest.fixture
def metadata_yaml(tmp_path: Path) -> Path:
    path = tmp_path / "metadata.yaml"
    path.write_text(
        """
title: "Global Energy Monitor — Power Plant Tracker"
short_name: "GEM Power Plants"
description: "Read-only GEM plant data."
welcome: "This is Global Energy Monitor's power plant data."
source: "Global Energy Monitor"
license: "CC BY 4.0"
version: "2026-Q1"
updated: "2026-04-30"

example_questions:
  - "Which countries added the most coal capacity since 2020?"
  - "Show operating solar plants in India over 100 MW"

explore:
  - table: plants
    summary: "One row per power plant"
    hint: "Filter by status and primary_fuel"

tables:
  plants:
    description: "Core fact table."
    scope: "Public plants as of snapshot date"
    completeness: "capacity_mw: ~95%"
    known_issues: "Some legacy plants lack status updates"
    columns:
      status:
        description: "Operating lifecycle status"
        values:
          operating: "Currently generating"
          retired: "Permanently shut down"
      capacity_mw:
        description: "Installed capacity"
        units: "MW"
  country_capacity:
    description: "Aggregated MW by country."
""",
        encoding="utf-8",
    )
    return path


@pytest.fixture
def stats_json(tmp_path: Path) -> Path:
    path = tmp_path / "stats.json"
    path.write_text(
        """
{
  "generated_at": "2026-04-30T12:00:00Z",
  "tables": {
    "plants": {
      "row_count": 1234,
      "sampled": false,
      "columns": {
        "status": {
          "null_pct": 2.1
        },
        "capacity_mw": {
          "null_pct": 5.0,
          "min": 0,
          "max": 6000
        }
      }
    }
  }
}
""",
        encoding="utf-8",
    )
    return path


@pytest.fixture
def publish_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "gem.db"
    con = duckdb.connect(str(db_path))
    con.execute(
        """
        CREATE TABLE plants AS
        SELECT * FROM (VALUES
            ('operating', 500.0),
            ('retired', 100.0)
        ) t(status, capacity_mw)
        """
    )
    con.execute(
        """
        CREATE TABLE country_capacity AS
        SELECT * FROM (VALUES ('US', 1000.0), ('IN', 800.0)) t(country, capacity_mw)
        """
    )
    con.close()
    return db_path


@pytest.fixture
def publish_session(publish_db: Path) -> DuckDBSession:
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
    return session


def test_column_meta_from_string_and_object() -> None:
    assert ColumnMeta.from_yaml("A simple description").description == "A simple description"
    col = ColumnMeta.from_yaml(
        {"description": "Status code", "values": {"1": "Open"}, "units": "MW"}
    )
    assert col.description == "Status code"
    assert col.values == {"1": "Open"}
    assert col.units == "MW"


def test_load_metadata(metadata_yaml: Path) -> None:
    meta = load_metadata(metadata_yaml)
    assert meta.title.startswith("Global Energy Monitor")
    assert meta.short_name == "GEM Power Plants"
    assert len(meta.example_questions) == 2
    assert meta.explore[0].table == "plants"
    assert meta.tables["plants"].columns["status"].values["operating"] == "Currently generating"


def test_load_stats(stats_json: Path) -> None:
    stats = load_stats(stats_json)
    assert stats is not None
    assert stats.generated_at == "2026-04-30T12:00:00Z"
    assert stats.tables["plants"].row_count == 1234
    assert stats.tables["plants"].columns["status"].null_pct == 2.1


def test_enrich_table_list(metadata_yaml: Path, publish_session: DuckDBSession) -> None:
    meta = load_metadata(metadata_yaml)
    ctx = MetadataContext(meta)
    tables = ctx.enrich_table_list(publish_session.list_tables())
    plants = next(t for t in tables if t["name"] == "plants")
    assert plants["description"] == "Core fact table."
    assert plants["explore_summary"] == "One row per power plant"


def test_enrich_table_describe(
    metadata_yaml: Path,
    stats_json: Path,
    publish_session: DuckDBSession,
) -> None:
    meta = load_metadata(metadata_yaml)
    stats = load_stats(stats_json)
    ctx = MetadataContext(meta, stats)
    table = publish_session.describe_table("plants")
    enriched = ctx.enrich_table_describe(table)
    assert enriched["scope"] == "Public plants as of snapshot date"
    assert enriched["row_count"] == 1234
    status = next(c for c in enriched["columns"] if c["name"] == "status")
    assert status["description"] == "Operating lifecycle status"
    assert status["stats"]["null_pct"] == 2.1


def test_build_server_instructions(metadata_yaml: Path) -> None:
    meta = load_metadata(metadata_yaml)
    ctx = MetadataContext(meta)
    text = ctx.build_server_instructions()
    assert "GEM Power Plants" in text
    assert "Global Energy Monitor's power plant data" in text
    assert "Which countries added the most coal capacity" in text
    assert "plants:" in text


def test_validate_metadata_warnings(metadata_yaml: Path, publish_session: DuckDBSession) -> None:
    meta = load_metadata(metadata_yaml)
    broken = DatasetMeta(
        title=meta.title,
        short_name=meta.short_name,
        tables={
            **meta.tables,
            "missing_table": TableMeta(description="Not in the database"),
        },
    )
    report = validate_metadata(broken, publish_session, strict=False)
    warnings = {issue.message for issue in report.warnings}
    assert any("missing_table" in message for message in warnings)


def test_database_info(metadata_yaml: Path, publish_session: DuckDBSession) -> None:
    meta = load_metadata(metadata_yaml)
    ctx = MetadataContext(meta)
    info = ctx.database_info(publish_session.list_tables())
    assert info["title"].startswith("Global Energy Monitor")
    assert info["example_questions"]
    assert any(entry["name"] == "plants" for entry in info["tables"])


def test_build_metadata_template(publish_db: Path) -> None:
    session = DuckDBSession(data_dir=publish_db.parent)
    session.use_database(publish_db.stem)
    text = build_metadata_template(session)
    assert "plants:" in text
    assert "country_capacity:" in text

    path = publish_db.parent / "generated.yaml"
    path.write_text(text, encoding="utf-8")
    meta = load_metadata(path)
    assert meta.tables["plants"].columns["status"].description


def test_generate_stats(publish_db: Path) -> None:
    session = DuckDBSession(data_dir=publish_db.parent)
    session.use_database(publish_db.stem)
    stats = generate_stats(session)
    assert stats.generated_at
    assert "plants" in stats.tables
    plants = stats.tables["plants"]
    assert plants.row_count == 2
    assert plants.sampled is False
    assert plants.columns["status"].null_pct == 0.0
    assert plants.columns["capacity_mw"].max == 500.0

    out_path = publish_db.parent / "stats.json"
    write_stats(out_path, stats)
    reloaded = load_stats(out_path)
    assert reloaded is not None
    assert reloaded.tables["plants"].row_count == 2
