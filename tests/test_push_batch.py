"""
Tests for the splitwise_push_batch tool.

All Splitwise HTTP traffic is mocked; no live API is ever called.
"""

import asyncio
import os
import sys
import tempfile
from itertools import count
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from splitwise_mcp.batch import MAX_BATCH_SIZE, handle_push_batch
from splitwise_mcp.cache import CacheManager
from splitwise_mcp.client import SplitwiseClient
from splitwise_mcp.server import call_tool, list_tools

CONFIG = {"api_key": "k", "group_id": "7", "payer_id": "1", "partner_id": "2"}


def row(order_id="A-1", **overrides):
    base = {
        "order_id": order_id,
        "source": "shop",
        "title": f"Purchase {order_id}",
        "cost": 5.49,
        "date": "2026-01-02",
        "split_ratio": "50/50",
        "comment": None,
        "category": None,
    }
    base.update(overrides)
    return base


@pytest.fixture
def cache():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    c = CacheManager(path)
    yield c
    c.close()
    os.unlink(path)


@pytest.fixture
def client():
    return SplitwiseClient(CONFIG)


class FakeSplitwise:
    """Stands in for requests.post; records calls, can fail on chosen titles."""

    def __init__(self, fail_titles=(), fail_comments=False, first_id=1000):
        self.ids = count(first_id)
        self.fail_titles = set(fail_titles)
        self.fail_comments = fail_comments
        self.creates = []
        self.comments = []

    def __call__(self, url, headers=None, data=None, **kwargs):
        resp = Mock()
        if url.endswith("/create_expense"):
            self.creates.append(data)
            if data["description"] in self.fail_titles:
                resp.status_code = 500
                resp.text = "server exploded"
                return resp
            resp.status_code = 200
            resp.json.return_value = {"expenses": [{"id": next(self.ids), "cost": data["cost"]}]}
        elif url.endswith("/create_comment"):
            self.comments.append(data)
            if self.fail_comments:
                resp.status_code = 500
                resp.text = "no comments today"
                return resp
            resp.status_code = 200
            resp.json.return_value = {"comment": {"id": 5, "content": data["content"]}}
        else:  # pragma: no cover
            raise AssertionError(f"unexpected URL {url}")
        return resp


def push(cache, client, expenses, **extra):
    return asyncio.run(handle_push_batch(cache, client, {"expenses": expenses, **extra}))


class TestSuccess:
    def test_created_with_partner_remainder_and_comment(self, cache, client):
        fake = FakeSplitwise()
        with patch("requests.post", fake):
            out = push(cache, client, [row(comment="from import #4")])

        r = out["results"][0]
        assert r["status"] == "created"
        assert r["expense_id"] == 1000 and isinstance(r["expense_id"], int)
        assert r["owed"] == {"payer": 2.74, "partner": 2.75}
        assert r["error"] is None
        assert r["order_id"] == "A-1" and r["source"] == "shop"
        assert out["summary"] == {"created": 1, "duplicate": 0, "error": 0}

        sent = fake.creates[0]
        assert sent["users__0__owed_share"] == "2.74"
        assert sent["users__1__owed_share"] == "2.75"
        assert sent["details"] == "Order #A-1"
        assert fake.comments == [{"expense_id": "1000", "content": "from import #4"}]

    def test_no_comment_call_without_comment(self, cache, client):
        fake = FakeSplitwise()
        with patch("requests.post", fake):
            push(cache, client, [row()])
        assert fake.comments == []

    def test_created_expense_lands_in_cache_with_raw_json(self, cache, client):
        with patch("requests.post", FakeSplitwise()):
            push(cache, client, [row()])
        found = cache.find_by_order_id("A-1")
        assert found["expense_id"] == "1000"
        raw = cache.conn.execute("SELECT raw_json FROM splitwise_cache").fetchone()["raw_json"]
        assert raw is not None

    def test_split_ratio_formats_and_default(self, cache, client):
        fake = FakeSplitwise()
        rows = [
            row("A", cost=10.00, split_ratio="60/40", title="Sixty"),
            row("B", cost=10.00, split_ratio="payer:7.00,partner:3.00", title="Exact"),
            row("C", cost=0.01, split_ratio=None, title="Penny"),
        ]
        with patch("requests.post", fake):
            out = push(cache, client, rows)
        assert [r["owed"] for r in out["results"]] == [
            {"payer": 6.00, "partner": 4.00},
            {"payer": 7.00, "partner": 3.00},
            {"payer": 0.00, "partner": 0.01},
        ]

    def test_numeric_category_sent_as_category_id(self, cache, client):
        fake = FakeSplitwise()
        with patch("requests.post", fake):
            push(cache, client, [row("A", category="13"), row("B", category="Groceries", title="B")])
        assert fake.creates[0]["category_id"] == "13"
        assert "category_id" not in fake.creates[1]

    def test_remainder_to_payer_config_is_honored(self, cache):
        client = SplitwiseClient({**CONFIG, "remainder_to": "payer"})
        with patch("requests.post", FakeSplitwise()):
            out = push(cache, client, [row()])
        assert out["results"][0]["owed"] == {"payer": 2.75, "partner": 2.74}


