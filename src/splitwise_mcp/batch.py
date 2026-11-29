"""
Batch push: create many expenses in one tool call.

Each row goes through the same code paths as the single-expense tools:
duplicate-safe reserve (handle_reserve_expense) -> create (handle_create_expense,
with the shared split rounding) -> optional comment (handle_create_comment).
A failing row never stops the batch.
"""

from datetime import datetime
from typing import Any, Dict, List, Optional

from .cache import CacheManager
from .client import SplitwiseClient
from .tools import (
    handle_create_comment,
    handle_create_expense,
    handle_reserve_expense,
)

MAX_BATCH_SIZE = 100
DEFAULT_SPLIT_RATIO = "50/50"


def _to_int(value: Any) -> Optional[int]:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def _category_id(category: Any) -> Optional[int]:
    """Splitwise categorizes by numeric id; names cannot be resolved here."""
    if isinstance(category, bool):
        return None
    return _to_int(category)


def _result(row: Dict[str, Any], status: str, expense_id=None, owed=None, error=None) -> Dict[str, Any]:
    return {
        "order_id": row.get("order_id"),
        "source": row.get("source"),
        "status": status,
        "expense_id": expense_id,
        "owed": owed if owed is not None else {"payer": None, "partner": None},
        "error": error,
    }


def _validate_row(row: Any) -> Optional[str]:
    """Return an error message if the row is malformed, else None."""
    if not isinstance(row, dict):
        return "Row must be an object"
    order_id = row.get("order_id")
    if not isinstance(order_id, str) or not order_id.strip():
        return "Missing required field: order_id"
    title = row.get("title")
    if not isinstance(title, str) or not title.strip():
        return "Missing required field: title"
    cost = row.get("cost")
    if isinstance(cost, bool) or not isinstance(cost, (int, float)):
        return "Field cost must be a number"
    if cost <= 0:
        return "Field cost must be greater than zero"
    date = row.get("date")
    try:
        datetime.strptime(str(date), "%Y-%m-%d")
    except ValueError:
        return "Field date must be YYYY-MM-DD"
    if not isinstance(date, str):
        return "Field date must be YYYY-MM-DD"
    ratio = row.get("split_ratio")
    if ratio is not None and not isinstance(ratio, str):
        return "Field split_ratio must be a string"
    comment = row.get("comment")
    if comment is not None and not isinstance(comment, str):
        return "Field comment must be a string"
    return None


def _dry_run_row(
    cache_manager: CacheManager,
    row: Dict[str, Any],
    owed: Dict[str, float],
) -> Dict[str, Any]:
    """Read-only duplicate check: no reservation is made and nothing is sent."""
    existing = cache_manager.find_by_order_id(row["order_id"])
    if existing:
        return _result(
            row, "duplicate", _to_int(existing["expense_id"]), owed,
            f"Order ID {row['order_id']} already synced as expense {existing['expense_id']}",
        )
    check = cache_manager.check_duplicate(
        row["title"], float(row["cost"]), row["date"], order_id=row["order_id"]
    )
    if check["is_duplicate"]:
        return _result(
            row, "duplicate", _to_int(check.get("existing_expense_id")), owed, check["reason"]
        )
    return _result(row, "dry_run", None, owed, None)


