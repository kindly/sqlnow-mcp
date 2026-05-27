import json

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from sqlnow_mcp.table_result import (
    MAX_CELL_CHARS,
    MAX_ROW_BYTES,
    MAX_TOOL_PAYLOAD_BYTES,
    TablePayloadError,
    fit_table_response,
    normalize_sample_table,
    normalize_value_counts,
    payload_json_bytes,
    prepare_row,
    table_from_headers_rows,
    table_summary_text,
    truncate_cell,
)


def test_truncate_cell() -> None:
    assert truncate_cell("short") == "short"
    assert truncate_cell("x" * 150) == ("x" * MAX_CELL_CHARS) + "…"


def test_prepare_row_unchanged_when_small() -> None:
    row = prepare_row({"a": "hello", "b": "world"})
    assert row == {"a": "hello", "b": "world"}


def test_prepare_row_truncates_oversized_cells() -> None:
    big = "z" * 600_000
    row = prepare_row({"a": big, "b": big})
    assert len(row["a"]) == MAX_CELL_CHARS + 1
    assert row["a"].endswith("…")
    assert len(json.dumps(row).encode()) <= MAX_ROW_BYTES


def test_prepare_row_rejects_absurd_width() -> None:
    columns = {f"col_{i}": "x" * 200 for i in range(12_000)}
    with pytest.raises(TablePayloadError, match="too big"):
        prepare_row(columns)


def test_fit_table_response_keeps_small_payload() -> None:
    payload = {
        "columns": ["id"],
        "rows": [{"id": str(i)} for i in range(10)],
        "complete": True,
    }
    out = fit_table_response(payload)
    assert len(out["rows"]) == 10
    assert payload_json_bytes(out) <= MAX_TOOL_PAYLOAD_BYTES


def test_fit_table_response_shrinks_page_to_budget() -> None:
    rows = [{"text": "x" * 2_000} for _ in range(800)]
    payload = {"columns": ["text"], "rows": rows, "complete": True, "has_more": False}
    out = fit_table_response(payload)
    assert len(out["rows"]) < len(rows)
    assert payload_json_bytes(out) <= MAX_TOOL_PAYLOAD_BYTES
    assert out["has_more"] is True
    assert out["complete"] is False


def test_fit_table_response_sets_loading_for_query_pages() -> None:
    rows = [{"text": "y" * 2_000} for _ in range(800)]
    payload = {
        "query_id": "abc123",
        "columns": ["text"],
        "rows": rows,
        "complete": True,
        "loading": False,
        "has_more": False,
    }
    out = fit_table_response(payload)
    assert len(out["rows"]) < len(rows)
    assert out["has_more"] is True
    assert out["loading"] is True


def test_fit_table_response_allows_single_large_row_under_row_cap() -> None:
    row = {"blob": "q" * (MAX_ROW_BYTES // 2)}
    payload = {"columns": ["blob"], "rows": [row], "complete": True}
    out = fit_table_response(payload)
    assert len(out["rows"]) == 1
    assert payload_json_bytes(out) <= MAX_ROW_BYTES


def test_table_from_headers_rows() -> None:
    payload = table_from_headers_rows(
        ["id", "name"],
        [["1", "alpha"]],
        types=["INTEGER", "VARCHAR"],
        query_id="abc",
        loading=True,
    )
    assert payload["columns"] == ["id", "name"]
    assert payload["rows"] == [{"id": "1", "name": "alpha"}]
    assert payload["types"] == ["INTEGER", "VARCHAR"]
    assert payload["loading"] is True


def test_normalize_sample_table() -> None:
    payload = normalize_sample_table(
        {"table": "items", "rows": [{"id": "1", "name": "a"}]}
    )
    assert payload["title"] == "items"
    assert payload["rows"][0]["name"] == "a"


def test_normalize_value_counts() -> None:
    payload = normalize_value_counts(
        {"table": "colors", "column": "c", "rows": [{"value": "red", "count": "2"}]}
    )
    assert payload["title"] == "colors.c"
    assert "value" in payload["columns"]


def test_table_summary_text_partial_query() -> None:
    text = table_summary_text(
        {
            "columns": ["a", "b"],
            "rows": [{}] * 50,
            "query_id": "x",
            "total_rows": 12_500,
            "row_cap": 100_000,
            "has_more": True,
            "loading": True,
            "complete": False,
        }
    )
    assert "preview only" in text
    assert "12,500" in text
    assert "50 preview" in text
    assert "total_rows=12500" in text
    assert "not 50" in text


def test_table_summary_text_complete_query() -> None:
    text = table_summary_text(
        {
            "columns": ["a"],
            "rows": [{}, {}],
            "query_id": "x",
            "total_rows": 2,
            "row_cap": 100_000,
            "has_more": False,
            "complete": True,
        }
    )
    assert "Complete interactive table result" in text
    assert "2 row(s)" in text


def test_table_summary_text_static_table() -> None:
    text = table_summary_text(
        {"columns": ["a"], "rows": [{}], "title": "items"}
    )
    assert "source: items" in text


@pytest.mark.asyncio
async def test_run_query_tool_error_on_row_too_big(mcp_server) -> None:
    async with Client(mcp_server) as client:
        await client.call_tool("use_memory", {})
        huge = "h" * 200
        cols = ", ".join(f"'{huge}' AS c{i}" for i in range(12_000))
        with pytest.raises(ToolError, match="too big"):
            await client.call_tool(
                "run_query",
                {"sql": f"SELECT {cols}"},
            )


@pytest.mark.asyncio
async def test_run_query_fits_wide_result_to_budget(mcp_server) -> None:
    async with Client(mcp_server) as client:
        await client.call_tool("use_memory", {})
        result = await client.call_tool(
            "run_query",
            {
                "sql": "SELECT i, repeat('w', 1500) AS txt FROM range(2500) t(i)",
                "limit": 2500,
            },
        )
        assert result.is_error is False
        data = result.data
        assert len(data["rows"]) < 2500
        assert data["total_rows"] == 2500
        assert data["has_more"] is True
        assert payload_json_bytes(data) <= MAX_TOOL_PAYLOAD_BYTES
        assert "total_rows=2500" in result.content[0].text