class TestDuplicates:
    def test_existing_order_id_is_duplicate_and_not_created(self, cache, client):
        fake = FakeSplitwise()
        with patch("requests.post", fake):
            first = push(cache, client, [row()])
            again = push(cache, client, [row()])

        r = again["results"][0]
        assert r["status"] == "duplicate"
        assert r["expense_id"] == first["results"][0]["expense_id"]
        assert r["error"]
        assert again["summary"] == {"created": 0, "duplicate": 1, "error": 0}
        assert len(fake.creates) == 1

    def test_same_order_id_twice_in_one_batch(self, cache, client):
        fake = FakeSplitwise()
        with patch("requests.post", fake):
            out = push(cache, client, [row("A"), row("A", title="Different title")])
        assert [r["status"] for r in out["results"]] == ["created", "duplicate"]
        assert len(fake.creates) == 1

    def test_distinct_order_ids_with_similar_titles_both_created(self, cache, client):
        fake = FakeSplitwise()
        with patch("requests.post", fake):
            out = push(cache, client, [
                row("A", title="Weekly lesson Mon"), row("B", title="Weekly lesson Tue"),
            ])
        assert out["summary"]["created"] == 2


class TestErrorsContinue:
    def test_mid_batch_api_error_does_not_stop_the_batch(self, cache, client):
        fake = FakeSplitwise(fail_titles={"Bad one"})
        rows = [row("A", title="Good 1"), row("B", title="Bad one"), row("C", title="Good 3")]
        with patch("requests.post", fake):
            out = push(cache, client, rows)

        assert [r["status"] for r in out["results"]] == ["created", "error", "created"]
        bad = out["results"][1]
        assert bad["expense_id"] is None and "server exploded" in bad["error"]
        assert out["summary"] == {"created": 2, "duplicate": 0, "error": 1}
        # failed row released its reservation, so a retry is not blocked as a duplicate
        with patch("requests.post", FakeSplitwise()):
            retry = push(cache, client, [rows[1]])
        assert retry["results"][0]["status"] == "created"

    @pytest.mark.parametrize("bad_row,fragment", [
        (row(order_id=""), "order_id"),
        (row(title=""), "title"),
        (row(cost="12"), "cost"),
        (row(cost=0), "cost"),
        (row(cost=True), "cost"),
        (row(date="01/02/2026"), "date"),
        (row(split_ratio="60/50"), "split_ratio"),
        (row(split_ratio="garbage"), "split_ratio"),
        ("not a dict", "object"),
    ])
    def test_invalid_rows_error_without_api_call(self, cache, client, bad_row, fragment):
        fake = FakeSplitwise()
        with patch("requests.post", fake):
            out = push(cache, client, [bad_row, row("OK")])
        assert out["results"][0]["status"] == "error"
        assert fragment in out["results"][0]["error"]
        assert out["results"][1]["status"] == "created"
        assert len(fake.creates) == 1

    def test_comment_failure_keeps_expense_created(self, cache, client):
        fake = FakeSplitwise(fail_comments=True)
        with patch("requests.post", fake):
            out = push(cache, client, [row(comment="hello")])
        r = out["results"][0]
        assert r["status"] == "created" and r["expense_id"] == 1000
        assert "comment failed" in r["error"]
        assert out["summary"]["created"] == 1

    def test_unexpected_exception_in_a_row_is_contained(self, cache, client):
        with patch("requests.post", FakeSplitwise()), \
             patch("splitwise_mcp.batch.handle_reserve_expense", side_effect=[RuntimeError("db gone"), {
                 "reservation_id": None, "is_duplicate": True, "reason": "dup", "existing_expense_id": "9"}]):
            out = push(cache, client, [row("A"), row("B", title="B")])
        assert [r["status"] for r in out["results"]] == ["error", "duplicate"]
        assert "db gone" in out["results"][0]["error"]


