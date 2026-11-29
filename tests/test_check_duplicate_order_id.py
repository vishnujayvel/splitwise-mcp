"""
Tests for the order_id tie-break in check_duplicate / reserve_expense.

Bug scenario (2026-04-30):
Two distinct weekly-lesson sessions of $185 a few days apart with similar
descriptions ("Weekly lesson with Tutor — 2026-03-31" vs "...— 2026-04-01")
were getting flagged as fuzzy duplicates of each other, blocking the second
reservation. The fix: when both candidate and existing entry carry distinct
order_ids, the user has declared them distinct, so the dup flag is skipped.

These tests exercise the tie-break via reserve_expense → check_duplicate
against pending reservations (the code path that actually carries order_id
through). Cached-expense path is also tested for the no-order-id fallback.
"""

import os
import sys
import tempfile

import pytest

# Add parent directory to path for imports (mirrors test_soft_delete.py)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from splitwise_mcp.cache import CacheManager


GROUP_ID = "group-1"


class TestCheckDuplicateOrderIdTieBreak:
    """Order_id tie-break: distinct order_ids skip the fuzzy dup flag."""

    @pytest.fixture
    def temp_db(self):
        """Create a temporary database for testing."""
        fd, path = tempfile.mkstemp(suffix='.db')
        os.close(fd)
        yield path
        os.unlink(path)

    @pytest.fixture
    def cache(self, temp_db):
        """Fresh CacheManager backed by a temp DB."""
        c = CacheManager(temp_db)
        yield c
        c.close()

    # 1. Positive (no order_id): fuzzy still fires -----------------------
    def test_fuzzy_still_fires_when_neither_has_order_id(self, cache):
        """Two similar lesson expenses, no order_ids → second is duplicate."""
        # Reserve the first one (no order_id)
        first = cache.reserve_expense(
            description="Weekly lesson with Tutor — 2026-03-31",
            amount=185.00,
            date="2026-03-31",
            group_id=GROUP_ID,
        )
        assert first['is_duplicate'] is False
        assert first['reservation_id'] is not None

        # Second similar expense, 1 day later, no order_id → SHOULD flag dup
        result = cache.check_duplicate(
            description="Weekly lesson with Tutor — 2026-04-01",
            amount=185.00,
            date="2026-04-01",
        )
        assert result['is_duplicate'] is True, (
            "Without order_ids, fuzzy match must still flag the second as duplicate"
        )
        assert result['confidence'] > 0.7

    # 2. Negative (distinct order_ids): tie-break fires ------------------
    def test_distinct_order_ids_skip_fuzzy_dup(self, cache):
        """Two lesson expenses with DIFFERENT order_ids → not duplicate."""
        first = cache.reserve_expense(
            description="Weekly lesson with Tutor — 2026-03-31",
            amount=185.00,
            date="2026-03-31",
            group_id=GROUP_ID,
            order_id="lesson-2026-03-31",
        )
        assert first['is_duplicate'] is False
        assert first['reservation_id'] is not None

        # Second lesson session, distinct order_id → tie-break must skip dup
        result = cache.check_duplicate(
            description="Weekly lesson with Tutor — 2026-04-01",
            amount=185.00,
            date="2026-04-01",
            order_id="lesson-2026-04-01",
        )
        assert result['is_duplicate'] is False, (
            "Distinct order_ids must skip the fuzzy dup flag — user has "
            "declared them distinct via order_id"
        )

        # And reserve_expense should also let it through end-to-end
        second = cache.reserve_expense(
            description="Weekly lesson with Tutor — 2026-04-01",
            amount=185.00,
            date="2026-04-01",
            group_id=GROUP_ID,
            order_id="lesson-2026-04-01",
        )
        assert second['is_duplicate'] is False
        assert second['reservation_id'] is not None

    # 3. Edge case (same order_id): still flag duplicate ----------------
    def test_same_order_id_still_flags_duplicate(self, cache):
        """Matching order_ids → tie-break does NOT fire, fuzzy match flags dup."""
        cache.reserve_expense(
            description="Weekly lesson with Tutor — 2026-03-31",
            amount=185.00,
            date="2026-03-31",
            group_id=GROUP_ID,
            order_id="lesson-2026-03-31",
        )

        # Same order_id → tie-break only fires when order_ids DIFFER, so the
        # fuzzy step should still flag this as a duplicate.
        result = cache.check_duplicate(
            description="Weekly lesson with Tutor — 2026-03-31",
            amount=185.00,
            date="2026-04-01",
            order_id="lesson-2026-03-31",
        )
        assert result['is_duplicate'] is True, (
            "Matching order_ids must NOT trigger the tie-break — fuzzy step "
            "should still flag duplicate"
        )

    # 4. Edge case (one side has order_id, other doesn't) ---------------
    def test_one_sided_order_id_does_not_skip_dup(self, cache):
        """
        Only the candidate (or only the existing) carries an order_id →
        tie-break must NOT fire. We can't safely declare distinctness when
        only one side is tagged.
        """
        # Existing reservation has NO order_id
        cache.reserve_expense(
            description="Weekly lesson with Tutor — 2026-03-31",
            amount=185.00,
            date="2026-03-31",
            group_id=GROUP_ID,
        )

        # Candidate carries an order_id, but existing doesn't → still dup
        result = cache.check_duplicate(
            description="Weekly lesson with Tutor — 2026-04-01",
            amount=185.00,
            date="2026-04-01",
            order_id="lesson-2026-04-01",
        )
        assert result['is_duplicate'] is True, (
            "Candidate has order_id but existing doesn't — tie-break must NOT "
            "fire; fuzzy match still flags duplicate"
        )

    def test_existing_has_order_id_candidate_does_not(self, cache):
        """Symmetric one-sided case: existing tagged, candidate not."""
        cache.reserve_expense(
            description="Weekly lesson with Tutor — 2026-03-31",
            amount=185.00,
            date="2026-03-31",
            group_id=GROUP_ID,
            order_id="lesson-2026-03-31",
        )

        # Candidate has NO order_id → tie-break must not fire
        result = cache.check_duplicate(
            description="Weekly lesson with Tutor — 2026-04-01",
            amount=185.00,
            date="2026-04-01",
        )
        assert result['is_duplicate'] is True, (
            "Existing has order_id but candidate doesn't — tie-break must NOT "
            "fire; fuzzy match still flags duplicate"
        )

    def test_confirmed_expense_keeps_order_id_for_tie_break(self, cache):
        """A confirmed reservation preserves order_id in the expense cache."""
        first = cache.reserve_expense(
            description="Weekly lesson with Tutor — 2026-03-31",
            amount=185.00,
            date="2026-03-31",
            group_id=GROUP_ID,
            order_id="lesson-2026-03-31",
        )
        cache.confirm_reservation(first['reservation_id'], "expense-1")

        expenses = cache.get_expenses_for_timeframe("2026-03-01", "2026-04-30")
        assert expenses[0].order_id == "lesson-2026-03-31"

        result = cache.check_duplicate(
            description="Weekly lesson with Tutor — 2026-04-01",
            amount=185.00,
            date="2026-04-01",
            order_id="lesson-2026-04-01",
        )
        assert result['is_duplicate'] is False


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
