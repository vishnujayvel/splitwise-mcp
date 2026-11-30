"""
Tests for exact-dollar split_ratio support ("payer:X,partner:Y").

These tests verify that:
1. Legacy percentage splits ("X/Y") behave exactly as before, including error text
2. The exact-dollar form parses, validates, and rounds correctly
3. create_expense posts the exact shares for both payers
4. handle_create_expense validates the split BEFORE any live API call

All network access is mocked. No live Splitwise expense is ever created.
"""

import asyncio
import os
import sys
from unittest.mock import Mock, patch

import pytest

# Add parent directory to path for imports
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from splitwise_mcp.client import SplitwiseClient
from splitwise_mcp.tools import handle_create_expense


LEGACY_ERROR_SUFFIX = "Use format 'X/Y' where X+Y=100"

CONFIG = {
    "api_key": "test_key",
    "group_id": "123",
    "payer_id": "1",
    "partner_id": "2",
}


@pytest.fixture
def client():
    return SplitwiseClient(CONFIG)


def _mock_post_response(expense_id=999):
    response = Mock()
    response.status_code = 200
    response.json.return_value = {"expenses": [{"id": expense_id, "cost": "100.00"}]}
    return response


class TestLegacyPercentageSplitUnchanged:
    """The 'X/Y' path must be byte-for-byte unchanged."""

    @pytest.mark.parametrize(
        "ratio,amount,expected",
        [
            ("50/50", 100.00, (50.00, 50.00)),
            ("50/50", 7.72, (3.86, 3.86)),
            ("50/50", 0.03, (0.01, 0.02)),  # round(0.015, 2) == 0.01; Partner gets the remainder
            ("75/25", 100.00, (75.00, 25.00)),
            ("100/0", 42.42, (42.42, 0.00)),
            ("0/100", 42.42, (0.00, 42.42)),
        ],
    )
    def test_legacy_happy_paths(self, client, ratio, amount, expected):
        assert client._calculate_split(amount, ratio) == expected

    @pytest.mark.parametrize("ratio", ["55.8711/44.1289", "60/50", "abc", "50", "50/25/25"])
    def test_legacy_invalid_still_raises_same_message(self, client, ratio):
        with pytest.raises(ValueError) as exc_info:
            client._calculate_split(100.00, ratio)
        assert str(exc_info.value) == f"Invalid split ratio: {ratio}. {LEGACY_ERROR_SUFFIX}"

    def test_public_wrapper_delegates(self, client):
        assert client.calculate_split(100.00, "75/25") == (75.00, 25.00)


class TestExactDollarSplitHappyPaths:
    """Parsing and validation of the 'payer:X,partner:Y' form."""

    def test_basic(self, client):
        assert client._calculate_split(100.00, "payer:55.87,partner:44.13") == (55.87, 44.13)

    def test_reversed_key_order(self, client):
        assert client._calculate_split(100.00, "partner:44.13,payer:55.87") == (55.87, 44.13)

    def test_whitespace_tolerated(self, client):
        assert client._calculate_split(100.00, "  payer : 55.87 ,  partner : 44.13  ") == (55.87, 44.13)

    def test_dollar_prefix_accepted(self, client):
        assert client._calculate_split(100.00, "payer:$55.87,partner:$44.13") == (55.87, 44.13)

    def test_mixed_case_keys(self, client):
        assert client._calculate_split(100.00, "Payer:55.87,PARTNER:44.13") == (55.87, 44.13)

    def test_one_cent_rounding_gap_goes_to_partner(self, client):
        # 33.33 + 33.33 = 66.66, amount 66.67 -> Partner absorbs the extra cent
        assert client._calculate_split(66.67, "payer:33.33,partner:33.33") == (33.33, 33.34)

    def test_one_cent_over_is_trimmed_from_partner(self, client):
        # 33.34 + 33.34 = 66.68, amount 66.67 -> Partner gives up the cent
        assert client._calculate_split(66.67, "payer:33.34,partner:33.34") == (33.34, 33.33)

    def test_zero_share_for_partner(self, client):
        assert client._calculate_split(25.00, "payer:25.00,partner:0") == (25.00, 0.00)

    def test_zero_share_for_payer(self, client):
        assert client._calculate_split(25.00, "payer:0,partner:25") == (0.00, 25.00)

    def test_returns_floats_that_sum_to_amount(self, client):
        payer, partner = client._calculate_split(19.99, "payer:7.33,partner:12.66")
        assert isinstance(payer, float) and isinstance(partner, float)
        assert round(payer + partner, 2) == 19.99

    def test_sub_cent_input_is_rounded_to_cents(self, client):
        assert client._calculate_split(100.00, "payer:55.871,partner:44.129") == (55.87, 44.13)

    def test_exact_form_via_public_wrapper(self, client):
        assert client.calculate_split(100.00, "payer:55.87,partner:44.13") == (55.87, 44.13)


