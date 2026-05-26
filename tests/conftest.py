import pytest
from pathlib import Path

from sqlnow_mcp.db import DuckDBSession
from sqlnow_mcp.server import build_local_server


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    d = tmp_path / "data"
    d.mkdir()
    return d


@pytest.fixture
def session(data_dir: Path) -> DuckDBSession:
    s = DuckDBSession(data_dir=data_dir, allow_external=True)
    s.use_memory()
    return s


@pytest.fixture
def mcp_server(data_dir: Path) -> object:
    session = DuckDBSession(data_dir=data_dir, allow_external=True)
    return build_local_server(session)
