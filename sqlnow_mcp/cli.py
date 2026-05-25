from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from typing import Any

import click

from sqlnow_mcp.db import DuckDBSession, DuckDBSessionError

FORBIDDEN_ALLOW_ROOTS = {Path("/"), Path()}


def _reject_unsafe_allow_paths(paths: tuple[Path, ...]) -> None:
    for path in paths:
        resolved = path.resolve()
        if resolved in FORBIDDEN_ALLOW_ROOTS:
            raise click.ClickException(
                f"Refusing unsafe --allow-path {path!s} (would allow any file on disk)"
            )


def _session_from_ctx(ctx: click.Context) -> DuckDBSession:
    return ctx.ensure_object(dict)["session"]


def _require_database(ctx: click.Context) -> str:
    db = ctx.ensure_object(dict).get("database")
    if not db:
        raise click.ClickException("--database / -d is required for this command")
    return db


def _open_database(session: DuckDBSession, db_name: str) -> dict[str, Any]:
    try:
        return session.use_database(db_name)
    except DuckDBSessionError as exc:
        raise click.ClickException(str(exc)) from exc


@click.group()
@click.option(
    "--data-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=".",
    show_default=True,
    help="Directory containing .db files and attachable data files.",
)
@click.option(
    "--allow-path",
    "allow_paths",
    multiple=True,
    type=click.Path(path_type=Path),
    help="Extra directory allowed for attach-file (repeatable; default: home directory).",
)
@click.option(
    "--allow-external/--no-allow-external",
    default=True,
    show_default=True,
    help="Allow attach-database (Postgres, SQLite, MySQL).",
)
@click.option(
    "--database",
    "-d",
    help="Active database name (without .db extension).",
)
@click.pass_context
def cli(
    ctx: click.Context,
    data_dir: Path,
    allow_paths: tuple[Path, ...],
    allow_external: bool,
    database: str | None,
) -> None:
    """sqlnow-mcp — manage DuckDB sessions, attach files and databases."""
    effective_allow_paths = allow_paths if allow_paths else (Path.home(),)
    _reject_unsafe_allow_paths(effective_allow_paths)
    ctx.ensure_object(dict)["session"] = DuckDBSession(
        data_dir=data_dir,
        allow_paths=effective_allow_paths,
        allow_external=allow_external,
    )
    ctx.ensure_object(dict)["database"] = database


@cli.command("list-databases")
@click.pass_context
def list_databases(ctx: click.Context) -> None:
    """List .db files in data-dir."""
    session = _session_from_ctx(ctx)
    dbs = session.list_databases()
    if not dbs:
        click.echo("No databases found.")
        return
    for db in dbs:
        click.echo(f"{db['name']}\t{db['size_mb']} MB\t{db['last_modified']}")


@cli.command("use-database")
@click.argument("name")
@click.pass_context
def use_database_cmd(ctx: click.Context, name: str) -> None:
    """Open a database and print available tables."""
    session = _session_from_ctx(ctx)
    info = _open_database(session, name)
    click.echo(json.dumps(info, indent=2))


@cli.command("current")
@click.pass_context
def current(ctx: click.Context) -> None:
    """Show session state after opening --database."""
    session = _session_from_ctx(ctx)
    db = _require_database(ctx)
    _open_database(session, db)
    click.echo(json.dumps(session.current_database(), indent=2))


@cli.command("attach-file")
@click.argument("path", type=click.Path(path_type=Path))
@click.option("--name", help="Table/view name (default: file stem).")
@click.option(
    "--mode",
    type=click.Choice(["view", "load"], case_sensitive=False),
    default="view",
    show_default=True,
)
@click.pass_context
def attach_file_cmd(
    ctx: click.Context,
    path: Path,
    name: str | None,
    mode: str,
) -> None:
    """Attach a CSV or Parquet file as a view or table."""
    session = _session_from_ctx(ctx)
    db = _require_database(ctx)
    _open_database(session, db)
    try:
        result = session.attach_file(str(path), name=name, mode=mode.lower())  # type: ignore[arg-type]
    except DuckDBSessionError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps(result, indent=2))