class TestExactDollarSplitFailures:
    """Malformed or non-reconciling exact-dollar ratios must raise ValueError."""

    def test_sum_off_by_more_than_one_cent(self, client):
        with pytest.raises(ValueError) as exc_info:
            client._calculate_split(100.00, "payer:55.87,partner:44.15")
        msg = str(exc_info.value)
        # Message must include the shares, their sum, and the amount
        assert "55.87" in msg
        assert "44.15" in msg
        assert "100.02" in msg
        assert "100.00" in msg

    def test_sum_under_by_more_than_one_cent(self, client):
        with pytest.raises(ValueError):
            client._calculate_split(100.00, "payer:50.00,partner:49.98")

    def test_missing_partner_key(self, client):
        with pytest.raises(ValueError, match="Missing share for partner"):
            client._calculate_split(100.00, "payer:100.00")

    def test_missing_payer_key(self, client):
        with pytest.raises(ValueError, match="Missing share for payer"):
            client._calculate_split(100.00, "partner:100.00")

    def test_negative_share(self, client):
        with pytest.raises(ValueError, match="negative"):
            client._calculate_split(100.00, "payer:110.00,partner:-10.00")

    def test_garbage_after_colon(self, client):
        with pytest.raises(ValueError, match="not a number"):
            client._calculate_split(100.00, "payer:abc,partner:44.13")

    def test_unknown_person(self, client):
        with pytest.raises(ValueError, match="Unknown person"):
            client._calculate_split(100.00, "payer:50.00,bob:50.00")

    def test_duplicate_key(self, client):
        with pytest.raises(ValueError, match="Duplicate share"):
            client._calculate_split(100.00, "payer:50.00,payer:50.00")

    def test_segment_without_colon(self, client):
        with pytest.raises(ValueError):
            client._calculate_split(100.00, "payer:50.00,50.00")

    def test_payer_share_exceeding_amount_with_zero_partner(self, client):
        # Sum within tolerance but Partner would go negative after remainder assignment
        with pytest.raises(ValueError):
            client._calculate_split(100.00, "payer:100.01,partner:0")

    def test_infinite_share(self, client):
        with pytest.raises(ValueError):
            client._calculate_split(100.00, "payer:Infinity,partner:0")


