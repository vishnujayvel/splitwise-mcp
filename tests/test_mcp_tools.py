"""
End-to-end tests for every MCP tool, called the way an MCP client calls them.

Each test goes through ``server.call_tool`` (and one class through a real MCP
client session), so routing, argument handling, the Splitwise client and the
SQLite cache are all exercised together. The Splitwise HTTP API is replaced by
``FakeSplitwiseAPI``; nothing here touches the network.
"""

import asyncio
import json
from datetime import datetime, timedelta

import pytest
import requests

import splitwise_mcp.server as srv
from splitwise_mcp.cache import CacheManager
from splitwise_mcp.client import SplitwiseClient

from fake_splitwise import CONFIG, GROUP_ID, PARTNER_ID, PAYER_ID, FakeSplitwiseAPI

ALL_TOOLS = {
    "splitwise_check_duplicate",
    "splitwise_reserve_expense",
    "splitwise_create_expense",
    "splitwise_push_batch",
    "splitwise_create_comment",
    "splitwise_sync_cache",
    "splitwise_get_expenses",
    "splitwise_delete_expense",
    "splitwise_find_by_order_id",
}


@pytest.fixture
def api(monkeypatch):
    return FakeSplitwiseAPI().install(monkeypatch)


@pytest.fixture
def cache(tmp_path):
    c = CacheManager(str(tmp_path / "cache.db"))
    yield c
    c.close()


@pytest.fixture
def client():
    return SplitwiseClient(CONFIG)


@pytest.fixture
def server(monkeypatch, api, cache, client):
    """Wire the module-level server state the way main() does."""
    monkeypatch.setattr(srv, "cache_manager", cache)
    monkeypatch.setattr(srv, "splitwise_client", client)
    return srv


def call(name, **arguments):
    content = asyncio.run(srv.call_tool(name, arguments))
    assert len(content) == 1 and content[0].type == "text"
    return json.loads(content[0].text)


def reserve(description="Costco run", amount=84.20, date="2026-03-04", order_id="ORD-1"):
    return call("splitwise_reserve_expense", description=description, amount=amount,
                date=date, group_id=GROUP_ID, order_id=order_id)


def create(reservation_id, description="Costco run", amount=84.20, date="2026-03-04",
           order_id="ORD-1", **extra):
    args = dict(reservation_id=reservation_id, description=description, amount=amount,
                date=date, group_id=GROUP_ID, payer_id=PAYER_ID, partner_id=PARTNER_ID,
                order_id=order_id)
    args.update(extra)
    return call("splitwise_create_expense", **args)


def reserve_and_create(**kw):
    create_extra = {k: kw.pop(k) for k in ("split_ratio", "category_id") if k in kw}
    r = reserve(**kw)
    assert r["reservation_id"], r
    return create(r["reservation_id"], **kw, **create_extra)


# --------------------------------------------------------------------------
# Tool listing and routing
# --------------------------------------------------------------------------

class TestToolListing:
    def test_every_tool_is_listed(self):
        tools = asyncio.run(srv.list_tools())
        assert {t.name for t in tools} == ALL_TOOLS

    @pytest.mark.parametrize("name", sorted(ALL_TOOLS))
    def test_schema_is_well_formed(self, name):
        tool = {t.name: t for t in asyncio.run(srv.list_tools())}[name]
        schema = tool.inputSchema
        assert tool.description
        assert schema["type"] == "object"
        assert set(schema.get("required", [])) <= set(schema["properties"])
        for prop in schema["properties"].values():
            assert "type" in prop and prop.get("description")

    @pytest.mark.parametrize("name", sorted(ALL_TOOLS))
    def test_every_listed_tool_is_routed(self, server, name):
        # Calling with no arguments must reach the handler (which reports the
        # missing argument), never the "Unknown tool" fallback.
        out = call(name)
        assert "Unknown tool" not in json.dumps(out)

    def test_unknown_tool(self, server):
        out = call("splitwise_launch_rocket")
        assert out == {"error": "Unknown tool: splitwise_launch_rocket", "status": "error"}

    def test_not_initialized(self, monkeypatch):
        monkeypatch.setattr(srv, "cache_manager", None)
        monkeypatch.setattr(srv, "splitwise_client", None)
        assert call("splitwise_get_expenses", group_id=GROUP_ID, start_date="2026-01-01") == {
            "error": "Server not initialized", "status": "error"}

    def test_unexpected_exception_is_reported_not_raised(self, server, monkeypatch):
        async def boom(*a, **k):
            raise RuntimeError("kaboom")
        monkeypatch.setattr(srv, "handle_find_by_order_id", boom)
        out = call("splitwise_find_by_order_id", order_id="X")
        assert out == {"error": "kaboom", "status": "error", "tool": "splitwise_find_by_order_id"}


