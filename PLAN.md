# sqlnow-mcp

An MCP server for DuckDB with an interactive MCP Apps table viewer UI.
Companion project to [sqlnow](../querier), reusing its DuckDB engine and table viewer
but replacing the web UI with an LLM-driven interface via the Model Context Protocol.

---

## What makes this different from existing DuckDB MCP servers

Most existing servers (`mcp-server-duckdb`, `duckdb-mcp-server`, etc.) take a single
`--db-path` at startup and expose a `query` tool. sqlnow-mcp is different:

- **Directory-first**: points at a data directory, LLM discovers and selects databases
- **Session management**: LLM can switch databases, attach files and external connections
- **Persistent sources**: files loaded as TABLE or VIEW persist in the .db file
- **Data profiling**: LLM can sample and profile tables to build context and write better SQL
- **Pipelines**: reproducible SQL/Python transform pipelines with automatic DAG detection
- **Publish mode**: read-only server with curated metadata for sharing datasets (like datasette, but for LLMs)
- **MCP Apps UI**: query results render as an interactive table directly in Claude
- **SQL editor UI**: Monaco-based SQL editor with live schema autocomplete (stretch goal)
- **HTTP transport**: designed to run as a local service, with a path to hosted deployment

### Relationship to Datasette

Datasette is the closest analogue to publish mode. Key differences:

| | datasette | sqlnow-mcp publish mode |
|---|---|---|
| Primary interface | Human browser UI | LLM via MCP |
| New: LLM interface | datasette-agent plugin (SQLite only, just launched May 2026) | Native — MCP IS the interface |
| Query interface | URL params + SQL UI | Natural language → SQL |
| Metadata | Rich YAML (our inspiration) | Rich YAML (compatible spirit) |
| Result rendering | HTML tables | MCP Apps table viewer |
| SQL editor | Built-in | Monaco-based (stretch) |
| Stats | On demand | Precomputed at publish time |
| Database engine | SQLite | DuckDB (Parquet, remote files, Postgres attach) |

Datasette recently launched `datasette-agent` (May 2026) — an LLM chat plugin for
Datasette. It uses the `datasette-llm` plugin to call models directly from within
Datasette, with tool-calling for SQL generation. This is the "LLM bolted onto a data
tool" approach. sqlnow-mcp inverts this: the LLM (Claude) is the host, and the data
tool is the MCP server. This means the LLM's full context window, reasoning, and
conversation history are available — the data access is just one capability among many.

---

## Two modes

```bash
# Local mode — read/write, directory of DBs, full session management
sqlnow-mcp --mode local --data-dir ~/mydata

# Publish mode — single read-only DB with curated metadata, for sharing datasets
sqlnow-mcp --mode publish --db mydata.db --metadata metadata.yaml [--stats stats.json]
```

Both modes share `db.py` and the UI layer. The differences are in which tools are
exposed and what config is accepted.

---

## Architecture

```
sqlnow-mcp/
├── server.py          # MCP server, tool definitions, HTTP transport (fastmcp)
├── db.py              # DuckDBSession class — all database logic, no MCP concerns
├── config.py          # CLI args, mode handling
├── metadata.py        # metadata.yaml + stats.json loading and validation
├── pipeline.py        # Pipeline discovery, DAG detection, execution
├── ui/
│   ├── table.html     # MCP Apps table viewer (self-contained HTML/JS)
│   └── editor.html    # MCP Apps SQL editor with Monaco + live autocomplete (stretch)
└── pyproject.toml     # Package config, uvx-installable
```

---

## Python stack

- **fastmcp** — MCP server with HTTP transport
- **duckdb** (Python) — same version/extensions as sqlnow Rust crate
- **sqlglot** — SQL parsing, table reference extraction, DAG detection
- **pyarrow** — streaming output from Python pipeline steps
- **click** — CLI interface
- **PyYAML** — metadata file parsing
- **uvx-installable** via PyPI (`uvx sqlnow-mcp --data-dir ~/mydata`)

---

## Startup

