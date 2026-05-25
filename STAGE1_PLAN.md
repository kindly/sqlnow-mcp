# Stage 1: Project init + DuckDBSession

Build order item **#1** from [PLAN.md](PLAN.md): `db.py` — all database logic, no MCP. Prerequisite: Python project with dependencies (build order #10 content, done first so `uv sync` / `uvx` work from day one).

Repo today: only [PLAN.md](PLAN.md). Reference implementation: [querier/app.py](../querier/app.py) (extensions + attach SQL) and [querier/libsqlnow/src/lib.rs](../querier/libsqlnow/src/lib.rs) (`run_query`, schema introspection, type stringification).

## Checklist

- [ ] uv init package, pyproject.toml with PLAN deps (duckdb latest), uv sync
- [ ] DuckDBSession: extensions, use_memory/use_database, sidecar load/save
- [ ] attach_file (csv/parquet), attach_database (postgres/sqlite/mysql), detach_source, path checks
- [ ] run_query stringification, list_tables/describe_table, sample/profile/value_counts
- [x] pytest suite in tests/test_db.py; all green via uv run pytest
- [x] Click CLI (`sqlnow_mcp/cli.py`) — attach, list, query to CSV

---

## Target layout

```
sqlnow-mcp/
├── pyproject.toml
├── uv.lock
├── sqlnow_mcp/            # package at repo root (flat layout)
│   ├── __init__.py
│   └── db.py              # DuckDBSession
├── tests/
│   ├── conftest.py
│   └── test_db.py
└── PLAN.md
```

Defer until Stage 2+: `server.py`, `config.py`, `metadata.py`, `pipeline.py`, `ui/`.

---

## 1. Init Python project (uv)

From repo root:

```bash
uv init --package sqlnow-mcp
# Adjust generated name to sqlnow_mcp module if needed
```

**`pyproject.toml`** (key fields):

| Area | Choice |
|------|--------|
| Python | `>=3.11` |
| Build | hatchling or uv default |
| Entry point (stub) | `sqlnow-mcp = "sqlnow_mcp:main"` in `__init__.py` → `raise SystemExit("not implemented")` until Stage 2 |
| Runtime deps | All from PLAN stack: `fastmcp`, `duckdb`, `sqlglot`, `pyarrow`, `click`, `pyyaml` |
| Dev deps | `pytest`, `pytest-asyncio` (optional, for later server tests) |

Use **latest stable DuckDB** (currently **1.5.3** on PyPI) — unpinned in `pyproject.toml`, resolved via `uv lock`. Querier's Rust crate is still on 1.2.2; sqlnow-mcp intentionally tracks the current Python release. Verify extension install/load (`parquet`, `httpfs`, `postgres`, etc.) still work under 1.5.x during implementation. Install everything now even though Stage 1 code only uses `duckdb` (+ stdlib `json` for sidecar).

```bash
uv sync
uv run pytest   # after tests exist
```

---

## 2. `DuckDBSession` design

Single class in `sqlnow_mcp/db.py`. Constructor holds session config (no `config.py` yet):

```python
DuckDBSession(
    data_dir: Path,
    allow_paths: list[Path] = (),   # extra roots for attach_file
    allow_external: bool = False,   # gate attach_database
)
```

Internal state:

- `conn: duckdb.DuckDBPyConnection | None`
- `active_db: Path | None` — path to open `.db`, or `None` for in-memory
- `data_dir: Path`
- `attachments: list[dict]` — in-memory mirror of sidecar for `current_database()`
- `failed_attachments: list[dict]` — reconnect failures from sidecar (surfaced in `current_database()`)

```mermaid
flowchart TD
    init[DuckDBSession.__init__]
    ext[_install_extensions]
    mem[use_memory]
    use[use_database]
    sidecar[load_sidecar + re-ATTACH]
    attach[attach_file / attach_database]
    save[save_sidecar]
    query[run_query / profile / schema]

    init --> ext
    mem --> ext
    use --> ext
    use --> sidecar
    attach --> save
    query --> conn[(conn)]
    mem --> conn
    use --> conn
```

### 2.1 Extension bootstrap

Port from querier [app.py L200–208](../querier/app.py), validated against DuckDB 1.5.x:

- `parquet`, `httpfs`, `aws`, `postgres`, `sqlite`, `mysql`
- `SET GLOBAL sqlite_all_varchar = true`
- **Fix typo**: use `LOAD httpfs` (querier has `LOAD https` — likely wrong)

Call once per new connection in `_install_extensions(conn)`.

### 2.2 Session lifecycle

| Method | Behavior |
|--------|----------|
| `list_databases()` | Glob `data_dir/*.db`; return `name`, `path`, `size_mb`, `last_modified` |
| `use_memory()` | Close prior conn; `duckdb.connect()`; clear `active_db`; clear attachments |
| `use_database(db_name)` | Resolve `data_dir / f"{db_name}.db"`; open file conn; load `<name>.db.json` sidecar; re-`ATTACH` each entry; record failures in `failed_attachments` |
| `current_database()` | Active db name/path, attachments list, failed_attachments |

