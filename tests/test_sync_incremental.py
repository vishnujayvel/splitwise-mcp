"""
Tests for cache sync by updated_after (not expense date).

Regression: sync_cache(since_date) filtered by the expense *date*, so an
expense created today with an older date was never synced. Sync now uses
Splitwise's updated_after, keeps a last_sync watermark in the cache, and
records raw_json for every cached expense.
"""

import asyncio
import json
import os
import sys
import tempfile
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from splitwise_mcp.cache import CacheManager
from splitwise_mcp.client import SplitwiseClient, SplitwiseError
from splitwise_mcp.tools import handle_sync_cache

CONFIG = {"api_key": "k", "group_id": "7", "payer_id": "1", "partner_id": "2"}


def expense(eid, date="2026-01-05", description="Item", deleted=False, details=None):
    return {
        "id": eid,
        "description": description,
        "cost": "10.00",
        "date": date,
        "created_at": "2026-01-31T10:00:00Z",
        "group_id": 7,
        "details": details,
        "deleted_at": "2026-01-31T11:00:00Z" if deleted else None,
    }


@pytest.fixture
def cache():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    c = CacheManager(path)
    yield c
    c.close()
    os.unlink(path)


def fake_client(*batches):
    """Mock client returning one batch of expenses per get_expenses_for_sync call."""
    client = Mock()
    client.get_expenses_for_sync.side_effect = list(batches)
    return client


def run(cache, client, **args):
    return asyncio.run(handle_sync_cache(cache, client, {"group_id": "7", **args}))


class TestIncrementalSync:
    def test_first_sync_is_full_and_sets_last_sync(self, cache):
        client = fake_client([expense(1)])
        result = run(cache, client)

        kwargs = client.get_expenses_for_sync.call_args.kwargs
        assert kwargs["updated_after"] is None  # no filter on first sync
        assert "dated_after" not in kwargs
        assert result["mode"] == "full"
        assert result["synced_count"] == 1
        assert result["previous_last_sync"] is None
        assert result["last_sync"] == cache.get_last_sync()
        assert result["last_sync"].endswith("Z")
        assert result["last_sync_at"] == result["last_sync"]

    def test_second_sync_uses_stored_last_sync(self, cache):
        client = fake_client([expense(1)], [expense(2)])
        first = run(cache, client)
        second = run(cache, client)

        kwargs = client.get_expenses_for_sync.call_args.kwargs
        assert kwargs["updated_after"] == first["last_sync"]
        assert second["mode"] == "incremental"
        assert second["previous_last_sync"] == first["last_sync"]
        assert second["cache_size"] == 2

    def test_old_dated_new_expense_is_synced(self, cache):
        """The live bug: created now, dated long ago, must still arrive."""
        client = fake_client([expense(1, date="2026-01-30")], [expense(2, date="2024-03-01")])
        run(cache, client)
        result = run(cache, client)

        assert result["synced_count"] == 1
        dates = {e.expense_id: e.date for e in cache.get_expenses_for_timeframe("2020-01-01")}
        assert dates["2"] == "2024-03-01"

    def test_full_flag_ignores_watermark_but_refreshes_it(self, cache):
        client = fake_client([expense(1)], [expense(1)])
        run(cache, client)
        result = run(cache, client, full=True)

        assert client.get_expenses_for_sync.call_args.kwargs["updated_after"] is None
        assert result["mode"] == "full"

    def test_explicit_window_does_not_move_watermark(self, cache):
        client = fake_client([expense(1)], [expense(2)])
        first = run(cache, client)
        result = run(cache, client, since_date="2026-01-01")

        assert client.get_expenses_for_sync.call_args.kwargs["updated_after"] == "2026-01-01T00:00:00Z"
        assert result["mode"] == "window"
        assert cache.get_last_sync() == first["last_sync"]

    def test_last_successful_sync_is_not_backdated(self, cache):
        client = fake_client([expense(1)], [expense(2)])
        first = run(cache, client)
        lss = first["last_successful_sync"]
        assert lss == cache.get_last_successful_sync()
        assert lss > first["last_sync"]  # watermark is backdated, this is not
        run(cache, client, since_date="2026-01-01")
        assert cache.get_last_successful_sync() == lss

    def test_limited_sync_leaves_last_successful_sync_unset(self, cache):
        client = fake_client([expense(1)])
        result = run(cache, client, limit=5)
        assert result["last_successful_sync"] is None

    def test_explicit_updated_after_wins_over_since_date(self, cache):
        client = fake_client([])
        run(cache, client, updated_after="2026-02-02T03:04:05Z", since_date="2026-01-01")
        assert client.get_expenses_for_sync.call_args.kwargs["updated_after"] == "2026-02-02T03:04:05Z"

    def test_limited_sync_does_not_move_watermark(self, cache):
        client = fake_client([expense(1)])
        run(cache, client, limit=5)
        assert cache.get_last_sync() is None

    def test_api_error_leaves_watermark_untouched(self, cache):
        client = fake_client([expense(1)], SplitwiseError("boom"))
        first = run(cache, client)
        result = run(cache, client)

        assert result["status"] == "error"
        assert cache.get_last_sync() == first["last_sync"]

    def test_deleted_expenses_are_removed(self, cache):
        client = fake_client([expense(1)], [expense(1, deleted=True)])
        run(cache, client)
        result = run(cache, client)

        assert result["cache_size"] == 0

    def test_watermark_persists_across_reopen(self, cache):
        client = fake_client([expense(1)])
        first = run(cache, client)
        reopened = CacheManager(cache.db_path)
        try:
            assert reopened.get_last_sync() == first["last_sync"]
        finally:
            reopened.close()