@cli.command("attach-database")
@click.argument("connection_string")
@click.option("--name", required=True, help="Catalog name for ATTACH.")
@click.option(
    "--table",
    "tables",
    multiple=True,
    help="Limit exposed tables from the external database (repeatable).",
)
@click.pass_context
def attach_database_cmd(
    ctx: click.Context,
    connection_string: str,
    name: str,
    tables: tuple[str, ...],
) -> None:
    """Attach an external database (Postgres, SQLite, MySQL)."""
    session = _session_from_ctx(ctx)
    db = _require_database(ctx)
    _open_database(session, db)
    try:
        result = session.attach_database(
            connection_string,
            name,
            tables=list(tables) or None,
        )
    except DuckDBSessionError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps(result, indent=2))


@cli.command("detach")
@click.argument("name")
@click.pass_context
def detach(ctx: click.Context, name: str) -> None:
    """Detach an external database or drop an attached file view/table."""
    session = _session_from_ctx(ctx)
    db = _require_database(ctx)
    _open_database(session, db)
    try:
        result = session.detach_source(name)
    except DuckDBSessionError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps(result, indent=2))


@cli.command("list-tables")
@click.pass_context
def list_tables_cmd(ctx: click.Context) -> None:
    """List tables and columns in the active database."""
    session = _session_from_ctx(ctx)
    db = _require_database(ctx)
    _open_database(session, db)
    for table in session.list_tables():
        cols = ", ".join(f"{c['name']}:{c['type']}" for c in table["columns"])
        click.echo(f"{table['name']}\t{cols}")


@cli.command("describe")
@click.argument("table_name")
@click.pass_context
def describe(ctx: click.Context, table_name: str) -> None:
    """Describe a table (JSON)."""
    session = _session_from_ctx(ctx)
    db = _require_database(ctx)
    _open_database(session, db)
    try:
        result = session.describe_table(table_name)
    except DuckDBSessionError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps(result, indent=2))


@cli.command("sample")
@click.argument("table_name")
@click.option("--limit", "-n", default=10, show_default=True)
@click.option(
    "--output",
    "-o",
    type=click.Path(path_type=Path),
    help="Write rows as CSV (default: JSON on stdout).",
)
@click.pass_context
def sample(
    ctx: click.Context,
    table_name: str,
    limit: int,
    output: Path | None,
) -> None:
    """Sample rows from a table."""
    session = _session_from_ctx(ctx)
    db = _require_database(ctx)
    _open_database(session, db)
    result = session.sample_table(table_name, n=limit)
    rows = result["rows"]
    if output is None:
        click.echo(json.dumps(result, indent=2))
        return
    headers = list(rows[0].keys()) if rows else []
    with output.open("w", newline="", encoding="utf-8") as f:
        if headers:
            writer = csv.DictWriter(f, fieldnames=headers)
            writer.writeheader()
            writer.writerows(rows)
    click.echo(f"Wrote {len(rows)} rows to {output}")


@cli.command("query")
@click.argument("sql")
@click.option(
    "--output",
    "-o",
    type=click.Path(path_type=Path),
    help="Write query results as CSV (default: stdout).",
)
@click.option("--limit", default=500, show_default=True, help="Max rows to fetch.")
@click.pass_context
def query(ctx: click.Context, sql: str, output: Path | None, limit: int) -> None:
    """Run SQL and write results as CSV to stdout or a file."""
    session = _session_from_ctx(ctx)
    db = _require_database(ctx)
    _open_database(session, db)
    try:
        result = session.run_query(sql, limit=limit)
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc

    if output is None:
        writer = csv.writer(sys.stdout)
        if result["headers"]:
            writer.writerow(result["headers"])
        writer.writerows(result["rows"])
        return

    with output.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if result["headers"]:
            writer.writerow(result["headers"])
        writer.writerows(result["rows"])
    click.echo(f"Wrote {len(result['rows'])} rows to {output}")


def main() -> None:
    try:
        cli(standalone_mode=True)
    except click.ClickException as exc:
        click.echo(str(exc), err=True)
        sys.exit(1)