class TestDryRun:
    def test_makes_no_api_calls_and_no_reservations(self, cache, client):
        boom = Mock(side_effect=AssertionError("network call during dry run"))
        with patch("requests.post", boom), patch("requests.get", boom):
            out = push(cache, client, [row("A"), row("B", title="B", cost=10.00, split_ratio="60/40")], dry_run=True)

        boom.assert_not_called()
        assert [r["status"] for r in out["results"]] == ["dry_run", "dry_run"]
        assert all(r["expense_id"] is None for r in out["results"])
        assert out["results"][0]["owed"] == {"payer": 2.74, "partner": 2.75}
        assert out["results"][1]["owed"] == {"payer": 6.00, "partner": 4.00}
        assert out["summary"]["created"] == 0
        assert cache.conn.execute("SELECT COUNT(*) c FROM splitwise_reservations").fetchone()["c"] == 0
        assert cache.conn.execute("SELECT COUNT(*) c FROM splitwise_cache").fetchone()["c"] == 0

    def test_reports_duplicates_and_errors_without_creating(self, cache, client):
        with patch("requests.post", FakeSplitwise()):
            push(cache, client, [row("A")])
        boom = Mock(side_effect=AssertionError("network call during dry run"))
        with patch("requests.post", boom):
            out = push(cache, client, [row("A"), row("B", cost=-1)], dry_run=True)
        assert [r["status"] for r in out["results"]] == ["duplicate", "error"]
        assert out["results"][0]["expense_id"] == 1000
        boom.assert_not_called()


class TestLimitsAndContract:
    def test_more_than_100_rejected(self, cache, client):
        fake = FakeSplitwise()
        with patch("requests.post", fake):
            out = push(cache, client, [row(f"O-{i}") for i in range(MAX_BATCH_SIZE + 1)])
        assert out["status"] == "error" and "100" in out["error"]
        assert "results" not in out
        assert fake.creates == []

    def test_exactly_100_accepted_in_dry_run(self, cache, client):
        out = push(cache, client, [row(f"O-{i}", title=f"Item number {i} unique {i*7}") for i in range(100)], dry_run=True)
        assert len(out["results"]) == 100

    def test_missing_or_bad_expenses_argument(self, cache, client):
        assert asyncio.run(handle_push_batch(cache, client, {}))["status"] == "error"
        assert asyncio.run(handle_push_batch(cache, client, {"expenses": "nope"}))["status"] == "error"

    def test_empty_batch(self, cache, client):
        out = push(cache, client, [])
        assert out == {"results": [], "summary": {"created": 0, "duplicate": 0, "error": 0}}

    def test_result_shape(self, cache, client):
        with patch("requests.post", FakeSplitwise()):
            out = push(cache, client, [row()])
        assert set(out) == {"results", "summary"}
        assert set(out["results"][0]) == {"order_id", "source", "status", "expense_id", "owed", "error"}
        assert set(out["results"][0]["owed"]) == {"payer", "partner"}

    def test_tool_is_registered_with_schema(self):
        tools = {t.name: t for t in asyncio.run(list_tools())}
        schema = tools["splitwise_push_batch"].inputSchema
        assert schema["required"] == ["expenses"]
        assert schema["properties"]["expenses"]["maxItems"] == 100
        assert "dry_run" in schema["properties"]

    def test_routed_through_call_tool(self, cache, client):
        import json
        import splitwise_mcp.server as srv
        with patch.object(srv, "cache_manager", cache), patch.object(srv, "splitwise_client", client), \
             patch("requests.post", FakeSplitwise()):
            content = asyncio.run(call_tool("splitwise_push_batch", {"expenses": [row()]}))
        assert json.loads(content[0].text)["summary"]["created"] == 1