```bash
# Local mode — minimal
sqlnow-mcp --mode local --data-dir ~/mydata

# Local mode — with additional allowed paths and external connections enabled
sqlnow-mcp --mode local --data-dir ~/mydata --allow-path ~/exports --allow-external

# Publish mode — minimal
sqlnow-mcp --mode publish --db mydata.db --metadata metadata.yaml

# Publish mode — with precomputed stats
sqlnow-mcp --mode publish --db mydata.db --metadata metadata.yaml --stats stats.json

# Custom host/port (both modes)
sqlnow-mcp --mode local --data-dir ~/mydata --host 0.0.0.0 --port 8000
```

Claude Desktop config (HTTP transport):
```json
{
  "mcpServers": {
    "sqlnow": {
      "url": "http://127.0.0.1:8000/mcp"
    }
  }
}
```

Or stdio (simpler for local use, trivial to swap):
```json
{
  "mcpServers": {
    "sqlnow": {
      "command": "uvx",
      "args": ["sqlnow-mcp", "--mode", "local", "--data-dir", "/home/david/mydata"]
    }
  }
}
```

---

## Pipelines (local mode)

Pipelines are reproducible sequences of SQL and Python transforms. They allow you to
attach source files, chain transforms, and re-run the whole sequence when source data
changes — without manually managing execution order.

### Design principles

- **One file per step** — each `.sql` or `.py` file in a pipeline directory is one step
- **Valid SQL always** — no templating, no macros; every `.sql` file is a plain SELECT
  statement that any SQL tool or LLM can read directly
- **DAG auto-detected** — SQLGlot parses each SQL file to extract table references;
  execution order is inferred, not declared
- **Python steps for what SQL can't do** — row-level transforms, ML, API calls;
  dependencies declared explicitly via structured comments since they can't be inferred
- **Structured comments for options** — a `-- @sqlnow` (SQL) or `# @sqlnow` (Python)
  prefix in file-top comments controls materialisation, indexing, and other options
  without breaking SQL validity

### Directory structure

```
data_dir/
├── mydata.db
└── pipelines/
    └── iati_budget/
        ├── 01_raw_activities.sql
        ├── 02_budgets_with_fx.sql
        ├── 03_normalise.py
        └── 04_summary.sql
```

The pipeline name is the directory name. Numeric prefixes on filenames are optional
(ordering comes from the DAG) but useful as a human reading hint. The `pipelines/`
directory lives alongside the active `.db` file.

### SQL step format

A plain SELECT statement with optional `-- @sqlnow` directives at the top:

```sql
-- @sqlnow description: Aggregate aid budgets by country and sector, normalised to USD
-- @sqlnow materialize: true
-- @sqlnow indexes: [recipient_country, sector_code]
-- @sqlnow refresh: always

SELECT
    recipient_country,
    sector_code,
    SUM(value_usd)                    AS total_usd,
    COUNT(DISTINCT iati_identifier)   AS activity_count
FROM budgets_with_fx
GROUP BY recipient_country, sector_code
ORDER BY total_usd DESC
```

The SQL below the directives is a valid, standalone SELECT — readable by any SQL
parser, editor, or LLM without any pre-processing.

### Python step format

A `.py` file with `# @sqlnow` directives and a `run(conn)` function. Because table
references cannot be inferred from Python code, `inputs` and `output` are required:

```python
# @sqlnow inputs: [budgets_with_fx]
# @sqlnow output: normalised_budgets
# @sqlnow materialize: true
# @sqlnow description: Z-score normalise budget values per sector

import duckdb

def run(conn: duckdb.DuckDBPyConnection):
    # Option 1: pure SQL — write directly, no return needed
    conn.execute("""
        CREATE OR REPLACE TABLE normalised_budgets AS
        SELECT *,
               (value_usd - AVG(value_usd) OVER (PARTITION BY sector_code)) /
               NULLIF(STDDEV(value_usd) OVER (PARTITION BY sector_code), 0)
               AS value_norm
        FROM budgets_with_fx
    """)
```

### Python step output contracts

Three ways `run()` can produce output, detected automatically by the runner:

**1. Write directly (preferred for large data — zero memory overhead)**
```python
def run(conn):
    conn.execute("CREATE OR REPLACE TABLE out AS SELECT ...")
    # return None — runner assumes function handled its own output
```