async def _push_row(
    cache_manager: CacheManager,
    splitwise_client: SplitwiseClient,
    row: Dict[str, Any],
    owed: Dict[str, float],
) -> Dict[str, Any]:
    cost = float(row["cost"])
    split_ratio = row.get("split_ratio") or DEFAULT_SPLIT_RATIO

    # 1. Duplicate-safe reserve (same path as splitwise_reserve_expense)
    reserved = await handle_reserve_expense(cache_manager, {
        "description": row["title"],
        "amount": cost,
        "date": row["date"],
        "group_id": splitwise_client.group_id,
        "order_id": row["order_id"],
    })
    if reserved.get("status") == "error":
        return _result(row, "error", None, owed, reserved.get("error"))
    if reserved.get("is_duplicate"):
        return _result(
            row, "duplicate", _to_int(reserved.get("existing_expense_id")), owed,
            reserved.get("reason"),
        )

    # 2. Create (same path as splitwise_create_expense; rounding lives there)
    create_args: Dict[str, Any] = {
        "reservation_id": reserved["reservation_id"],
        "description": row["title"],
        "amount": cost,
        "date": row["date"],
        "group_id": splitwise_client.group_id,
        "order_id": row["order_id"],
        "split_ratio": split_ratio,
        **splitwise_client.identity_arguments(),
    }
    category_id = _category_id(row.get("category"))
    if category_id is not None:
        create_args["category_id"] = category_id

    created = await handle_create_expense(cache_manager, splitwise_client, create_args)
    if created.get("status") not in ("created", "created_but_not_cached"):
        return _result(row, "error", None, owed, created.get("error", "Create failed"))

    expense_id = _to_int(created["expense_id"])
    warning = created.get("warning")

    # 3. Optional comment; a comment failure never undoes the created expense
    comment = row.get("comment")
    if comment:
        commented = await handle_create_comment(
            splitwise_client, {"expense_id": str(expense_id), "content": comment}
        )
        if commented.get("status") == "error":
            note = f"Expense created but comment failed: {commented.get('error')}"
            warning = f"{warning}; {note}" if warning else note

    return _result(row, "created", expense_id, owed, warning)


async def handle_push_batch(
    cache_manager: CacheManager,
    splitwise_client: SplitwiseClient,
    arguments: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Handle splitwise_push_batch tool.

    Args:
        cache_manager: Cache manager instance
        splitwise_client: Splitwise API client
        arguments: Tool arguments
            - expenses: list (max 100) of {order_id, source, title, cost, date,
              split_ratio, comment, category}
            - dry_run: bool (default false). Validates and checks duplicates
              against the cache only; makes no Splitwise API call and no
              reservation.

    Returns:
        {
            "results": [{"order_id", "source", "status", "expense_id",
                         "owed": {"payer", "partner"}, "error"}],
            "summary": {"created": n, "duplicate": n, "error": n}
        }
        status is "created", "duplicate", "error" or "dry_run". Whole-call
        problems (bad payload, more than 100 rows) return
        {"error": ..., "status": "error"}.
    """
    try:
        expenses = arguments["expenses"]
    except KeyError as e:
        return {"error": f"Missing required argument: {e}", "status": "error"}

    if not isinstance(expenses, list):
        return {"error": "expenses must be a list", "status": "error"}
    if len(expenses) > MAX_BATCH_SIZE:
        return {
            "error": f"Too many expenses: {len(expenses)} (maximum {MAX_BATCH_SIZE} per batch)",
            "status": "error",
        }

    dry_run = bool(arguments.get("dry_run", False))
    results: List[Dict[str, Any]] = []

    for row in expenses:
        try:
            problem = _validate_row(row)
            if problem:
                results.append(_result(row if isinstance(row, dict) else {}, "error", error=problem))
                continue

            ratio = row.get("split_ratio") or DEFAULT_SPLIT_RATIO
            try:
                payer_owed, partner_owed = splitwise_client.calculate_split(float(row["cost"]), ratio)
            except ValueError as e:
                results.append(_result(row, "error", error=f"Invalid split_ratio: {e}"))
                continue
            owed = {"payer": payer_owed, "partner": partner_owed}

            if dry_run:
                results.append(_dry_run_row(cache_manager, row, owed))
            else:
                results.append(await _push_row(cache_manager, splitwise_client, row, owed))
        except Exception as e:  # keep going: one bad row must not sink the batch
            results.append(_result(row if isinstance(row, dict) else {}, "error", error=f"Unexpected error: {e}"))

    summary = {
        "created": sum(1 for r in results if r["status"] == "created"),
        "duplicate": sum(1 for r in results if r["status"] == "duplicate"),
        "error": sum(1 for r in results if r["status"] == "error"),
    }
    if dry_run:
        summary["dry_run"] = sum(1 for r in results if r["status"] == "dry_run")

    return {"results": results, "summary": summary}
