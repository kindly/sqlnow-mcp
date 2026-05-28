from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import yaml

from sqlnow_mcp.db import DuckDBSession

ValidationLevel = Literal["error", "warning", "info"]


@dataclass(frozen=True)
class ColumnMeta:
    description: str = ""
    example: str | None = None
    notes: str | None = None
    units: str | None = None
    values: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_yaml(cls, raw: Any) -> ColumnMeta:
        if raw is None:
            return cls()
        if isinstance(raw, str):
            return cls(description=raw.strip())
        if not isinstance(raw, dict):
            raise ValueError(f"Invalid column metadata: {raw!r}")
        values = raw.get("values") or {}
        if not isinstance(values, dict):
            raise ValueError(f"Invalid column values map: {values!r}")
        return cls(
            description=str(raw.get("description") or "").strip(),
            example=_optional_str(raw.get("example")),
            notes=_optional_str(raw.get("notes")),
            units=_optional_str(raw.get("units")),
            values={str(k): str(v) for k, v in values.items()},
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if self.description:
            payload["description"] = self.description
        if self.example is not None:
            payload["example"] = self.example
        if self.notes is not None:
            payload["notes"] = self.notes
        if self.units is not None:
            payload["units"] = self.units
        if self.values:
            payload["values"] = dict(self.values)
        return payload


@dataclass(frozen=True)
class TableMeta:
    description: str = ""
    scope: str | None = None
    completeness: str | None = None
    known_issues: str | None = None
    columns: dict[str, ColumnMeta] = field(default_factory=dict)

    @classmethod
    def from_yaml(cls, raw: Any) -> TableMeta:
        if raw is None:
            return cls()
        if isinstance(raw, str):
            return cls(description=raw.strip())
        if not isinstance(raw, dict):
            raise ValueError(f"Invalid table metadata: {raw!r}")
        columns_raw = raw.get("columns") or {}
        if not isinstance(columns_raw, dict):
            raise ValueError(f"Invalid table columns map: {columns_raw!r}")
        return cls(
            description=str(raw.get("description") or "").strip(),
            scope=_optional_str(raw.get("scope")),
            completeness=_optional_str(raw.get("completeness")),
            known_issues=_optional_str(raw.get("known_issues")),
            columns={
                str(name): ColumnMeta.from_yaml(value)
                for name, value in columns_raw.items()
            },
        )


@dataclass(frozen=True)
class ExploreHint:
    table: str
    summary: str = ""
    hint: str = ""

    @classmethod
    def from_yaml(cls, raw: Any) -> ExploreHint:
        if not isinstance(raw, dict) or "table" not in raw:
            raise ValueError(f"Invalid explore entry: {raw!r}")
        return cls(
            table=str(raw["table"]),
            summary=str(raw.get("summary") or "").strip(),
            hint=str(raw.get("hint") or "").strip(),
        )


@dataclass(frozen=True)
class DatasetMeta:
    title: str = ""
    short_name: str = ""
    description: str = ""
    source: str | None = None
    source_url: str | None = None
    about: str | None = None
    about_url: str | None = None
    license: str | None = None
    license_url: str | None = None
    version: str | None = None
    updated: str | None = None
    welcome: str = ""
    example_questions: tuple[str, ...] = ()
    explore: tuple[ExploreHint, ...] = ()
    tables: dict[str, TableMeta] = field(default_factory=dict)

    @classmethod
    def from_yaml(cls, raw: Any) -> DatasetMeta:
        if not isinstance(raw, dict):
            raise ValueError("metadata.yaml root must be a mapping")
        tables_raw = raw.get("tables") or {}
        if not isinstance(tables_raw, dict):
            raise ValueError("metadata.tables must be a mapping")
        explore_raw = raw.get("explore") or []
        if not isinstance(explore_raw, list):
            raise ValueError("metadata.explore must be a list")
        questions_raw = raw.get("example_questions") or []
        if not isinstance(questions_raw, list):
            raise ValueError("metadata.example_questions must be a list")
        title = str(raw.get("title") or "").strip()
        short_name = str(raw.get("short_name") or title).strip()
        return cls(
            title=title,
            short_name=short_name,
            description=str(raw.get("description") or "").strip(),
            source=_optional_str(raw.get("source")),
            source_url=_optional_str(raw.get("source_url")),
            about=_optional_str(raw.get("about")),
            about_url=_optional_str(raw.get("about_url")),
            license=_optional_str(raw.get("license")),
            license_url=_optional_str(raw.get("license_url")),
            version=_optional_str(raw.get("version")),
            updated=_optional_str(raw.get("updated")),
            welcome=str(raw.get("welcome") or "").strip(),
            example_questions=tuple(str(q).strip() for q in questions_raw if str(q).strip()),
            explore=tuple(ExploreHint.from_yaml(item) for item in explore_raw),
            tables={
                str(name): TableMeta.from_yaml(value)
                for name, value in tables_raw.items()
            },
        )

    @property
    def server_name(self) -> str:
        return self.short_name or self.title or "Published dataset"


@dataclass(frozen=True)
class ColumnStats:
    null_pct: float | None = None
    min: Any = None
    max: Any = None
    avg: Any = None
    std: Any = None
    q25: Any = None
    q50: Any = None
    q75: Any = None

    @classmethod
    def from_dict(cls, raw: Any) -> ColumnStats:
        if not isinstance(raw, dict):
            return cls()
        return cls(
            null_pct=_optional_float(raw.get("null_pct")),
            min=raw.get("min"),
            max=raw.get("max"),
            avg=raw.get("avg"),
            std=raw.get("std"),
            q25=raw.get("q25"),
            q50=raw.get("q50"),
            q75=raw.get("q75"),
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if self.null_pct is not None:
            payload["null_pct"] = self.null_pct
        for key in ("min", "max", "avg", "std", "q25", "q50", "q75"):
            value = getattr(self, key)
            if value is not None:
                payload[key] = value
        return payload


@dataclass(frozen=True)
class TableStats:
    row_count: int | None = None
    sampled: bool | None = None
    sample_size: int | None = None
    columns: dict[str, ColumnStats] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: Any) -> TableStats:
        if not isinstance(raw, dict):
            return cls()
        columns_raw = raw.get("columns") or {}
        if not isinstance(columns_raw, dict):
            raise ValueError("stats table columns must be a mapping")
        return cls(
            row_count=_optional_int(raw.get("row_count")),
            sampled=raw.get("sampled") if isinstance(raw.get("sampled"), bool) else None,
            sample_size=_optional_int(raw.get("sample_size")),
            columns={
                str(name): ColumnStats.from_dict(value)
                for name, value in columns_raw.items()
            },
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if self.row_count is not None:
            payload["row_count"] = self.row_count
        if self.sampled is not None:
            payload["sampled"] = self.sampled
        if self.sample_size is not None:
            payload["sample_size"] = self.sample_size
        if self.columns:
            payload["columns"] = {
                name: column_stats.to_dict()
                for name, column_stats in self.columns.items()
                if column_stats.to_dict()
            }
        return payload


@dataclass(frozen=True)
class StatsBundle:
    generated_at: str | None = None
    tables: dict[str, TableStats] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: Any) -> StatsBundle:
        if not isinstance(raw, dict):
            raise ValueError("stats.json root must be a mapping")
        tables_raw = raw.get("tables") or {}
        if not isinstance(tables_raw, dict):
            raise ValueError("stats.tables must be a mapping")
        return cls(
            generated_at=_optional_str(raw.get("generated_at")),
            tables={
                str(name): TableStats.from_dict(value)
                for name, value in tables_raw.items()
            },
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "generated_at": self.generated_at,
            "tables": {
                name: table_stats.to_dict()
                for name, table_stats in self.tables.items()
            },
        }


@dataclass(frozen=True)
class ValidationIssue:
    level: ValidationLevel
    message: str


@dataclass(frozen=True)
class ValidationReport:
    issues: tuple[ValidationIssue, ...] = ()

    @property
    def errors(self) -> list[ValidationIssue]:
        return [issue for issue in self.issues if issue.level == "error"]

    @property
    def warnings(self) -> list[ValidationIssue]:
        return [issue for issue in self.issues if issue.level == "warning"]

    def has_errors(self) -> bool:
        return bool(self.errors)


def load_metadata(path: Path) -> DatasetMeta:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return DatasetMeta.from_yaml(raw or {})


def load_stats(path: Path | None) -> StatsBundle | None:
    if path is None:
        return None
    if not path.exists():
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    return StatsBundle.from_dict(raw)


def write_stats(path: Path, stats: StatsBundle) -> None:
    path.write_text(
        json.dumps(stats.to_dict(), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def _coerce_stat_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, Decimal):
        if value == value.to_integral_value():
            return int(value)
        return float(value)
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            if any(ch in text for ch in (".", "e", "E")):
                return float(text)
            return int(text)
        except ValueError:
            return text
    return value


def _column_stats_from_summarize_row(row: dict[str, Any]) -> ColumnStats:
    null_raw = row.get("null_percentage")
    null_pct: float | None = None
    if null_raw is not None:
        null_pct = float(null_raw)

    return ColumnStats(
        null_pct=null_pct,
        min=_coerce_stat_value(row.get("min")),
        max=_coerce_stat_value(row.get("max")),
        avg=_coerce_stat_value(row.get("avg")),
        std=_coerce_stat_value(row.get("std")),
        q25=_coerce_stat_value(row.get("q25")),
        q50=_coerce_stat_value(row.get("q50")),
        q75=_coerce_stat_value(row.get("q75")),
    )


def generate_stats(
    session: DuckDBSession,
    *,
    sample_threshold: int = 100_000,
    include_attached: bool = False,
) -> StatsBundle:
    if session.active_db is None:
        raise ValueError("No active database connection")

    tables: dict[str, TableStats] = {}
    for table in session.list_tables(native_only=not include_attached):
        profile = session.profile_table(table["name"], sample_threshold=sample_threshold)
        columns = {
            str(row["column_name"]): _column_stats_from_summarize_row(row)
            for row in profile["profile"]
        }
        sampled = bool(profile["sampled"])
        row_count = int(profile["row_count"])
        sample_size = min(row_count, sample_threshold) if sampled else None
        tables[table["name"]] = TableStats(
            row_count=row_count,
            sampled=sampled,
            sample_size=sample_size,
            columns=columns,
        )

    generated_at = (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )
    return StatsBundle(generated_at=generated_at, tables=tables)


def validate_metadata(
    meta: DatasetMeta,
    session: DuckDBSession,
    *,
    strict: bool = False,
) -> ValidationReport:
    issues: list[ValidationIssue] = []
    db_tables = {table["name"] for table in session.list_tables()}

    for table_name, table_meta in meta.tables.items():
        if table_name not in db_tables:
            level: ValidationLevel = "error" if strict else "warning"
            issues.append(
                ValidationIssue(
                    level=level,
                    message=f"metadata table {table_name!r} not found in database",
                )
            )
            continue
        db_columns = {
            column["name"]
            for column in session.describe_table(table_name)["columns"]
        }
        for column_name in table_meta.columns:
            if column_name not in db_columns:
                issues.append(
                    ValidationIssue(
                        level="warning",
                        message=(
                            f"metadata column {table_name}.{column_name!r} "
                            "not found in database"
                        ),
                    )
                )

    for table_name in sorted(db_tables - set(meta.tables)):
        issues.append(
            ValidationIssue(
                level="info",
                message=f"database table {table_name!r} has no metadata entry",
            )
        )

    return ValidationReport(issues=tuple(issues))


class MetadataContext:
    def __init__(self, meta: DatasetMeta, stats: StatsBundle | None = None) -> None:
        self.meta = meta
        self.stats = stats
        self._explore_by_table = {hint.table: hint for hint in meta.explore}

    def enrich_table_list(self, tables: list[dict[str, Any]]) -> list[dict[str, Any]]:
        enriched: list[dict[str, Any]] = []
        for table in tables:
            name = table["name"]
            table_meta = self.meta.tables.get(name)
            hint = self._explore_by_table.get(name)
            payload = dict(table)
            if table_meta and table_meta.description:
                payload["description"] = table_meta.description
            if hint:
                if hint.summary:
                    payload["explore_summary"] = hint.summary
                if hint.hint:
                    payload["explore_hint"] = hint.hint
            enriched.append(payload)
        return enriched

    def enrich_table_describe(self, table: dict[str, Any]) -> dict[str, Any]:
        name = table["name"]
        table_meta = self.meta.tables.get(name)
        table_stats = self.stats.tables.get(name) if self.stats else None
        payload: dict[str, Any] = {"name": name, "columns": []}

        if table_meta:
            if table_meta.description:
                payload["description"] = table_meta.description
            if table_meta.scope:
                payload["scope"] = table_meta.scope
            if table_meta.completeness:
                payload["completeness"] = table_meta.completeness
            if table_meta.known_issues:
                payload["known_issues"] = table_meta.known_issues

        hint = self._explore_by_table.get(name)
        if hint:
            if hint.summary:
                payload["explore_summary"] = hint.summary
            if hint.hint:
                payload["explore_hint"] = hint.hint

        if table_stats:
            if table_stats.row_count is not None:
                payload["row_count"] = table_stats.row_count
            if table_stats.sampled is not None:
                payload["stats_sampled"] = table_stats.sampled
            if table_stats.sample_size is not None:
                payload["stats_sample_size"] = table_stats.sample_size

        for column in table["columns"]:
            col_payload = dict(column)
            if table_meta:
                col_meta = table_meta.columns.get(column["name"])
                if col_meta:
                    col_payload.update(col_meta.to_dict())
            if table_stats:
                col_stats = table_stats.columns.get(column["name"])
                if col_stats:
                    stats_dict = col_stats.to_dict()
                    if stats_dict:
                        col_payload["stats"] = stats_dict
            payload["columns"].append(col_payload)
        return payload

    def database_info(self, tables: list[dict[str, Any]]) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "title": self.meta.title,
            "short_name": self.meta.short_name,
            "description": self.meta.description,
            "welcome": self.meta.welcome,
            "example_questions": list(self.meta.example_questions),
            "explore": [
                {
                    "table": hint.table,
                    "summary": hint.summary,
                    "hint": hint.hint,
                }
                for hint in self.meta.explore
            ],
            "tables": [
                {
                    "name": table["name"],
                    "description": self.meta.tables.get(table["name"], TableMeta()).description,
                }
                for table in tables
            ],
        }
        for key in (
            "source",
            "source_url",
            "about",
            "about_url",
            "license",
            "license_url",
            "version",
            "updated",
        ):
            value = getattr(self.meta, key)
            if value:
                payload[key] = value
        if self.stats and self.stats.generated_at:
            payload["stats_generated_at"] = self.stats.generated_at
        return payload

    def build_server_instructions(self) -> str:
        lines = [
            f"You are connected to {self.meta.server_name} (read-only).",
            "",
        ]
        if self.meta.welcome:
            lines.extend([self.meta.welcome.strip(), ""])
        if self.meta.description:
            lines.extend([self.meta.description.strip(), ""])

        if self.meta.explore:
            lines.extend(["", "Suggested exploration:"])
            for hint in self.meta.explore:
                summary = hint.summary or "See describe_table for details"
                lines.append(f"- {hint.table}: {summary}")
                if hint.hint:
                    lines.append(f"  Hint: {hint.hint}")

        if self.meta.example_questions:
            lines.extend(["", "Example questions users might ask:"])
            for question in self.meta.example_questions:
                lines.append(f"- {question}")

        lines.extend(
            [
                "",
                "Workflow:",
                "1. database_info() — full dataset overview (call once at session start)",
                "2. list_tables() / describe_table() — schema + documentation",
                "3. run_query_json() — small aggregations / checks (JSON in context)",
                "4. run_query() — larger results in the table viewer",
                "5. value_counts() — categorical column distributions",
                "",
                "Read-only: SELECT only. No CREATE, INSERT, UPDATE, DELETE, ATTACH.",
                "Never use run_query to peek at schema — use describe_table.",
            ]
        )
        return "\n".join(lines)


def log_validation_report(report: ValidationReport) -> None:
    for issue in report.issues:
        if issue.level == "info":
            continue
        print(f"{issue.level}: {issue.message}", file=sys.stderr)


def _default_title(db_stem: str) -> str:
    return db_stem.replace("_", " ").replace("-", " ").strip().title() or db_stem


def build_metadata_template(
    session: DuckDBSession,
    *,
    title: str | None = None,
    include_attached: bool = False,
) -> str:
    if session.active_db is None:
        raise ValueError("No active database connection")

    tables = session.list_tables(native_only=not include_attached)
    stem = session.active_db.stem
    display_title = title or _default_title(stem)

    payload: dict[str, Any] = {
        "title": display_title,
        "short_name": stem,
        "description": "Describe this dataset.\n",
        "welcome": f"This is {display_title}.\n",
        "example_questions": [
            "What tables are available?",
            "Summarize the main facts in this dataset.",
        ],
        "explore": [],
        "tables": {},
    }

    for index, table in enumerate(tables):
        table_name = table["name"]
        payload["tables"][table_name] = {
            "description": f"Describe the {table_name} table.\n",
            "columns": {
                column["name"]: {
                    "description": f"{column['name']} ({column['type']})",
                }
                for column in table["columns"]
            },
        }
        if index == 0:
            payload["explore"] = [
                {
                    "table": table_name,
                    "summary": f"Start with {table_name}",
                    "hint": "Add exploration hints here.",
                }
            ]

    return yaml.dump(payload, default_flow_style=False, sort_keys=False, allow_unicode=True)


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _optional_int(value: Any) -> int | None:
    if value is None:
        return None
    return int(value)


def _optional_float(value: Any) -> float | None:
    if value is None:
        return None
    return float(value)
