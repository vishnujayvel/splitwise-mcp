"""
Regression tests for three review findings. All HTTP is mocked.

1. create_expense normalizes the amount to cents once, so cost, paid_share and
   the owed shares always agree (amount=1.005 used to send cost 1.00 with
   shares 0.50 + 0.51).
2. handle_get_expenses reports stored API shares, honoring remainder_to="payer".
3. get_partner_balance derives the pairwise payer/partner balance from debt
   records, not the partner's total group balance.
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
from splitwise_mcp.tools import handle_get_expenses

PAYER_KEY, PARTNER_KEY = "payer_id", "partner_id"
CONFIG = {"api_key": "k", "group_id": "7", PAYER_KEY: "1", PARTNER_KEY: "2"}


def ok_response(body):
    resp = Mock()
    resp.status_code = 200
    resp.json.return_value = body
    return resp


def post_create(client, amount, ratio="50/50"):
    """Run create_expense with a mocked POST; return the form data sent."""
    body = {"expenses": [{"id": 99}]}
    with patch("splitwise_mcp.client.requests.post", return_value=ok_response(body)) as post:
        client.create_expense("x", amount, "2026-01-05", split_ratio=ratio)
    return post.call_args.kwargs["data"]


class TestAmountNormalizedOnce:
    @pytest.mark.parametrize("amount", [1.005, 0.1 + 0.2, 5.49, 10.0, 2.675, 33.335])
    @pytest.mark.parametrize("remainder_to", ["partner", "payer"])
    def test_cost_paid_and_owed_agree(self, amount, remainder_to):
        client = SplitwiseClient(dict(CONFIG, remainder_to=remainder_to))
        data = post_create(client, amount)
        cost = Decimal(data["cost"])
        assert cost == Decimal(data["users__0__paid_share"])
        assert cost == Decimal(data["users__0__owed_share"]) + Decimal(data["users__1__owed_share"])
        assert cost == cost.quantize(Decimal("0.01"))

    def test_sub_cent_rounds_half_up(self):
        data = post_create(SplitwiseClient(CONFIG), 1.005)
        assert data["cost"] == "1.01"
        assert data["users__0__paid_share"] == "1.01"
        assert (data["users__0__owed_share"], data["users__1__owed_share"]) == ("0.50", "0.51")


def make_cache():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    return CacheManager(path), path


def create_and_read(remainder_to, amount=5.49):
    """Create a 50/50 expense through the cache path (mocked POST), read it back."""
    client = SplitwiseClient(dict(CONFIG, remainder_to=remainder_to))
    data = post_create(client, amount)
    api_expense = {
        "id": 99, "description": "x", "cost": data["cost"], "date": "2026-01-05",
        "created_at": "2026-01-05T10:00:00Z", "group_id": 7,
        "users": [
            {"user_id": 1, "paid_share": data["users__0__paid_share"],
             "owed_share": data["users__0__owed_share"]},
            {"user_id": 2, "paid_share": data["users__1__paid_share"],
             "owed_share": data["users__1__owed_share"]},
        ],
    }
    cache, path = make_cache()
    try:
        rid = cache.reserve_expense("x", amount, "2026-01-05", "7")["reservation_id"]
        cache.confirm_reservation(rid, "99", expense=api_expense)
        result = asyncio.run(handle_get_expenses(
            cache, {"group_id": "7", "start_date": "2026-01-01", "end_date": "2026-12-31"}, client))
    finally:
        cache.close()
        os.unlink(path)
    return data, result["expenses"][0]


class TestReadBackMatchesCreate:
    @pytest.mark.parametrize("remainder_to", ["partner", "payer"])
    def test_same_shares_created_and_read(self, remainder_to):
        data, exp = create_and_read(remainder_to)
        assert exp["payer_owes"] == float(data["users__0__owed_share"])
        assert exp["partner_owes"] == float(data["users__1__owed_share"])

    def test_payer_remainder_cent_is_preserved(self):
        _, exp = create_and_read("payer")
        assert (exp["payer_owes"], exp["partner_owes"]) == (2.75, 2.74)

    def test_fallback_recompute_uses_configured_remainder(self):
        client = SplitwiseClient(dict(CONFIG, remainder_to="payer"))
        cache, path = make_cache()
        try:
            rid = cache.reserve_expense("x", 5.49, "2026-01-05", "7")["reservation_id"]
            cache.confirm_reservation(rid, "99")  # minimal raw_json, no users
            result = asyncio.run(handle_get_expenses(
                cache, {"group_id": "7", "start_date": "2026-01-01", "end_date": "2026-12-31"}, client))
        finally:
            cache.close()
            os.unlink(path)
        exp = result["expenses"][0]
        assert (exp["payer_owes"], exp["partner_owes"]) == (2.75, 2.74)


def group(members, **debts):
    resp = ok_response({"group": dict(members=[{"id": m, "balance": b} for m, b in members], **debts)})
    return patch("splitwise_mcp.client.requests.get", return_value=resp)


def debt(frm, to, amount, cur="USD"):
    return {"from": frm, "to": to, "amount": amount, "currency_code": cur}


class TestPairwisePartnerBalance:
    def test_two_member_group_with_debts(self):
        with group([(1, []), (2, [])], original_debts=[debt(2, 1, "12.50")]):
            assert SplitwiseClient(CONFIG).get_partner_balance() == Decimal("12.50")

    def test_two_member_group_without_debts_uses_member_balance(self):
        with group([(1, []), (2, [{"currency_code": "USD", "amount": "-7.25"}])]):
            assert SplitwiseClient(CONFIG).get_partner_balance() == Decimal("7.25")
        with group([(1, []), (2, [])]):
            assert SplitwiseClient(CONFIG).get_partner_balance() == Decimal("0.00")

    def test_three_member_partner_owes_third_only_is_zero(self):
        # Partner's total balance is -10, but none of it is owed to the payer.
        members = [(1, []), (2, [{"currency_code": "USD", "amount": "-10.00"}]), (3, [])]
        with group(members, original_debts=[debt(2, 3, "10.00")]):
            assert SplitwiseClient(CONFIG).get_partner_balance() == Decimal("0.00")

    def test_payer_owes_partner_is_negative(self):
        with group([(1, []), (2, []), (3, [])], original_debts=[debt(1, 2, "4.00")]):
            assert SplitwiseClient(CONFIG).get_partner_balance() == Decimal("-4.00")

    def test_nets_both_directions_and_ignores_other_currency(self):
        debts = [debt(2, 1, "10.00"), debt(1, 2, "3.50"), debt(2, 1, "99.00", "EUR")]
        with group([(1, []), (2, []), (3, [])], original_debts=debts):
            assert SplitwiseClient(CONFIG).get_partner_balance() == Decimal("6.50")

    def test_falls_back_to_simplified_debts(self):
        with group([(1, []), (2, []), (3, [])], original_debts=[],
                   simplified_debts=[debt(2, 1, "8.00")]):
            assert SplitwiseClient(CONFIG).get_partner_balance() == Decimal("8.00")

    def test_three_members_without_debt_records_raises(self):
        members = [(1, []), (2, [{"currency_code": "USD", "amount": "-10.00"}]), (3, [])]
        with group(members), pytest.raises(SplitwiseError, match="cannot derive"):
            SplitwiseClient(CONFIG).get_partner_balance()

    def test_partner_not_in_group_raises(self):
        with group([(1, []), (3, [])], original_debts=[]), pytest.raises(SplitwiseError):
            SplitwiseClient(CONFIG).get_partner_balance()


def test_push_batch_schema_accepts_numeric_category_ids():
    import asyncio
    from splitwise_mcp.server import list_tools
    tools = {t.name: t for t in asyncio.run(list_tools())}
    item = tools["splitwise_push_batch"].inputSchema["properties"]["expenses"]["items"]
    assert "integer" in item["properties"]["category"]["type"]