class TestCreateExpenseExactForm:
    """create_expense must post the exact shares (network mocked)."""

    def test_rounding_gap_posts_shares_summing_to_cost(self, client):
        with patch("requests.post", return_value=_mock_post_response()) as mock_post:
            client.create_expense(
                description="Split three ways",
                amount=66.67,
                date="2026-09-11",
                split_ratio="payer:33.33,partner:33.33",
            )

        data = mock_post.call_args.kwargs["data"]
        assert data["cost"] == "66.67"
        assert data["users__0__owed_share"] == "33.33"
        assert data["users__1__owed_share"] == "33.34"

    def test_invalid_exact_form_never_posts(self, client):
        with patch("requests.post", return_value=_mock_post_response()) as mock_post:
            with pytest.raises(ValueError):
                client.create_expense(
                    description="Bad split",
                    amount=100.00,
                    date="2026-09-11",
                    split_ratio="payer:60.00,partner:50.00",
                )
        mock_post.assert_not_called()

    def test_legacy_form_still_posts_percentages(self, client):
        with patch("requests.post", return_value=_mock_post_response()) as mock_post:
            client.create_expense(
                description="Legacy",
                amount=7.72,
                date="2026-09-11",
                split_ratio="50/50",
            )
        data = mock_post.call_args.kwargs["data"]
        assert data["users__0__owed_share"] == "3.86"
        assert data["users__1__owed_share"] == "3.86"


class TestHandleCreateExpenseExactForm:
    """MCP handler behaviour with exact-dollar splits (network mocked)."""

    def _arguments(self, split_ratio):
        return {
            "reservation_id": "temp_abc123",
            "description": "Groceries",
            "amount": 100.00,
            "date": "2026-09-11",
            "group_id": "123",
            "payer_id": "1",
            "partner_id": "2",
            "order_id": "114-0000000-0000000",
            "split_ratio": split_ratio,
        }

    def test_exact_form_returns_created_with_exact_shares(self, client):
        cache_manager = Mock()

        with patch("requests.post", return_value=_mock_post_response(4201299216)) as mock_post:
            result = asyncio.run(
                handle_create_expense(cache_manager, client, self._arguments("payer:55.87,partner:44.13"))
            )

        assert result["status"] == "created"
        assert result["expense_id"] == "4201299216"
        assert result["payer_owes"] == 55.87
        assert result["partner_owes"] == 44.13
        assert result["total"] == 100.00
        assert result["url"].endswith("/4201299216")
        mock_post.assert_called_once()
        cache_manager.confirm_reservation.assert_called_once_with(
            "temp_abc123", "4201299216", expense={"id": 4201299216, "cost": "100.00"}
        )
        cache_manager.cancel_reservation.assert_not_called()

    def test_legacy_form_returns_percentage_shares(self, client):
        cache_manager = Mock()

        with patch("requests.post", return_value=_mock_post_response()):
            result = asyncio.run(
                handle_create_expense(cache_manager, client, self._arguments("75/25"))
            )

        assert result["status"] == "created"
        assert result["payer_owes"] == 75.00
        assert result["partner_owes"] == 25.00

    def test_invalid_exact_form_errors_before_api_call(self, client):
        cache_manager = Mock()

        with patch("requests.post", return_value=_mock_post_response()) as mock_post:
            result = asyncio.run(
                handle_create_expense(cache_manager, client, self._arguments("payer:60.00,partner:50.00"))
            )

        assert result["status"] == "error"
        assert "split_ratio" in result["error"]
        mock_post.assert_not_called()
        cache_manager.cancel_reservation.assert_called_once_with("temp_abc123")
        cache_manager.confirm_reservation.assert_not_called()

    def test_invalid_legacy_form_errors_before_api_call(self, client):
        cache_manager = Mock()

        with patch("requests.post", return_value=_mock_post_response()) as mock_post:
            result = asyncio.run(
                handle_create_expense(cache_manager, client, self._arguments("60/50"))
            )

        assert result["status"] == "error"
        assert LEGACY_ERROR_SUFFIX in result["error"]
        mock_post.assert_not_called()
        cache_manager.cancel_reservation.assert_called_once_with("temp_abc123")

    def test_invalid_split_when_cancel_reservation_raises_still_errors(self, client):
        cache_manager = Mock()
        cache_manager.cancel_reservation.side_effect = ValueError("already expired")

        with patch("requests.post", return_value=_mock_post_response()) as mock_post:
            result = asyncio.run(
                handle_create_expense(cache_manager, client, self._arguments("payer:1,partner:1"))
            )

        assert result["status"] == "error"
        mock_post.assert_not_called()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
