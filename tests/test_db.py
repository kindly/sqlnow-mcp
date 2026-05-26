import json
import sqlite3
from pathlib import Path

import duckdb
import pytest

from sqlnow_mcp.db import DuckDBSession, DuckDBSessionError


def test_extensions_loaded(session: DuckDBSession) -> None:
    result = session.run_query(
        "SELECT extension_name FROM duckdb_extensions() WHERE loaded ORDER BY 1"
    )
    names = {row[0] for row in result["rows"]}
    for ext in ("parquet", "httpfs", "postgres_scanner", "sqlite_scanner", "mysql_scanner"):
        assert ext in names


def test_list_and_use_database(data_dir: Path) -> None:
    db_path = data_dir / "demo.db"
    duckdb.connect(str(db_path)).execute("CREATE TABLE t (id INTEGER)").close()

    session = DuckDBSession(data_dir=data_dir)
    dbs = session.list_databases()
    assert len(dbs) == 1
    assert dbs[0]["name"] == "demo"

    info = session.use_database("demo")
    assert info["name"] == "demo"
    assert session.current_database()["name"] == "demo"


def test_create_database(data_dir: Path) -> None:
    session = DuckDBSession(data_dir=data_dir)
    result = session.create_database("new_app")
    db_path = data_dir / "new_app.db"

    assert result == {"name": "new_app", "path": str(db_path)}
    assert db_path.is_file()
    assert session.list_databases()[0]["name"] == "new_app"

    with pytest.raises(DuckDBSessionError, match="already exists"):
        session.create_database("new_app")

    with pytest.raises(DuckDBSessionError, match="Invalid database name"):
        session.create_database("../escape")


def test_attach_file_csv_and_parquet(data_dir: Path, session: DuckDBSession) -> None:
    csv_path = data_dir / "items.csv"
    csv_path.write_text("id,name\n1,alpha\n2,beta\n", encoding="utf-8")

    session.attach_file(str(csv_path), name="items", mode="view")
    tables = session.list_tables()
    assert any(t["name"] == "items" for t in tables)

    parquet_path = data_dir / "items.parquet"
    session.run_query(
        f"COPY (SELECT * FROM read_csv('{csv_path}', header=true)) TO '{parquet_path}' (FORMAT parquet)"
    )
    session.attach_file(str(parquet_path), name="items_pq", mode="load")
    tables = session.list_tables()
    assert any(t["name"] == "items_pq" for t in tables)


def test_sidecar_round_trip(data_dir: Path) -> None:
    db_path = data_dir / "main.db"
    duckdb.connect(str(db_path)).close()
    sidecar = data_dir / "main.db.json"
    sidecar.write_text(
        json.dumps(
            {
                "attachments": [
                    {
                        "name": "missing_pg",
                        "type": "POSTGRES",
                        "connection_string": "postgresql://invalid:5432/nope",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    session = DuckDBSession(data_dir=data_dir, allow_external=True)
    info = session.use_database("main")
    assert info["failed_attachments"]
    assert info["failed_attachments"][0]["name"] == "missing_pg"


def test_run_mutating_query_insert(session: DuckDBSession) -> None:
    session.run_mutating_query("CREATE TABLE nums (n INTEGER)")
    result = session.run_mutating_query("INSERT INTO nums VALUES (1), (2), (3)")
    assert result["ok"] is True
    assert result["rows_affected"] == 3
    assert "3 row" in result["message"]


def test_run_query_limit(session: DuckDBSession) -> None:
    session.run_query("CREATE TABLE nums AS SELECT * FROM range(10)")
    result = session.run_query("SELECT * FROM nums ORDER BY 1", limit=3)
    assert result["headers"] == ["range"]
    assert len(result["rows"]) == 3


def test_profile_table(session: DuckDBSession) -> None:
    session.run_query("CREATE TABLE small AS SELECT i AS x FROM range(5) i")
    profile = session.profile_table("small")
    assert profile["sampled"] is False
    assert profile["row_count"] == 5
    assert profile["profile"]


def test_detach_source(session: DuckDBSession, data_dir: Path) -> None:
    csv_path = data_dir / "tmp.csv"
    csv_path.write_text("a\n1\n", encoding="utf-8")
    session.attach_file(str(csv_path), name="tmp", mode="view")
    session.detach_source("tmp")
    assert not any(t["name"] == "tmp" for t in session.list_tables())


def test_attach_file_rejects_outside_paths(data_dir: Path, session: DuckDBSession) -> None:
    outside = data_dir.parent / "outside.csv"
    outside.write_text("a\n1\n", encoding="utf-8")
    with pytest.raises(DuckDBSessionError, match="Path not allowed"):
        session.attach_file(str(outside))


def test_attach_database_writes_sidecar(data_dir: Path) -> None:
    db_path = data_dir / "app.db"
    attach_db = data_dir / "ext.db"
    duckdb.connect(str(db_path)).close()
    con = sqlite3.connect(str(attach_db))
    con.execute("CREATE TABLE t (id INT)")
    con.close()

    session = DuckDBSession(data_dir=data_dir, allow_external=True)
    session.use_database("app")
    session.attach_database(f"sqlite://{attach_db}", "ext")

    sidecar = json.loads((data_dir / "app.db.json").read_text(encoding="utf-8"))
    assert sidecar["attachments"][0]["name"] == "ext"

    session2 = DuckDBSession(data_dir=data_dir, allow_external=True)
    info = session2.use_database("app")
    assert info["attachments"][0]["name"] == "ext"
    assert any(t["name"].startswith("ext.") for t in session2.list_tables())


def test_value_counts(session: DuckDBSession) -> None:
    session.run_query("CREATE TABLE colors AS SELECT * FROM (VALUES ('red'), ('red'), ('blue')) t(c)")
    result = session.value_counts("colors", "c", limit=5)
    assert len(result["rows"]) == 2


def test_attach_file_json_jsonl_xlsx(data_dir: Path, session: DuckDBSession) -> None:
    json_path = data_dir / "records.json"
    json_path.write_text('[{"id": 1, "name": "alpha"}, {"id": 2, "name": "beta"}]', encoding="utf-8")
    session.attach_file(str(json_path), name="records", mode="view")
    assert any(t["name"] == "records" for t in session.list_tables())

    jsonl_path = data_dir / "lines.jsonl"
    jsonl_path.write_text('{"id": 1, "tag": "x"}\n{"id": 2, "tag": "y"}\n', encoding="utf-8")
    session.attach_file(str(jsonl_path), name="lines", mode="load")
    assert any(t["name"] == "lines" for t in session.list_tables())

    xlsx_path = data_dir / "sheet.xlsx"
    duckdb.connect().execute(
        f"INSTALL excel; LOAD excel; COPY (SELECT 10 AS id, 'z' AS label) TO '{xlsx_path}' (FORMAT xlsx)"
    ).close()
    session.attach_file(str(xlsx_path), name="sheet", mode="view")
    assert any(t["name"] == "sheet" for t in session.list_tables())


def test_timestamptz_columns(session: DuckDBSession) -> None:
    session.run_query(
        "CREATE TABLE ts AS SELECT TIMESTAMPTZ '2020-01-01 12:00:00+00' AS tstz"
    )
    result = session.run_query("SELECT * FROM ts")
    assert result["rows"] == [["2020-01-01 12:00:00+00:00"]]

    page = session.run_select_query("SELECT * FROM ts")
    assert page["rows"] == [{"tstz": "2020-01-01 12:00:00+00:00"}]
