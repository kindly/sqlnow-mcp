from __future__ import annotations

import pytest

from sqlnow_mcp.resource_limits import format_bytes, resolve_memory_limit, system_ram_bytes


def test_format_bytes() -> None:
    assert format_bytes(2 * 1024**3).endswith("GiB")
    assert format_bytes(512 * 1024**2).endswith("MiB")


def test_resolve_memory_limit_absolute() -> None:
    assert resolve_memory_limit("256MiB") == "256MiB"


def test_resolve_memory_limit_percentage() -> None:
    total = system_ram_bytes()
    resolved = resolve_memory_limit("50%")
    expected = format_bytes(total // 2)
    assert resolved == expected


def test_resolve_memory_limit_invalid_percentage() -> None:
    with pytest.raises(ValueError):
        resolve_memory_limit("0%")