**2. Yield dicts (streaming — runner batches into Arrow internally)**
```python
def run(conn):
    for row in conn.execute("SELECT * FROM source").fetchmany(1_000):
        yield {
            "id": row[0],
            "value": transform(row[1]),
        }
    # Runner accumulates dicts into Arrow RecordBatches (default 10k rows/batch)
    # and writes to DuckDB via INSERT — never holds full dataset in memory
```

**3. Return DataFrame (convenience — small data only)**
```python
def run(conn):
    df = conn.table("source").df()
    df["col"] = df["col"].str.upper()
    return df
    # Runner registers DataFrame directly — only suitable for small tables
```

The generator/yield interface is recommended for row-level Python transforms on
large data. The runner handles all Arrow batching invisibly — the step author just
yields plain dicts. Schema is inferred from the first batch.

### Structured comment directives

All directives apply to both `.sql` and `.py` steps (prefix is `--` or `#`
respectively). Values after `:` are parsed as inline YAML so lists, booleans,
and strings all work naturally.

| Directive | Type | Default | Description |
|---|---|---|---|
| `description` | string | — | Human-readable description, surfaced to LLM |
| `materialize` | bool | `false` | `true` → `CREATE TABLE AS`, `false` → `CREATE VIEW` |
| `indexes` | list | `[]` | Column(s) to index after materialisation. Nested lists for composite: `[[a, b], c]` |
| `refresh` | string | `always` | `always` / `never` / `on_source_change` |
| `tags` | list | `[]` | Tag steps for partial pipeline runs: `run_pipeline(tags=["output"])` |
| `inputs` | list | — | **Python only, required**: explicit table dependencies |
| `output` | string | — | **Python only, required**: name of output table |

**`refresh` values:**
- `always` — re-materialise every pipeline run (default for materialised steps)
- `never` — materialise once, skip on subsequent runs unless `--force` is passed
- `on_source_change` — re-materialise only if any upstream step's source file has
  changed (detected by mtime/hash). Lightweight equivalent of SQLMesh virtual envs.

### DAG detection (SQL steps)

SQLGlot parses each `.sql` file and extracts table references. Dependencies are the
intersection of those references with other step names in the same pipeline:

```python
from sqlglot import parse_one, exp
from pathlib import Path

def get_table_refs(sql: str) -> set[str]:
    return {t.name for t in parse_one(sql, dialect="duckdb").find_all(exp.Table)}

def build_dag(pipeline_dir: Path) -> dict[str, set[str]]:
    steps = {f.stem: f.read_text() for f in pipeline_dir.glob("*.sql")}
    step_names = set(steps.keys())
    # Intersect with step names — ignores references to real source tables
    return {
        name: get_table_refs(sql) & step_names
        for name, sql in steps.items()
    }
```

Python step dependencies come from `# @sqlnow inputs:` directives — required, not
inferred. The DAG builder handles both uniformly.

A topological sort on the DAG gives execution order. Cycles raise an error with a
clear message identifying the cycle.

### Execution

Each step executes as:

```sql
-- SQL step, materialize: false (default)
CREATE OR REPLACE VIEW step_name AS (
    SELECT ... -- contents of the .sql file
);

-- SQL step, materialize: true
CREATE OR REPLACE TABLE step_name AS (
    SELECT ...
);
CREATE INDEX ON step_name (col_a);  -- if indexes declared
```

Python steps are executed via `importlib`, calling `run(conn)`, then the output
contract (None / generator / DataFrame) determines how results are written back.

### MCP pipeline tools

**`list_pipelines()`**
- Lists all pipeline directories alongside the active database
- Returns: `[{name, step_count, steps: [{name, type, description, materialize}]}]`

**`get_pipeline(name: str, steps: list[str] | None)`**
- Returns full content of pipeline step files for LLM inspection
- `steps`: optional list of step names to fetch — defaults to all
- Returns each file's directives + full SQL or Python source
- Designed to be called with multiple steps at once so the LLM can read the whole
  pipeline in a single tool call without needing to request files individually
- The LLM can use this to explain what a pipeline does, suggest improvements,
  or identify which step is causing an error

