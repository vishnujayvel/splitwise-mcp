"""Public MCP contract tests for order-aware duplicate detection."""

import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from splitwise_mcp.server import list_tools
from splitwise_mcp.tools import handle_check_duplicate


class RecordingCache:
    def __init__(self):
        self.calls = []

    def check_duplicate(self, description, amount, date, *, order_id=None):
        self.calls.append(
            {
                "description": description,
                "amount": amount,
                "date": date,
                "order_id": order_id,
            }
        )
        return {
            "is_duplicate": False,
            "reason": "No duplicate found",
            "existing_expense_id": None,
            "confidence": 0.0,
        }


def test_check_duplicate_handler_forwards_optional_order_id():
    cache = RecordingCache()
    result = asyncio.run(
        handle_check_duplicate(
            cache,
            {
                "description": "Weekly lesson with Tutor",
                "amount": 185,
                "date": "2026-04-01",
                "group_id": "group-1",
                "order_id": "lesson-2026-04-01",
            },
        )
    )

    assert result["is_duplicate"] is False
    assert cache.calls == [
        {
            "description": "Weekly lesson with Tutor",
            "amount": 185.0,
            "date": "2026-04-01",
            "order_id": "lesson-2026-04-01",
        }
    ]


def test_check_duplicate_schema_exposes_optional_order_id():
    tools = {tool.name: tool for tool in asyncio.run(list_tools())}
    schema = tools["splitwise_check_duplicate"].inputSchema

    assert "order_id" in schema["properties"]
    assert "order_id" not in schema["required"]