# --------------------------------------------------------------------------
# splitwise_check_duplicate
# --------------------------------------------------------------------------

class TestCheckDuplicate:
    def args(self, **kw):
        base = dict(description="Costco run", amount=84.20, date="2026-03-04", group_id=GROUP_ID)
        base.update(kw)
        return base

    def test_empty_cache_is_not_duplicate(self, server, api):
        out = call("splitwise_check_duplicate", **self.args())
        assert out == {"is_duplicate": False, "reason": "No duplicate found",
                       "existing_expense_id": None, "similarity_score": 0.0}
        assert api.calls == []  # cache only, no API call

    def test_created_expense_is_duplicate(self, server):
        created = reserve_and_create()
        out = call("splitwise_check_duplicate", **self.args(amount=84.70, date="2026-03-06"))
        assert out["is_duplicate"] is True
        assert out["existing_expense_id"] == created["expense_id"]
        assert out["similarity_score"] == 1.0

    def test_different_order_ids_are_not_duplicates(self, server):
        reserve_and_create(order_id="ORD-1")
        out = call("splitwise_check_duplicate", **self.args(order_id="ORD-2"))
        assert out["is_duplicate"] is False

    def test_far_apart_dates_are_not_duplicates(self, server):
        reserve_and_create()
        out = call("splitwise_check_duplicate", **self.args(date="2026-04-04"))
        assert out["is_duplicate"] is False

    def test_pending_reservation_counts(self, server):
        reserve()
        out = call("splitwise_check_duplicate", **self.args())
        assert out["is_duplicate"] is True and "Pending reservation" in out["reason"]

    def test_missing_argument(self, server):
        out = call("splitwise_check_duplicate", description="x", amount=1, group_id=GROUP_ID)
        assert out == {"error": "Missing required argument: 'date'", "status": "error"}

    def test_bad_date(self, server):
        out = call("splitwise_check_duplicate", **self.args(date="03/04/2026"))
        assert out["status"] == "error" and "Failed to check duplicate" in out["error"]


# --------------------------------------------------------------------------
# splitwise_reserve_expense
# --------------------------------------------------------------------------

class TestReserveExpense:
    def test_reserves(self, server, api):
        out = reserve()
        assert out["reservation_id"].startswith("temp_")
        assert out["is_duplicate"] is False
        expires = datetime.fromisoformat(out["expires_at"])
        assert timedelta(minutes=4) < expires - datetime.now() <= timedelta(minutes=5)
        assert api.calls == []

    def test_same_order_id_twice_is_blocked(self, server):
        first = reserve(order_id="ORD-9")
        second = reserve(description="Totally different", amount=3, order_id="ORD-9")
        assert first["reservation_id"] and second["reservation_id"] is None
        assert second["is_duplicate"] is True
        assert "pending reservation" in second["reason"]

    def test_already_synced_order_id_is_blocked(self, server, api):
        expense_id = api.add_expense("Old order", "10.00", "2025-12-01", "5.00", "5.00",
                                     details="Order #ORD-OLD")
        call("splitwise_sync_cache", group_id=GROUP_ID)
        out = reserve(description="Anything", amount=1, order_id="ORD-OLD")
        assert out["is_duplicate"] is True
        assert out["existing_expense_id"] == str(expense_id)

    def test_order_id_is_required(self, server):
        out = call("splitwise_reserve_expense", description="x", amount=1,
                   date="2026-01-01", group_id=GROUP_ID)
        assert out == {"error": "Missing required argument: 'order_id'", "status": "error"}


# --------------------------------------------------------------------------
# splitwise_create_expense
# --------------------------------------------------------------------------

