from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from sqlnow_mcp.db import DuckDBSession, DuckDBSessionError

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


def create_session(cfg: LocalConfig) -> DuckDBSession:
    effective = default_allow_paths(cfg.allow_paths)
    reject_unsafe_allow_paths(effective)
    return DuckDBSession(
        data_dir=cfg.data_dir,
        allow_paths=effective,
        allow_external=cfg.allow_external,
    )