class TestRawJson:
    def test_synced_expense_has_raw_json(self, cache):
        cache.sync_expenses([expense(1, details="Order #A-1")])
        row = cache.conn.execute("SELECT raw_json, order_id FROM splitwise_cache").fetchone()
        assert json.loads(row["raw_json"])["id"] == 1
        assert row["order_id"] == "A-1"

    def test_confirmed_reservation_stores_api_response(self, cache):
        res = cache.reserve_expense("Honey", 5.49, "2026-01-02", "7", order_id="O-1")
        api_expense = {"id": 99, "description": "Honey", "cost": "5.49", "details": "Order #O-1"}
        cache.confirm_reservation(res["reservation_id"], "99", expense=api_expense)

        row = cache.conn.execute("SELECT raw_json FROM splitwise_cache WHERE expense_id='99'").fetchone()
        assert json.loads(row["raw_json"]) == api_expense

    def test_confirmed_reservation_without_response_still_has_raw_json(self, cache):
        res = cache.reserve_expense("Honey", 5.49, "2026-01-02", "7", order_id="O-1")
        cache.confirm_reservation(res["reservation_id"], "99")

        row = cache.conn.execute("SELECT raw_json FROM splitwise_cache WHERE expense_id='99'").fetchone()
        raw = json.loads(row["raw_json"])
        assert raw["id"] == "99" and raw["details"] == "Order #O-1"

    def test_sync_backfills_null_raw_json(self, cache):
        cache.conn.execute(
            "INSERT INTO splitwise_cache (expense_id, description, cost, date, created_at, group_id)"
            " VALUES ('5', 'x', 1, '2026-01-01', 'now', '7')"
        )
        cache.conn.commit()
        cache.sync_expenses([expense(5)])
        row = cache.conn.execute("SELECT raw_json FROM splitwise_cache WHERE expense_id='5'").fetchone()
        assert row["raw_json"] is not None


class TestClientUpdatedAfter:
    def _resp(self, expenses):
        r = Mock()
        r.status_code = 200
        r.json.return_value = {"expenses": expenses}
        return r

    def test_sends_updated_after_not_dated_after(self):
        client = SplitwiseClient(CONFIG)
        with patch("requests.get", return_value=self._resp([expense(1)])) as get:
            client.get_expenses_for_sync(updated_after="2026-01-31T00:00:00Z")
        params = get.call_args.kwargs["params"]
        assert params["updated_after"] == "2026-01-31T00:00:00Z"
        assert "dated_after" not in params
        assert params["group_id"] == "7"

    def test_no_filter_when_days_none(self):
        client = SplitwiseClient(CONFIG)
        with patch("requests.get", return_value=self._resp([])) as get:
            client.get_expenses_for_sync(days=None)
        params = get.call_args.kwargs["params"]
        assert "updated_after" not in params and "dated_after" not in params

    def test_legacy_default_still_dated_after(self):
        client = SplitwiseClient(CONFIG)
        with patch("requests.get", return_value=self._resp([])) as get:
            client.get_expenses_for_sync()
        assert "dated_after" in get.call_args.kwargs["params"]

    def test_pages_through_results_and_includes_deleted(self):
        client = SplitwiseClient(CONFIG)
        page1 = [expense(i) for i in range(100)]
        page2 = [expense(200, deleted=True)]
        with patch("requests.get", side_effect=[self._resp(page1), self._resp(page2)]) as get:
            result = client.get_expenses_for_sync(days=None)
        assert len(result) == 101
        assert [c.kwargs["params"]["offset"] for c in get.call_args_list] == [0, 100]

    def test_limit_truncates(self):
        client = SplitwiseClient(CONFIG)
        with patch("requests.get", return_value=self._resp([expense(i) for i in range(10)])):
            assert len(client.get_expenses_for_sync(days=None, limit=3)) == 3

    def test_http_error_raises(self):
        client = SplitwiseClient(CONFIG)
        bad = Mock(status_code=500, text="nope")
        with patch("requests.get", return_value=bad):
            with pytest.raises(SplitwiseError):
                client.get_expenses_for_sync(days=None)
