"""
Tests for split rounding: leftover cents go to the partner by default.

Regression: a 50/50 split of an odd-cent total used to hand the extra cent to
the payer. Shares must be whole cents that always sum to the total, with the
remainder owed by the configured person (`remainder_to`, default "partner").
"""

import os
import sys
from decimal import Decimal
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from splitwise_mcp.client import SplitwiseClient
from splitwise_mcp.config import ConfigurationError, load_config
from splitwise_mcp.splitting import calculate_split

CONFIG = {"api_key": "k", "group_id": "1", "payer_id": "10", "partner_id": "20"}


class TestPartnerGetsRemainder:
    @pytest.mark.parametrize(
        "amount,ratio,expected",
        [
            (5.49, "50/50", (2.74, 2.75)),   # the live bug: payer must NOT get the odd cent
            (10.00, "60/40", (6.00, 4.00)),
            (0.01, "50/50", (0.00, 0.01)),
            (0.03, "50/50", (0.01, 0.02)),
            (100.00, "50/50", (50.00, 50.00)),
            (7.72, "50/50", (3.86, 3.86)),
            (10.00, "33/67", (3.30, 6.70)),
            (10.01, "33/67", (3.30, 6.71)),
            (0.01, "75/25", (0.00, 0.01)),
            (99.99, "1/99", (0.99, 99.00)),  # payer 0.9999 rounds down; partner absorbs
            (42.42, "100/0", (42.42, 0.00)),
            (42.42, "0/100", (0.00, 42.42)),
        ],
    )
    def test_percent_forms(self, amount, ratio, expected):
        # (99.99, "1/99"): payer floor(0.9999)=0.99 -> partner 99.00
        assert calculate_split(amount, ratio) == expected

    @pytest.mark.parametrize("amount", [0.01, 0.02, 0.99, 5.49, 10.00, 33.33, 123.45, 999.99])
    @pytest.mark.parametrize("ratio", ["50/50", "60/40", "33/67", "1/99", "100/0", "0/100", "70/30"])
    @pytest.mark.parametrize("remainder_to", ["partner", "payer"])
    def test_shares_always_sum_to_total(self, amount, ratio, remainder_to):
        payer, partner = calculate_split(amount, ratio, remainder_to=remainder_to)
        assert Decimal(str(payer)) + Decimal(str(partner)) == Decimal(str(amount))
        # whole cents only
        assert Decimal(str(payer)) == Decimal(str(payer)).quantize(Decimal("0.01"))
        assert Decimal(str(partner)) == Decimal(str(partner)).quantize(Decimal("0.01"))
        assert payer >= 0 and partner >= 0

    def test_float_representation_does_not_skew_rounding(self):
        # 1.005 style floats must not flip a cent
        assert calculate_split(0.07, "50/50") == (0.03, 0.04)
        assert calculate_split(1.15, "50/50") == (0.57, 0.58)


class TestRemainderToPayer:
    def test_odd_cent_goes_to_payer(self):
        assert calculate_split(5.49, "50/50", remainder_to="payer") == (2.75, 2.74)

    def test_even_split_unchanged(self):
        assert calculate_split(10.00, "60/40", remainder_to="payer") == (6.00, 4.00)

    def test_uneven_ratio(self):
        # partner share = floor(10.01 * 0.67) = 6.70 -> payer owes 3.31
        assert calculate_split(10.01, "33/67", remainder_to="payer") == (3.31, 6.70)

    def test_invalid_value_rejected(self):
        with pytest.raises(ValueError):
            calculate_split(1.00, "50/50", remainder_to="nobody")


class TestExactDollarForm:
    def test_rounding_gap_goes_to_partner_by_default(self):
        # shares sum to 100.00 within a cent of 100.01 -> gap to partner
        assert calculate_split(100.01, "payer:55.87,partner:44.13") == (55.87, 44.14)

    def test_rounding_gap_goes_to_payer_when_configured(self):
        assert calculate_split(
            100.01, "payer:55.87,partner:44.13", remainder_to="payer"
        ) == (55.88, 44.13)

    def test_dollar_sign_whitespace_and_order(self):
        assert calculate_split(10.00, " partner: $4.00 , payer:$6.00 ") == (6.00, 4.00)

    def test_custom_names(self):
        assert calculate_split(
            10.00, "alex:6.00,sam:4.00", payer_name="alex", partner_name="sam"
        ) == (6.00, 4.00)

    def test_mismatch_rejected(self):
        with pytest.raises(ValueError):
            calculate_split(10.00, "payer:6.00,partner:3.00")


class TestClientRounding:
    def test_default_remainder_to_partner(self):
        client = SplitwiseClient(CONFIG)
        assert client.calculate_split(5.49, "50/50") == (2.74, 2.75)

    def test_configured_remainder_to_payer(self):
        client = SplitwiseClient({**CONFIG, "remainder_to": "payer"})
        assert client.calculate_split(5.49, "50/50") == (2.75, 2.74)

    def test_invalid_remainder_to_rejected(self):
        with pytest.raises(ValueError):
            SplitwiseClient({**CONFIG, "remainder_to": "both"})

    def test_create_expense_posts_partner_remainder(self):
        client = SplitwiseClient(CONFIG)
        response = Mock()
        response.status_code = 200
        response.json.return_value = {"expenses": [{"id": 1}]}
        with patch("requests.post", return_value=response) as mock_post:
            client.create_expense("Honey", 5.49, "2026-01-02", "50/50")
        data = mock_post.call_args.kwargs["data"]
        assert data["users__0__owed_share"] == "2.74"
        assert data["users__1__owed_share"] == "2.75"
        assert data["users__0__paid_share"] == "5.49"


class TestConfigRemainder:
    def test_default_and_override(self, monkeypatch, tmp_path):
        for k in ("SPLITWISE_CONFIG_PATH", "SPLITWISE_REMAINDER_TO"):
            monkeypatch.delenv(k, raising=False)
        monkeypatch.setenv("SPLITWISE_API_KEY", "k")
        monkeypatch.setenv("SPLITWISE_GROUP_ID", "1")
        monkeypatch.setenv("SPLITWISE_PAYER_ID", "2")
        monkeypatch.setenv("SPLITWISE_PARTNER_ID", "3")
        monkeypatch.chdir(tmp_path)
        assert load_config()["remainder_to"] == "partner"
        monkeypatch.setenv("SPLITWISE_REMAINDER_TO", "Payer")
        assert load_config()["remainder_to"] == "payer"
        monkeypatch.setenv("SPLITWISE_REMAINDER_TO", "bogus")
        with pytest.raises(ConfigurationError):
            load_config()