class TestCreateExpense:
    def test_creates_with_exact_cents(self, server, api, cache):
        out = reserve_and_create(amount=5.49, order_id="A-1")
        assert out["status"] == "created"
        assert out["payer_owes"] == 2.74 and out["partner_owes"] == 2.75
        assert out["url"] == f"https://secure.splitwise.com/#/expenses/{out['expense_id']}"

        sent = api.calls[-1]["data"]
        assert sent["cost"] == "5.49"
        assert sent["group_id"] == GROUP_ID
        assert sent["users__0__user_id"] == PAYER_ID and sent["users__0__paid_share"] == "5.49"
        assert sent["users__1__user_id"] == PARTNER_ID and sent["users__1__paid_share"] == "0.00"
        assert sent["details"] == "Order #A-1"

        # Confirmed into the cache, reservation gone
        assert cache.find_by_order_id("A-1")["expense_id"] == out["expense_id"]
        assert cache.conn.execute("SELECT COUNT(*) FROM splitwise_reservations").fetchone()[0] == 0

    @pytest.mark.parametrize("ratio,payer,partner", [
        ("75/25", 75.00, 25.00),
        ("100/0", 100.00, 0.00),
        ("0/100", 0.00, 100.00),
        ("payer:60.01,partner:39.99", 60.01, 39.99),
    ])
    def test_split_ratios(self, server, ratio, payer, partner):
        out = reserve_and_create(amount=100, split_ratio=ratio)
        assert (out["payer_owes"], out["partner_owes"]) == (payer, partner)

    def test_category_is_sent(self, server, api):
        reserve_and_create(category_id=18)
        assert api.calls[-1]["data"]["category_id"] == "18"

    def test_invalid_ratio_cancels_reservation_and_sends_nothing(self, server, api):
        r = reserve()
        out = create(r["reservation_id"], split_ratio="60/60")
        assert out["status"] == "error" and "Invalid split_ratio" in out["error"]
        assert api.calls == []
        assert reserve()["reservation_id"]  # slot was released

    def test_numeric_ids_are_accepted(self, server):
        # MCP clients sometimes send numbers even though the schema says string
        r = reserve()
        out = create(r["reservation_id"], payer_id=int(PAYER_ID), partner_id=int(PARTNER_ID))
        assert out["status"] == "created"

    def test_wrong_payer_is_rejected(self, server, api):
        r = reserve()
        out = create(r["reservation_id"], payer_id="999")
        assert out["status"] == "error" and "payer_id mismatch" in out["error"]
        assert api.calls == []

    def test_wrong_partner_is_rejected(self, server):
        r = reserve()
        out = create(r["reservation_id"], partner_id="999")
        assert out["status"] == "error" and "partner_id mismatch" in out["error"]

    def test_http_error_cancels_reservation(self, server, api):
        api.fail_status["create_expense"] = 500
        r = reserve()
        out = create(r["reservation_id"])
        assert out["status"] == "error" and "Splitwise API error 500" in out["error"]
        assert reserve()["reservation_id"]

    def test_rejected_with_200_is_an_error(self, server, api, cache):
        # Splitwise answers 200 OK with an errors object when it rejects an expense
        api.reject["create_expense"] = {"cost": ["must be positive"]}
        r = reserve()
        out = create(r["reservation_id"])
        assert out["status"] == "error"
        assert "must be positive" in out["error"]
        assert cache.find_by_order_id("ORD-1") is None

    def test_timeout_keeps_reservation_so_retry_is_blocked(self, server, api):
        # The request timed out but Splitwise created the expense anyway.
        api.timeout_after_create = True
        r = reserve()
        out = create(r["reservation_id"])
        assert out["status"] == "error" and out["outcome"] == "unknown"
        assert len(api.live()) == 1

        # An immediate retry must not create a second expense
        retry = reserve()
        assert retry["reservation_id"] is None and retry["is_duplicate"] is True

        # After a sync the real expense is found by order ID
        api.timeout_after_create = False
        call("splitwise_sync_cache", group_id=GROUP_ID)
        found = call("splitwise_find_by_order_id", order_id="ORD-1")
        assert found["found"] is True

    def test_unknown_reservation_still_creates(self, server, api):
        out = create("temp_doesnotexist")
        assert out["status"] == "created_but_not_cached"
        assert "sync_cache" in out["warning"]
        assert len(api.live()) == 1

    def test_missing_argument(self, server):
        out = call("splitwise_create_expense", reservation_id="temp_x")
        assert out["status"] == "error" and "Missing required argument" in out["error"]


# --------------------------------------------------------------------------
# splitwise_push_batch
# --------------------------------------------------------------------------

