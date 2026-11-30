"""
Tests for recording Splitwise's own group balance during sync_cache.

Sign convention: partner_balance is POSITIVE when the partner owes the payer.
Splitwise reports a member's balance as positive when that member is owed, so
the stored value is the partner's balance negated. All HTTP is mocked.
"""

import asyncio
import os
import sys
import tempfile
from decimal import Decimal
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from splitwise_mcp.cache import CacheManager
from splitwise_mcp.client import SplitwiseClient, SplitwiseError
from splitwise_mcp.tools import handle_sync_cache

CONFIG = {"api_key": "k", "group_id": "7", "payer_id": "1", "partner_id": "2"}


def group_response(partner_balance, status=200):
    resp = Mock()
    resp.status_code = status
    resp.text = "boom"
    resp.json.return_value = {"group": {"members": [
        {"id": 1, "balance": []},
        {"id": 2, "balance": partner_balance},
    ]}}
    return resp


def client_with_group(partner_balance, status=200):
    client = SplitwiseClient(CONFIG)
    client.get_expenses_for_sync = Mock(return_value=[])
    patcher = patch("splitwise_mcp.client.requests.get",
                    return_value=group_response(partner_balance, status))
    return client, patcher


@pytest.fixture
def cache():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    c = CacheManager(path)
    yield c
    c.close()
    os.unlink(path)


def run(cache, client, **args):
    return asyncio.run(handle_sync_cache(cache, client, {"group_id": "7", **args}))


class TestPartnerBalance:
    def test_partner_owes_payer_is_positive(self, cache):
        # Splitwise: partner's balance is negative when partner owes money
        client, p = client_with_group([{"currency_code": "USD", "amount": "-153.25"}])
        with p:
            result = run(cache, client)
        assert result["partner_balance"] == "153.25"
        assert result["balance_error"] is None
        assert result["partner_balance_at"].endswith("Z")
        assert cache.get_sync_state("partner_balance") == "153.25"
        assert cache.get_sync_state("partner_balance_at") == result["partner_balance_at"]

    def test_payer_owes_partner_is_negative(self, cache):
        client, p = client_with_group([{"currency_code": "USD", "amount": "42.10"}])
        with p:
            result = run(cache, client)
        assert result["partner_balance"] == "-42.10"
        assert cache.get_sync_state("partner_balance") == "-42.10"

    def test_zero_balance(self, cache):
        client, p = client_with_group([{"currency_code": "USD", "amount": "0.0"}])
        with p:
            result = run(cache, client)
        assert result["partner_balance"] == "0.00"

    def test_missing_currency_is_zero(self, cache):
        # Splitwise omits currencies a member is settled in; other currencies ignored
        client, p = client_with_group([{"currency_code": "EUR", "amount": "-9.00"}])
        with p:
            result = run(cache, client)
        assert result["partner_balance"] == "0.00"

        client, p = client_with_group([])
        with p:
            assert run(cache, client)["partner_balance"] == "0.00"

    def test_recorded_in_every_mode(self, cache):
        for kwargs in ({}, {"full": True}, {"since_date": "2026-01-01"}, {"limit": 5}):
            client, p = client_with_group([{"currency_code": "USD", "amount": "-1.50"}])
            with p:
                result = run(cache, client, **kwargs)
            assert result["partner_balance"] == "1.50", kwargs

    def test_group_fetch_failure_does_not_fail_sync(self, cache):
        client, p = client_with_group([], status=500)
        client.get_expenses_for_sync = Mock(return_value=[
            {"id": 1, "description": "x", "cost": "10.00", "date": "2026-01-05",
             "created_at": "2026-01-31T10:00:00Z", "group_id": 7, "deleted_at": None}
        ])
        with p:
            result = run(cache, client)
        assert "status" not in result
        assert result["synced_count"] == 1
        assert result["partner_balance"] is None
        assert "Get group error 500" in result["balance_error"]
        assert cache.get_sync_state("partner_balance") is None

    def test_failed_fetch_keeps_previous_stored_balance(self, cache):
        client, p = client_with_group([{"currency_code": "USD", "amount": "-5.00"}])
        with p:
            run(cache, client)
        client, p = client_with_group([], status=500)
        with p:
            run(cache, client)
        assert cache.get_sync_state("partner_balance") == "5.00"

    def test_partner_not_in_group_is_error(self):
        client = SplitwiseClient(CONFIG)
        resp = group_response([])
        resp.json.return_value = {"group": {"members": [{"id": 99, "balance": []}]}}
        with patch("splitwise_mcp.client.requests.get", return_value=resp), \
                pytest.raises(SplitwiseError):
            client.get_partner_balance()

    def test_client_returns_decimal(self):
        client, p = client_with_group([{"currency_code": "USD", "amount": "-0.01"}])
        with p:
            assert client.get_partner_balance() == Decimal("0.01")