**`run_pipeline(name: str, tags: list[str] | None, force: bool = False)`**
- Executes all steps in DAG order, respecting `refresh` directives
- `tags`: if provided, only runs steps with matching tags + their dependencies
- `force`: overrides `refresh: never` — re-runs all steps
- Returns per-step results: `{step, status, duration_ms, rows_written, error?}`
- On error: reports which step failed, the error message, and which downstream
  steps were skipped — does not halt silently

**`validate_pipeline(name: str)`**
- Dry-run: parses all files, builds DAG, checks all inputs exist in db or as
  other steps, validates SQL syntax via SQLGlot
- Does not execute anything
- Returns: DAG as `{step: [dependencies]}`, any validation errors

**`save_pipeline_step(pipeline: str, name: str, content: str)`**
- Writes a single step file (`.sql` or `.py`) to the pipeline directory
- LLM uses this to draft new steps or update existing ones
- Overwrites if the file exists — LLM should call `get_pipeline` first to read
  before overwriting

**`get_pipeline_output(name: str)`**
- Queries the output step(s) of a pipeline (steps tagged `output`, or the final
  step in DAG order if none tagged)
- Triggers table viewer UI

### LLM pipeline interaction flows

**Drafting a new pipeline:**
```
User: "create a pipeline that joins activities to budgets and normalises to USD"
→ list_tables() → LLM sees available source tables + columns
→ LLM drafts each step as SQL
→ save_pipeline_step("iati_budget", "raw_activities", sql) × N steps
→ validate_pipeline("iati_budget") → confirms DAG, no errors
→ run_pipeline("iati_budget") → executes, reports row counts per step
→ get_pipeline_output("iati_budget") → table renders in Claude
```

**Reading and explaining an existing pipeline:**
```
User: "explain what the iati_budget pipeline does"
→ get_pipeline("iati_budget")  # fetches all steps in one call
→ LLM reads all SQL/Python files + descriptions
→ LLM explains each step in plain English, notes which are materialised,
  identifies the source tables and final output
```

**Debugging a failed run:**
```
User: "the pipeline failed, what went wrong?"
→ run_pipeline result shows: step 03_normalise failed — column value_usd not found
→ get_pipeline("iati_budget", steps=["02_budgets_with_fx", "03_normalise"])
→ LLM reads both steps, spots that 02 outputs value as value_raw not value_usd
→ LLM calls save_pipeline_step with corrected SQL
→ run_pipeline("iati_budget") → succeeds
```

**Re-running on updated source data:**
```
User: "I have a new version of the activities file"
→ attach_file("activities_2026_05.parquet", name="activity", mode="view")
→ run_pipeline("iati_budget")  # re-runs steps with refresh: always
→ get_pipeline_output("iati_budget") → updated table renders
```

---

## Metadata format (publish mode)

Inspired by Datasette's metadata YAML format, which is well thought-out and has a
community familiar with it. We use a compatible spirit but extend it with LLM-specific
fields (completeness, known_issues, scope) that are less relevant for a browser UI but
very useful for an LLM building context.

Datasette's column descriptions are simple strings; we extend them to structured objects
to support value dictionaries, notes, and units — all useful for an LLM to understand
a column without having to query it.

```yaml
# metadata.yaml

title: "IATI Aid Activities"
description: |
  Published aid activity data from the International Aid Transparency Initiative.
  Covers activities reported by 1,200+ organisations from 2010 to present.
  Updated monthly from the IATI datastore.
source: "IATI Datastore"
source_url: "https://iatistandard.org"
about: "More about this dataset"
about_url: "https://iatistandard.org/about"
license: "CC BY 4.0"
license_url: "https://creativecommons.org/licenses/by/4.0/"
version: "2026-04"
updated: "2026-04-30"

tables:
  activity:
    description: |
      One row per reported aid activity. An activity is the primary unit of
      reporting in IATI — typically a project or programme.
    scope: "All activities published to the IATI registry as of the snapshot date"
    completeness: |
      - iati_identifier: 100% complete, globally unique
      - title: 98% complete
      - start_date: 87% complete — missing mostly for pre-2015 records
      - end_date: 61% complete — planned end dates often not reported
    known_issues: |
      - Some publishers use non-standard date formats, corrected at ingest
      - Budget figures are in reported currency, not normalised to USD
    columns:
      iati_identifier:
        description: "Globally unique identifier assigned by the publishing organisation"
        example: "GB-GOV-1-300123"
      status:
        description: "Activity lifecycle status code"
        values:
          "1": "Pipeline/identification"
          "2": "Implementation"
          "3": "Finalisation"
          "4": "Closed"
          "5": "Cancelled"
          "6": "Suspended"
      start_date:
        description: "Planned or actual start date of the activity"
        notes: "Null for ~13% of records, predominantly pre-2015 publications"
      total_budget:
        description: "Sum of all budget elements in reported currency"
        notes: "Not normalised — see the currency column"
        units: "currency (see currency column)"
```