class TestPushBatch:
    def rows(self):
        return [
            {"order_id": "B-1", "title": "Groceries", "cost": 10.01, "date": "2026-02-01",
             "comment": "imported"},
            {"order_id": "B-2", "title": "Gas", "cost": 40, "date": "2026-02-02",
             "split_ratio": "100/0", "category": "33"},
            {"order_id": "B-3", "title": "Bad", "cost": -1, "date": "2026-02-03"},
        ]

    def test_dry_run_sends_nothing(self, server, api):
        out = call("splitwise_push_batch", expenses=self.rows(), dry_run=True)
        assert [r["status"] for r in out["results"]] == ["dry_run", "dry_run", "error"]
        assert out["summary"] == {"created": 0, "duplicate": 0, "error": 1, "dry_run": 2}
        assert api.calls == []

    def test_push_then_repush_is_idempotent(self, server, api):
        out = call("splitwise_push_batch", expenses=self.rows())
        assert out["summary"] == {"created": 2, "duplicate": 0, "error": 1}
        first, second, bad = out["results"]
        assert first["owed"] == {"payer": 5.0, "partner": 5.01}
        assert second["owed"] == {"payer": 40.0, "partner": 0.0}
        assert "greater than zero" in bad["error"]
        assert len(api.live()) == 2
        assert [c["content"] for c in api.comments] == ["imported"]
        gas = next(e for e in api.live() if e["description"] == "Gas")
        assert gas["category"] == {"id": 33}

        again = call("splitwise_push_batch", expenses=self.rows())
        assert again["summary"] == {"created": 0, "duplicate": 2, "error": 1}
        assert len(api.live()) == 2

    def test_too_many_rows(self, server):
        rows = [{"order_id": str(i), "title": "t", "cost": 1, "date": "2026-01-01"} for i in range(101)]
        out = call("splitwise_push_batch", expenses=rows)
        assert out["status"] == "error" and "maximum 100" in out["error"]

    def test_missing_expenses(self, server):
        out = call("splitwise_push_batch")
        assert out == {"error": "Missing required argument: 'expenses'", "status": "error"}


# --------------------------------------------------------------------------
# splitwise_create_comment
# --------------------------------------------------------------------------

class TestCreateComment:
    def test_comments(self, server, api):
        created = reserve_and_create()
        out = call("splitwise_create_comment", expense_id=created["expense_id"], content="receipt in email")
        assert out["status"] == "created" and out["content"] == "receipt in email"
        assert api.comments[0]["relation_id"] == int(created["expense_id"])

    def test_unknown_expense(self, server):
        out = call("splitwise_create_comment", expense_id="123", content="hi")
        assert out["status"] == "error" and "404" in out["error"]

    def test_rejected_with_200_is_an_error(self, server, api):
        created = reserve_and_create()
        api.reject["create_comment"] = {"content": ["is too long"]}
        out = call("splitwise_create_comment", expense_id=created["expense_id"], content="x")
        assert out["status"] == "error" and "is too long" in out["error"]

    def test_missing_argument(self, server):
        out = call("splitwise_create_comment", expense_id="1")
        assert out == {"error": "Missing required argument: 'content'", "status": "error"}


# --------------------------------------------------------------------------
# splitwise_sync_cache
# --------------------------------------------------------------------------

