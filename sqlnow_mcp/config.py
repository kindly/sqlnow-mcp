from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from sqlnow_mcp.db import DuckDBSession, DuckDBSessionError
from sqlnow_mcp.metadata import (
    MetadataContext,
    load_metadata,
    load_stats,
    log_validation_report,
    validate_metadata,
)
from sqlnow_mcp.resource_limits import resolve_memory_limit

FORBIDDEN_ALLOW_ROOTS = {Path("/"), Path()}

Transport = Literal["stdio", "http", "streamable-http", "sse"]


def default_allow_paths(explicit: tuple[Path, ...]) -> tuple[Path, ...]:
    return explicit if explicit else (Path.home(),)


def reject_unsafe_allow_paths(paths: tuple[Path, ...]) -> None:
    for path in paths:
        resolved = path.resolve()
        if resolved in FORBIDDEN_ALLOW_ROOTS:
            raise DuckDBSessionError(
                f"Refusing unsafe --allow-path {path!s} (would allow any file on disk)"
            )


@dataclass(frozen=True)
class LocalConfig:
    data_dir: Path
    allow_paths: tuple[Path, ...]
    allow_external: bool
    host: str = "127.0.0.1"
    port: int = 8000
    transport: Transport = "stdio"


@dataclass(frozen=True)
class PublishConfig:
    db_path: Path
    metadata_path: Path
    stats_path: Path | None = None
    host: str = "127.0.0.1"
    port: int = 8000
    transport: Transport = "stdio"
    strict_metadata: bool = False
    query_timeout_sec: float = 10.0
    memory_limit: str = "50%"
    threads: int = 1
    max_temp_directory_size: str | None = None


def create_session(cfg: LocalConfig) -> DuckDBSession:
    effective = default_allow_paths(cfg.allow_paths)
    reject_unsafe_allow_paths(effective)
    return DuckDBSession(
        data_dir=cfg.data_dir,
        allow_paths=effective,
        allow_external=cfg.allow_external,
    )


def create_publish_session(cfg: PublishConfig) -> tuple[DuckDBSession, MetadataContext]:
    db_path = cfg.db_path.resolve()
    if not db_path.exists():
        raise DuckDBSessionError(f"Database not found: {db_path}")

    memory_limit = resolve_memory_limit(cfg.memory_limit)
    session = DuckDBSession(
        data_dir=db_path.parent,
        allow_paths=(),
        allow_external=False,
        read_only=True,
        query_timeout_sec=cfg.query_timeout_sec,
    )
    session.open_publish_database(
        db_path,
        memory_limit=memory_limit,
        threads=cfg.threads,
        max_temp_directory_size=cfg.max_temp_directory_size,
    )

    meta = load_metadata(cfg.metadata_path.resolve())
    stats = load_stats(cfg.stats_path.resolve() if cfg.stats_path else None)
    meta_ctx = MetadataContext(meta, stats)

    report = validate_metadata(meta, session, strict=cfg.strict_metadata)
    log_validation_report(report)
    if cfg.strict_metadata and report.has_errors():
        messages = "; ".join(issue.message for issue in report.errors)
        raise DuckDBSessionError(f"Metadata validation failed: {messages}")

    return session, meta_ctx