### Datasette metadata compatibility note

Datasette 1.0 separated metadata (descriptions, source, license) from configuration
into `metadata.yaml` and `datasette.yaml`. Our format aligns with Datasette's
metadata-only YAML. We add `scope`, `completeness`, `known_issues`, and structured
column objects as extensions — these fields are simply ignored by Datasette if someone
tries to use the same file with both tools.

---

## Precomputed stats (publish mode)

For publish mode, profiling stats are precomputed at publish time rather than run
on demand — avoiding expensive scans against a potentially large hosted database.

Stats are stored in a separate `stats.json` (machine-generated), keeping `metadata.yaml`
human-editable and clean.

### Generating stats

```bash
sqlnow-mcp generate-stats --db mydata.db --out stats.json
sqlnow-mcp validate --db mydata.db --metadata metadata.yaml
```

### Stats format (`stats.json`)

```json
{
  "generated_at": "2026-04-30T12:00:00Z",
  "tables": {
    "activity": {
      "row_count": 2340000,
      "sampled": true,
      "sample_size": 100000,
      "columns": {
        "total_budget": {
          "null_pct": 38.4,
          "min": 0,
          "max": 4200000000,
          "avg": 2840000,
          "std": 18600000,
          "q25": 45000,
          "q50": 280000,
          "q75": 1200000
        }
      }
    }
  }
}
```

Stats generated using DuckDB's `SUMMARIZE`. For large tables, bernoulli sampling is
used (see `profile_table`). The `sampled` and `sample_size` fields let the LLM note
when values are approximate.

---

## MCP Tools

### Local mode tools

#### Discovery

**`list_databases()`**
- Lists all `.db` files in `data_dir`
- Returns: `[{name, path, size_mb, last_modified}]`

**`current_database()`**
- Returns active db name, attached sources, any failed auto-attachments

#### Session management

**`use_database(db_name: str)`**
- Opens the named `.db` file from `data_dir`, closes previous connection
- Reads sidecar `<db_name>.db.json`, re-ATTACHes saved external connections
- Reports auto-attached sources and any failures
- Returns: summary of tables now available

**`use_memory()`**
- Opens an in-memory DuckDB (scratch work, nothing persists)

#### Loading data

**`attach_file(path: str, name: str | None, mode: "view" | "load")`**
- `view`: `CREATE VIEW IF NOT EXISTS name AS SELECT * FROM read_csv/parquet(path)`
- `load`: `CREATE TABLE IF NOT EXISTS name AS SELECT * FROM read_csv/parquet(path)`
- Supported formats: `.csv`, `.parquet`, `.xlsx`, `.json`, `.jsonl`
- Path must be within `data_dir` or an `--allow-path` directory

**`attach_database(connection_string: str, name: str, tables: list[str] | None)`**
- `ATTACH connection_string AS name (TYPE POSTGRES|SQLITE|MYSQL)`
- Writes entry to sidecar `<active_db>.db.json` for auto-reconnect

**`detach_source(name: str)`**
- Drops the view/table or DETACHes the external database
- Removes from sidecar if it was an external connection

#### Schema inspection (both modes)

**`list_tables()`**
- Local: `[{name, columns: [{name, type}]}]`
- Publish: also includes table `description` from metadata

**`describe_table(table_name: str)`**
- Local: columns + types
- Publish: columns + types + column descriptions + completeness + known_issues + stats

#### Data profiling (local mode only)

**`sample_table(table_name: str, n: int = 10)`**
- `SELECT * FROM table LIMIT n` — raw rows for LLM to inspect actual values
- Triggers table viewer UI