class TestSyncCache:
    def test_first_sync_is_full_and_applies_deletions(self, server, api, cache):
        keep = api.add_expense("Rent", "2000.00", "2026-01-01", "1000.00", "1000.00")
        gone = api.add_expense("Mistake", "5.00", "2026-01-02", "2.50", "2.50", deleted=True)
        out = call("splitwise_sync_cache", group_id=GROUP_ID)
        assert out["mode"] == "full" and out["updated_after"] is None
        assert out["synced_count"] == 2
        assert out["cache_size"] == 1
        assert out["previous_last_sync"] is None and out["last_sync"]
        assert out["partner_balance"] == "1000.00" and out["balance_error"] is None
        ids = {e.expense_id for e in cache.get_expenses_for_timeframe("2000-01-01", "2100-01-01")}
        assert ids == {str(keep)} and str(gone) not in ids

    def test_cache_size_counts_every_date(self, server, api):
        # Expenses dated in the future or long ago are still in the cache
        api.add_expense("Next year", "1.00", "2099-01-01", "0.50", "0.50")
        api.add_expense("Long ago", "1.00", "2015-01-01", "0.50", "0.50")
        out = call("splitwise_sync_cache", group_id=GROUP_ID)
        assert out["cache_size"] == 2

    def test_incremental_fetches_only_changes(self, server, api):
        api.add_expense("Old", "1.00", "2026-01-01", "0.50", "0.50")
        first = call("splitwise_sync_cache", group_id=GROUP_ID)
        reserve_and_create(order_id="NEW-1")  # updated_at is now, after the watermark
        second = call("splitwise_sync_cache", group_id=GROUP_ID)
        assert second["mode"] == "incremental"
        assert second["updated_after"] == first["last_sync"]
        assert second["synced_count"] == 1
        assert second["cache_size"] == 2
        assert api.calls[-2]["params"]["updated_after"] == first["last_sync"]

    def test_deleted_in_app_is_removed_on_incremental(self, server, api, cache):
        call("splitwise_sync_cache", group_id=GROUP_ID)
        created = reserve_and_create()
        api.expenses[int(created["expense_id"])]["deleted_at"] = "2099-01-01T00:00:00Z"
        api.expenses[int(created["expense_id"])]["updated_at"] = "2099-01-01T00:00:00Z"
        out = call("splitwise_sync_cache", group_id=GROUP_ID)
        assert out["cache_size"] == 0
        assert cache.find_by_order_id("ORD-1") is None

    def test_window_does_not_move_watermark(self, server, api):
        first = call("splitwise_sync_cache", group_id=GROUP_ID)
        out = call("splitwise_sync_cache", group_id=GROUP_ID, since_date="2025-06-01")
        assert out["mode"] == "window" and out["updated_after"] == "2025-06-01T00:00:00Z"
        assert out["last_sync"] == first["last_sync"]

    def test_pages_through_large_groups(self, server, api):
        for i in range(250):
            api.add_expense(f"Item {i}", "1.00", "2026-01-01", "0.50", "0.50")
        out = call("splitwise_sync_cache", group_id=GROUP_ID, full=True)
        assert out["synced_count"] == 250 and out["cache_size"] == 250
        offsets = [c["params"]["offset"] for c in api.calls if c["endpoint"] == "get_expenses"]
        assert offsets == [0, 100, 200]

    def test_api_error(self, server, api, cache):
        api.fail_status["get_expenses"] = 401
        out = call("splitwise_sync_cache", group_id=GROUP_ID)
        assert out["status"] == "error" and "401" in out["error"]
        assert cache.get_last_sync() is None

    def test_balance_failure_does_not_fail_sync(self, server, api):
        api.fail_status["get_group"] = 503
        out = call("splitwise_sync_cache", group_id=GROUP_ID)
        assert out["partner_balance"] is None
        assert "503" in out["balance_error"]
        assert out["last_sync"]


# --------------------------------------------------------------------------
# splitwise_get_expenses
# --------------------------------------------------------------------------

class TestGetExpenses:
    def test_reports_stored_shares_in_range(self, server, api, cache):
        api.add_expense("Payer-heavy", "10.00", "2026-01-10", "7.00", "3.00")
        api.add_expense("Outside", "10.00", "2025-12-01", "5.00", "5.00")
        call("splitwise_sync_cache", group_id=GROUP_ID)
        out = call("splitwise_get_expenses", group_id=GROUP_ID,
                   start_date="2026-01-01", end_date="2026-01-31")
        assert out["total_count"] == 1
        e = out["expenses"][0]
        assert (e["description"], e["amount"], e["payer_owes"], e["partner_owes"]) == \
            ("Payer-heavy", 10.0, 7.0, 3.0)
        assert e["date"].startswith("2026-01-10")

    def test_no_api_call(self, server, api):
        call("splitwise_get_expenses", group_id=GROUP_ID, start_date="2026-01-01")
        assert api.calls == []

    def test_missing_start_date(self, server):
        out = call("splitwise_get_expenses", group_id=GROUP_ID)
        assert out == {"error": "Missing required argument: 'start_date'", "status": "error"}


# --------------------------------------------------------------------------
# splitwise_delete_expense
# --------------------------------------------------------------------------

