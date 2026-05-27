from __future__ import annotations

from importlib.resources import files

from fastmcp import FastMCP
from fastmcp.apps.config import AppConfig

TABLE_URI = "ui://sqlnow/table.html"
TABLE_APP = AppConfig(resourceUri=TABLE_URI)
FETCH_PAGE_APP = AppConfig(resourceUri=TABLE_URI, visibility=["app"])


def load_table_html() -> str:
    return files("sqlnow_mcp").joinpath("ui", "table.html").read_text(encoding="utf-8")


def register_table_ui(mcp: FastMCP) -> None:
    @mcp.resource(TABLE_URI)
    def table_viewer() -> str:
        """Interactive glide-data-grid table viewer for query results."""
        return load_table_html()