**`profile_table(table_name: str, sample_threshold: int = 100_000)`**

Uses DuckDB's `SUMMARIZE` (min, max, approx_unique, avg, std, q25/q50/q75, count,
null%). Bernoulli sampling for large tables — no shared state, scales with DuckDB
multi-threading.

```python
def profile_table(self, table_name: str, sample_threshold: int = 100_000):
    count = self.conn.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()[0]
    if count <= sample_threshold:
        sql = f"SUMMARIZE {table_name}"
        sampled = False
    else:
        pct = min(100 * sample_threshold / count, 100)
        sql = f"SUMMARIZE SELECT * FROM {table_name} USING SAMPLE {pct:.2f} PERCENT (bernoulli)"
        sampled = True
    result = self.conn.execute(sql).fetchdf()
    return {"sampled": sampled, "row_count": count, "profile": result}
```

**`value_counts(table_name: str, column_name: str, limit: int = 20)`**
- Top N values by frequency — essential for categorical columns
- Triggers table viewer UI

**`suggest_joins(table_a: str, table_b: str)`** *(stretch)*
- Returns candidate join columns with confidence score

#### Pipeline tools (local mode only)

See Pipelines section above for full detail.

**`list_pipelines()`** — discover pipelines alongside active db
**`get_pipeline(name, steps?)`** — read step files; fetches multiple steps in one call
**`run_pipeline(name, tags?, force?)`** — execute with DAG ordering + refresh logic
**`validate_pipeline(name)`** — dry-run, DAG + SQL syntax check
**`save_pipeline_step(pipeline, name, content)`** — write a step file
**`get_pipeline_output(name)`** — query final output → table viewer UI

#### Publish mode additional tools

**`database_info()`**
- Top-level metadata: title, description, source, license, version, updated

#### Querying (both modes)

**`run_query(sql: str, limit: int = 500)`**
- Executes SQL → table viewer UI
- Publish mode: SELECT only, DML rejected

**`open_editor()`** *(stretch, both modes)*
- Monaco SQL editor with live schema autocomplete

---

## Persistence model (local mode)

| Source type           | How added                  | Persists in .db?    | Sidecar needed?          |
|-----------------------|----------------------------|---------------------|--------------------------|
| CSV / Parquet         | `attach_file(mode=load)`   | ✅ data copied      | No                       |
| CSV / Parquet         | `attach_file(mode=view)`   | ✅ view definition  | No (file must stay)      |
| XLSX / JSON / JSONL   | `attach_file(mode=load)`   | ✅ data copied      | No                       |
| Postgres / MySQL      | `attach_database()`        | ❌                  | ✅ yes                   |
| SQLite                | `attach_database()`        | ❌                  | ✅ yes                   |

### Sidecar format: `<dbname>.db.json`

```json
{
  "attachments": [
    {
      "name": "iati_pg",
      "type": "POSTGRES",
      "connection_string": "postgresql://user:pass@localhost/iati",
      "tables": ["activity", "transaction"]
    }
  ]
}
```

---

## MCP Apps UI

### Table viewer: `ui/table.html`

Used by `run_query`, `sample_table`, `value_counts`, `get_pipeline_output`.

- Column headers with types, click-to-sort, CSV export
- Results delivered via MCP Apps `ontoolresult` postMessage

### SQL editor: `ui/editor.html` *(stretch)*

Monaco editor, live schema autocomplete, Run button, Send to chat button.

---

## Full tool reference