Sidecar format per [PLAN.md L650–662](PLAN.md): `<dbname>.db.json` next to the `.db` file.

### 2.3 Attach / detach

**`attach_file(path, name=None, mode="view"|"load")`**

- Resolve path; enforce under `data_dir` or `allow_paths` (reject otherwise)
- Derive `name` from basename if omitted
- **CSV**: `read_csv(..., header=true)` — optional `all_varchar` later
- **Parquet**: `read_parquet(...)`
- **JSON / JSONL / XLSX**: DuckDB `read_json`, `read_ndjson`, `read_xlsx` (see `_file_reader_sql` in `db.py`)
- **Later (nested JSON)**: optional `flatterer` fallback for multi-table loads (querier parity) — comment in `db.py`
- SQL mirrors querier: `CREATE VIEW/TABLE IF NOT EXISTS "name" AS SELECT * FROM read_*('path')`

**`attach_database(connection_string, name, tables=None)`**

- Require `allow_external=True`
- Detect type: `postgresql://` → POSTGRES; `sqlite://` or `.db`/`.sqlite` → SQLITE; mysql URLs if supported by DuckDB extension
- `ATTACH '...' AS name (TYPE ...)`
- Append to sidecar `attachments[]`; persist on success
- Optional `tables` filter: only expose listed tables in schema helpers (querier pattern)

**`detach_source(name)`**

- Drop view/table or `DETACH` external catalog
- Remove from sidecar + save

### 2.4 Query and schema (no MCP)

**`run_query(sql, limit=500)`** → `{headers: list[str], rows: list[list[str]]}`

- Port `process_row` stringification semantics from Rust `lib.rs` (null → `""`, primitives → `str`, handle lists/structs safely)
- Cap rows at `limit`; do not fail silently on SQL errors — raise or return structured error (pick one convention; tests will lock this in)

**`list_tables()`** / **`describe_table(table_name)`**

- `information_schema.tables` / `.columns`, excluding `information_schema`, `pg_catalog`
- Qualified display names: omit `main` for local tables; omit `public` for Postgres; catalog = attach name for externals (match querier tab-building rules)

**`sample_table(table, n=10)`** — `SELECT * FROM ... LIMIT n` as dict/DataFrame serializable for tests

**`profile_table(table, sample_threshold=100_000)`** — exact PLAN pseudocode ([PLAN.md L592–603](PLAN.md)); return `sampled`, `row_count`, `profile` (convert DataFrame to records for JSON-friendly tests)

**`value_counts(table, column, limit=20)`** — `GROUP BY` top-N frequencies

### 2.5 Concurrency

Single-user only — no locking. One MCP client connection is expected at a time.

### 2.6 Path validation helper

`_resolve_allowed_path(path: str) -> Path` — canonicalize and check prefix against `data_dir` + `allow_paths`.

---

## 3. Tests (standalone, no MCP)

`tests/test_db.py` with `tmp_path` fixture:

1. **Extensions** — after `use_memory()`, `SELECT extension_name FROM duckdb_extensions() WHERE loaded` includes `parquet`, `postgres`, etc.
2. **list_databases / use_database** — create dummy `.db` in temp `data_dir`, switch, verify connection
3. **attach_file** — CSV view + Parquet load; assert `list_tables` contains names
4. **sidecar round-trip** — write fake sidecar JSON, `use_database`, verify attachment attempted (mock/skip real Postgres if no server: test JSON load + empty attach list)
5. **run_query** — simple SELECT; headers/rows shape; limit respected
6. **profile_table** — small in-memory table; `sampled=False`
7. **detach_source** — drop attached view

Optional: mark Postgres integration test `@pytest.mark.integration` skipped by default.

---

## 4. Implementation order (within Stage 1)

1. `uv init` + `pyproject.toml` + `uv sync`
2. `sqlnow_mcp/__init__.py` stub CLI entry
3. `DuckDBSession` skeleton + `_install_extensions`
4. `use_memory`, `use_database`, sidecar load/save
5. `attach_file` (csv/parquet), `attach_database`, `detach_source`
6. `run_query` + stringification
7. `list_tables`, `describe_table`, `sample_table`, `profile_table`, `value_counts`
8. `list_databases`, `current_database`
9. pytest suite green under `uv run pytest`

---

## 5. Out of scope (Stage 1)

- MCP server, fastmcp tools, HTTP transport (build order **#2**)
- `config.py` CLI (pass paths into `DuckDBSession` from tests only)
- `pipeline.py`, `metadata.py`, publish mode, UI
- Publish read-only / DML rejection

---

## 6. Success criteria

- `uv sync` succeeds; `uv run pytest` passes
- `uv run python -c "from sqlnow_mcp.db import DuckDBSession; ..."` can open memory DB, attach CSV, run query
- Sidecar JSON written on `attach_database` and reloaded on `use_database`
- Code matches querier extension/attach SQL patterns; DuckDB **1.5.3** (latest stable at init time)