class TestDeleteExpense:
    def test_deletes_from_splitwise_and_cache(self, server, api, cache):
        created = reserve_and_create()
        out = call("splitwise_delete_expense", expense_id=created["expense_id"], group_id=GROUP_ID)
        assert out == {"status": "deleted", "expense_id": created["expense_id"]}
        assert api.live() == []
        assert cache.find_by_order_id("ORD-1") is None

    def test_failed_delete_keeps_cache(self, server, api, cache):
        # Splitwise answers 200 OK with success=false when it did not delete
        created = reserve_and_create()
        api.reject["delete_expense"] = {"base": ["You do not have permission"]}
        out = call("splitwise_delete_expense", expense_id=created["expense_id"], group_id=GROUP_ID)
        assert out["status"] == "error" and "permission" in out["error"]
        assert cache.find_by_order_id("ORD-1") is not None
        assert len(api.live()) == 1

    def test_unknown_expense(self, server, api):
        out = call("splitwise_delete_expense", expense_id="424242", group_id=GROUP_ID)
        assert out["status"] == "error" and "not found" in out["error"].lower()

    def test_http_error(self, server, api):
        created = reserve_and_create()
        api.fail_status["delete_expense"] = 500
        out = call("splitwise_delete_expense", expense_id=created["expense_id"], group_id=GROUP_ID)
        assert out["status"] == "error" and "500" in out["error"]

    def test_refuses_expense_in_another_group(self, server, api, cache):
        other_id = api.add_expense("Other group dinner", "40.00", "2026-01-05", "20.00", "20.00")
        api.expenses[other_id]["group_id"] = int(GROUP_ID) + 1
        out = call("splitwise_delete_expense", expense_id=str(other_id), group_id=GROUP_ID)
        assert out["status"] == "error" and "not in the configured group" in out["error"]
        assert not any(c["endpoint"].startswith("delete_expense") for c in api.calls)
        assert api.expenses[other_id]["deleted_at"] is None

    def test_missing_argument(self, server):
        out = call("splitwise_delete_expense", group_id=GROUP_ID)
        assert out == {"error": "Missing required argument: 'expense_id'", "status": "error"}


# --------------------------------------------------------------------------
# splitwise_find_by_order_id
# --------------------------------------------------------------------------

class TestFindByOrderId:
    def test_found_after_create(self, server, api):
        created = reserve_and_create(order_id="113-6001239-5817844")
        out = call("splitwise_find_by_order_id", order_id="113-6001239-5817844")
        assert out["found"] is True
        assert out["expense"]["expense_id"] == created["expense_id"]
        assert out["expense"]["order_id"] == "113-6001239-5817844"
        assert api.calls[-1]["endpoint"] == "create_expense"  # lookup made no call

    def test_found_after_sync(self, server, api):
        api.add_expense("Instacart", "30.00", "2026-01-05", "15.00", "15.00",
                        details="Order #112818652919159448436")
        call("splitwise_sync_cache", group_id=GROUP_ID)
        out = call("splitwise_find_by_order_id", order_id="112818652919159448436")
        assert out["found"] is True and out["expense"]["cost"] == 30.0

    def test_not_found(self, server):
        assert call("splitwise_find_by_order_id", order_id="nope") == {"found": False, "expense": None}

    def test_missing_argument(self, server):
        out = call("splitwise_find_by_order_id")
        assert out == {"error": "Missing required argument: 'order_id'", "status": "error"}


# --------------------------------------------------------------------------
# Over the MCP protocol
# --------------------------------------------------------------------------

class TestOverMcpProtocol:
    """List and call tools through a real MCP client session (in memory)."""

    def test_list_and_call(self, server, api):
        memory = pytest.importorskip("mcp.shared.memory")

        async def scenario():
            async with memory.create_connected_server_and_client_session(srv.server) as session:
                listed = await session.list_tools()
                reserved = await session.call_tool("splitwise_reserve_expense", {
                    "description": "Protocol test", "amount": 12.5, "date": "2026-05-05",
                    "group_id": GROUP_ID, "order_id": "P-1"})
                created = await session.call_tool("splitwise_create_expense", {
                    "reservation_id": json.loads(reserved.content[0].text)["reservation_id"],
                    "description": "Protocol test", "amount": 12.5, "date": "2026-05-05",
                    "group_id": GROUP_ID, "payer_id": PAYER_ID, "partner_id": PARTNER_ID,
                    "order_id": "P-1"})
                return listed, created

        listed, created = asyncio.run(scenario())
        assert {t.name for t in listed.tools} == ALL_TOOLS
        body = json.loads(created.content[0].text)
        assert body["status"] == "created"
        assert (body["payer_owes"], body["partner_owes"]) == (6.25, 6.25)
        assert len(api.live()) == 1


def test_network_errors_are_requests_exceptions():
    # Guards the assumption the timeout handling relies on
    assert issubclass(requests.Timeout, requests.RequestException)
    assert issubclass(requests.ConnectionError, requests.RequestException)