| Tool | Mode | Args | Returns | UI? |
|---|---|---|---|---|
| `list_databases` | local | — | .db files in data_dir | No |
| `current_database` | local | — | Active db + attachments | No |
| `use_database` | local | `db_name` | Tables available | No |
| `use_memory` | local | — | Confirmation | No |
| `attach_file` | local | `path, name?, mode` | View/table created | No |
| `attach_database` | local | `conn_str, name, tables?` | Attached + sidecar | No |
| `detach_source` | local | `name` | Confirmation | No |
| `database_info` | publish | — | Title, description, license, version | No |
| `list_tables` | both | — | Schema + descriptions (publish) | No |
| `describe_table` | both | `table_name` | Columns + types + stats (publish) | No |
| `sample_table` | local | `table_name, n?` | Raw rows | ✅ table viewer |
| `profile_table` | local | `table_name, sample_threshold?` | SUMMARIZE + sampled flag | No |
| `value_counts` | both | `table_name, column_name, limit?` | Frequencies | ✅ table viewer |
| `suggest_joins` | local | `table_a, table_b` | Candidate joins | No *(stretch)* |
| `list_pipelines` | local | — | Pipelines + step summaries | No |
| `get_pipeline` | local | `name, steps?` | Step files (SQL/Python source) | No |
| `run_pipeline` | local | `name, tags?, force?` | Per-step results | No |
| `validate_pipeline` | local | `name` | DAG + syntax errors | No |
| `save_pipeline_step` | local | `pipeline, name, content` | Confirmation | No |
| `get_pipeline_output` | local | `name` | Final output | ✅ table viewer |
| `run_query` | both | `sql, limit?` | Results | ✅ table viewer |
| `open_editor` | both | — | SQL editor | ✅ editor *(stretch)* |

---

## Publish tooling CLI

```bash
sqlnow-mcp generate-stats --db mydata.db --out stats.json
sqlnow-mcp validate --db mydata.db --metadata metadata.yaml
sqlnow-mcp publish --db mydata.db --metadata metadata.yaml --out-stats stats.json
```

---

## Build order

1. **`db.py`** — `DuckDBSession`: open, attach, query, profile, sidecar. Standalone testable.

2. **`server.py`** — fastmcp wiring, local mode tools, HTTP transport.

3. **`ui/table.html`** — sqlnow table viewer port, MCP Apps postMessage integration.

4. **MCP Apps wiring** — `_meta.ui` on `run_query`, `sample_table`, `value_counts`.

5. **`pipeline.py`** — file parsing (SQL + Python directives), SQLGlot DAG detection,
   execution engine (VIEW/TABLE creation, Python step runner, Arrow batch writer).
   Pipeline MCP tools wired into `server.py`.

6. **`metadata.py`** — `metadata.yaml` + `stats.json` loading, publish mode enrichment.

7. **Publish mode server** — publish tools, read-only connection, DML rejection.

8. **Publish CLI** — `generate-stats`, `validate`, `publish` commands.

9. **`ui/editor.html`** *(stretch)* — Monaco, autocomplete, Send to chat.

10. **`pyproject.toml`** — PyPI packaging, `uvx` install test.

---

## Future / hosting considerations (parking lot)

- **Auth**: fastmcp OAuth2 hooks, needed before hosted deployment
- **DB size limits**: file size check on `use_database`, quota on `attach_file(mode=load)`
- **Read-only mode**: `--read-only` flag for local mode
- **Multi-tenancy**: per-user `data_dir`, isolated sessions
- **Connection string safety**: env var references in sidecar
- **Docker image**: self-hosted publish mode deployment
- **Metadata UI**: browser UI for editing `metadata.yaml` without server restart
- **Pipeline scheduling**: cron-style `run_pipeline` triggers for recurring data updates

---

## Related projects

- [sqlnow / querier](../querier) — web UI predecessor. `libsqlnow` (Rust) is the
  reference for DuckDB session setup, `run_query`, type formatting, and table viewer.
  `app.py` has Python DuckDB extension loading to reference for `db.py`.
- [Datasette](https://datasette.io) — inspiration for publish mode metadata format.
  `datasette-agent` (May 2026) is the "LLM bolted onto SQLite" approach vs
  sqlnow-mcp's "data tool as MCP server" approach.
- [SQLGlot](https://github.com/tobymao/sqlglot) — SQL parser used for DAG detection.
  Also the parser underlying SQLMesh. Zero dependencies, DuckDB dialect support,
  AST traversal for table reference extraction.
- [SQLMesh](https://sqlmesh.com) — inspiration for pure-SQL (no Jinja) pipeline
  design and DAG auto-detection from SQL AST. Now under Fivetran/Linux Foundation.
- [PRQL](https://prql-lang.org) — pipelined SQL replacement language; potential
  future `type: prql` step variant that compiles to SQL before execution.
