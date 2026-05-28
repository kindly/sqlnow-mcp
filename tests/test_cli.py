import json
import sqlite3
from pathlib import Path

import duckdb

from click.testing import CliRunner

from sqlnow_mcp.cli import cli


def test_list_databases(tmp_path: Path) -> None:
    (tmp_path / "a.db").write_bytes(b"")
    runner = CliRunner()
    result = runner.invoke(cli, ["--data-dir", str(tmp_path), "list-databases"])
    assert result.exit_code == 0
    assert "a" in result.output


def test_create_database(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    runner = CliRunner()

    result = runner.invoke(cli, ["--data-dir", str(data_dir), "create-database", "mydb"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["name"] == "mydb"
    assert (data_dir / "mydb.db").is_file()

    result = runner.invoke(cli, ["--data-dir", str(data_dir), "create-database", "mydb"])
    assert result.exit_code != 0
    assert "already exists" in result.output


def test_attach_file_and_query_csv(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    csv_path = data_dir / "items.csv"
    csv_path.write_text("id,name\n1,alpha\n", encoding="utf-8")

    runner = CliRunner()
    db_name = "demo"
    # create empty db by using use-database after touch
    duckdb.connect(str(data_dir / "demo.db")).close()

    result = runner.invoke(
        cli,
        [
            "--data-dir",
            str(data_dir),
            "-d",
            db_name,
            "attach-file",
            str(csv_path),
            "--mode",
            "view",
            "--name",
            "items",
        ],
    )
    assert result.exit_code == 0, result.output

    out_csv = data_dir / "out.csv"
    result = runner.invoke(
        cli,
        [
            "--data-dir",
            str(data_dir),
            "-d",
            db_name,
            "query",
            "SELECT * FROM items",
            "-o",
            str(out_csv),
            "--limit",
            "10",
        ],
    )
    assert result.exit_code == 0, result.output
    assert out_csv.exists()
    text = out_csv.read_text(encoding="utf-8")
    assert "id" in text
    assert "alpha" in text


def test_reject_root_allow_path(tmp_path: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(
        cli,
        ["--data-dir", str(tmp_path), "--allow-path", "/", "list-databases"],
    )
    assert result.exit_code != 0
    assert "unsafe" in result.output.lower()


def test_attach_database_cli(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    main_db = data_dir / "app.db"
    ext_db = data_dir / "ext.db"
    duckdb.connect(str(main_db)).close()
    con = sqlite3.connect(str(ext_db))
    con.execute("CREATE TABLE t (id INT)")
    con.close()

    runner = CliRunner()
    result = runner.invoke(
        cli,
        [
            "--data-dir",
            str(data_dir),
            "--allow-external",
            "-d",
            "app",
            "attach-database",
            f"sqlite://{ext_db}",
            "--name",
            "ext",
        ],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["name"] == "ext"


def test_query_stdout_csv(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    csv_path = data_dir / "items.csv"
    csv_path.write_text("id,name\n1,alpha\n", encoding="utf-8")
    import duckdb
    duckdb.connect(str(data_dir / "demo.db")).close()

    runner = CliRunner()
    runner.invoke(
        cli,
        [
            "--data-dir",
            str(data_dir),
            "-d",
            "demo",
            "attach-file",
            str(csv_path),
            "--name",
            "items",
        ],
    )
    result = runner.invoke(
        cli,
        ["--data-dir", str(data_dir), "-d", "demo", "query", "SELECT * FROM items"],
    )
    assert result.exit_code == 0, result.output
    assert "id,name" in result.output or "id" in result.output
    assert "alpha" in result.output


def test_attach_file_from_home_default_allow_path(tmp_path: Path, monkeypatch) -> None:
    import os
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    file_in_home = home / "downloads" / "data.csv"
    file_in_home.parent.mkdir(parents=True)
    file_in_home.write_text("x\n1\n", encoding="utf-8")
    import duckdb
    duckdb.connect(str(data_dir / "demo.db")).close()

    runner = CliRunner()
    result = runner.invoke(
        cli,
        [
            "--data-dir",
            str(data_dir),
            "-d",
            "demo",
            "attach-file",
            str(file_in_home),
            "--name",
            "data",
        ],
    )
    assert result.exit_code == 0, result.output


def test_generate_metadata(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    con = duckdb.connect(str(data_dir / "gemlive.db"))
    con.execute("CREATE TABLE plants AS SELECT 'operating' AS status")
    con.close()

    runner = CliRunner()
    out_path = data_dir / "metadata.yaml"
    result = runner.invoke(
        cli,
        [
            "--data-dir",
            str(data_dir),
            "-d",
            "gemlive",
            "generate-metadata",
            "-o",
            str(out_path),
            "--title",
            "GEM Plants",
        ],
    )
    assert result.exit_code == 0, result.output
    assert out_path.is_file()
    text = out_path.read_text(encoding="utf-8")
    assert "title: GEM Plants" in text
    assert "plants:" in text
    assert "status:" in text


def test_generate_metadata_excludes_attached_catalog(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    main_db = data_dir / "app.db"
    ext_db = data_dir / "ext.db"
    con = duckdb.connect(str(main_db))
    con.execute("CREATE TABLE native_t AS SELECT 1 AS id")
    con.close()
    con = sqlite3.connect(str(ext_db))
    con.execute("CREATE TABLE ext_t (id INT)")
    con.close()

    runner = CliRunner()
    runner.invoke(
        cli,
        [
            "--data-dir",
            str(data_dir),
            "--allow-external",
            "-d",
            "app",
            "attach-database",
            f"sqlite://{ext_db}",
            "--name",
            "ext",
        ],
    )

    result = runner.invoke(
        cli,
        ["--data-dir", str(data_dir), "-d", "app", "generate-metadata"],
    )
    assert result.exit_code == 0, result.output
    assert "native_t:" in result.output
    assert "ext.ext_t" not in result.output
    assert "ext_t:" not in result.output


def test_generate_stats_cli(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    con = duckdb.connect(str(data_dir / "gemlive.db"))
    con.execute(
        "CREATE TABLE plants AS SELECT * FROM (VALUES ('operating', 500.0)) t(status, capacity_mw)"
    )
    con.close()

    runner = CliRunner()
    out_path = data_dir / "stats.json"
    result = runner.invoke(
        cli,
        [
            "--data-dir",
            str(data_dir),
            "-d",
            "gemlive",
            "generate-stats",
            "-o",
            str(out_path),
        ],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(out_path.read_text(encoding="utf-8"))
    assert payload["tables"]["plants"]["row_count"] == 1
    assert "null_pct" in payload["tables"]["plants"]["columns"]["status"]
