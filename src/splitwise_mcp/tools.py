"""
MCP tool handlers for Splitwise operations.

Each handler processes tool arguments and returns structured results.
"""

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, Optional

import requests

from .cache import CacheManager
from .client import SplitwiseClient, SplitwiseError
from .splitting import calculate_split, to_cents

# Subtracted from the sync watermark to absorb clock skew between hosts
SYNC_OVERLAP_SECONDS = 60


async def handle_check_duplicate(
    cache_manager: CacheManager,
    arguments: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Handle splitwise_check_duplicate tool.

    Args:
        cache_manager: Cache manager instance
        arguments: Tool arguments
            - description: str
            - amount: float
            - date: str (YYYY-MM-DD)
            - group_id: str
            - order_id: str (optional)

    Returns:
        {
            "is_duplicate": bool,
            "reason": str,
            "existing_expense_id": str or None,
            "similarity_score": float
        }
    """
    try:
        description = arguments["description"]
        amount = float(arguments["amount"])
        date = arguments["date"]
        order_id = arguments.get("order_id")
        # group_id = arguments["group_id"]  # Not used in check_duplicate currently

        result = cache_manager.check_duplicate(
            description,
            amount,
            date,
            order_id=order_id,
        )

        return {
            "is_duplicate": result["is_duplicate"],
            "reason": result["reason"],
            "existing_expense_id": result.get("existing_expense_id"),
            "similarity_score": result.get("confidence", 0.0)
        }

    except KeyError as e:
        return {
            "error": f"Missing required argument: {e}",
            "status": "error"
        }
    except Exception as e:
        return {
            "error": f"Failed to check duplicate: {e}",
            "status": "error"
        }


async def handle_reserve_expense(
    cache_manager: CacheManager,
    arguments: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Handle splitwise_reserve_expense tool.

    Args:
        cache_manager: Cache manager instance
        arguments: Tool arguments
            - description: str
            - amount: float
            - date: str (YYYY-MM-DD)
            - group_id: str
            - order_id: str (optional, for idempotent duplicate detection)

    Returns:
        {
            "reservation_id": str or None,
            "expires_at": str (ISO timestamp),
            "is_duplicate": bool,
            "reason": str,
            "existing_expense_id": str or None
        }
    """
    try:
        description = arguments["description"]
        amount = float(arguments["amount"])
        date = arguments["date"]
        group_id = arguments["group_id"]
        order_id = arguments["order_id"]  # Required for idempotent duplicate detection

        result = cache_manager.reserve_expense(
            description=description,
            amount=amount,
            date=date,
            group_id=group_id,
            ttl_minutes=5,
            order_id=order_id
        )

        # Calculate expiry time
        expires_at = None
        if result["reservation_id"]:
            expires_at = (datetime.now() + timedelta(minutes=5)).isoformat()

        return {
            "reservation_id": result["reservation_id"],
            "expires_at": expires_at,
            "is_duplicate": result["is_duplicate"],
            "reason": result["reason"],
            "existing_expense_id": result.get("existing_expense_id")
        }

    except KeyError as e:
        return {
            "error": f"Missing required argument: {e}",
            "status": "error"
        }
    except Exception as e:
        return {
            "error": f"Failed to reserve expense: {e}",
            "status": "error"
        }


async def handle_create_expense(
    cache_manager: CacheManager,
    splitwise_client: SplitwiseClient,
    arguments: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Handle splitwise_create_expense tool.

    Args:
        cache_manager: Cache manager instance
        splitwise_client: Splitwise API client
        arguments: Tool arguments
            - reservation_id: str
            - description: str
            - amount: float
            - date: str (YYYY-MM-DD)
            - group_id: str
            - payer_id: str
            - partner_id: str
            - order_id: str (optional)
            - split_ratio: str (optional, default "50/50") - 'X/Y' percentages
              or exact dollars 'payer:X,partner:Y'
            - category_id: int (optional) - numeric Splitwise category id

    Returns:
        {
            "status": "created",
            "expense_id": str,
            "payer_owes": float,
            "partner_owes": float,
            "total": float,
            "url": str
        }
    """
    try:
        reservation_id = arguments["reservation_id"]
        description = arguments["description"]
        amount = float(arguments["amount"])
        date = arguments["date"]
        # group_id = arguments["group_id"]  # Already in client config
        order_id = arguments.get("order_id")

        # Verify client user IDs match arguments (validation)
        payer_id = arguments["payer_id"]
        partner_id = arguments["partner_id"]

        # Compare as strings: config files may hold numeric IDs and MCP
        # clients may send numbers even though the schema says string.
        if str(splitwise_client.payer_id) != str(payer_id):
            raise ValueError(
                f"payer_id mismatch: config={splitwise_client.payer_id}, "
                f"argument={payer_id}"
            )
        if str(splitwise_client.partner_id) != str(partner_id):
            raise ValueError(
                f"partner_id mismatch: config={splitwise_client.partner_id}, "
                f"argument={partner_id}"
            )

        # Get split ratio (default 50/50)
        split_ratio = arguments.get("split_ratio", "50/50")

        # Validate split ratio and compute shares BEFORE any live API call.
        # Supports both 'X/Y' percentages and exact-dollar 'payer:X,partner:Y'.
        try:
            payer_owes, partner_owes = splitwise_client.calculate_split(amount, split_ratio)
        except ValueError as e:
            # Rollback reservation; no expense was created
            try:
                cache_manager.cancel_reservation(reservation_id)
            except Exception:
                pass  # Reservation already cancelled or expired
            return {
                "error": f"Invalid split_ratio: {e}",
                "status": "error"
            }

        # Create expense in Splitwise
        try:
            expense = splitwise_client.create_expense(
                description=description,
                amount=amount,
                date=date,
                split_ratio=split_ratio,
                order_id=order_id,
                category_id=arguments.get("category_id")
            )
        except SplitwiseError as e:
            # Rollback reservation on API error
            cache_manager.cancel_reservation(reservation_id)
            return {
                "error": f"Splitwise API error: {e}",
                "status": "error"
            }
        except requests.RequestException as e:
            # Timeout or dropped connection: Splitwise may have created the
            # expense anyway. Keep the reservation (it expires on its own) so
            # an immediate retry is flagged as a duplicate instead of creating
            # a second expense.
            return {
                "error": (
                    f"Network error talking to Splitwise ({e}). The expense may or may "
                    "not have been created. Run splitwise_sync_cache and check "
                    "splitwise_find_by_order_id before retrying; the reservation is "
                    "kept until it expires."
                ),
                "status": "error",
                "outcome": "unknown",
                "reservation_id": reservation_id,
            }

        expense_id = str(expense["id"])

        # Confirm reservation (converts to real expense in cache)
        try:
            cache_manager.confirm_reservation(reservation_id, expense_id, expense=expense)
        except ValueError as e:
            # Reservation expired or not found
            # Expense was created in Splitwise but not cached
            # This is OK - cache can be synced later
            # Log warning but return success
            return {
                "status": "created_but_not_cached",
                "expense_id": expense_id,
                "warning": f"Reservation error: {e}. Expense created but not cached. Run sync_cache to update.",
                "total": amount
            }

        # payer_owes / partner_owes were computed (and validated) above.
        return {
            "status": "created",
            "expense_id": expense_id,
            "payer_owes": payer_owes,
            "partner_owes": partner_owes,
            "total": amount,
            "url": f"https://secure.splitwise.com/#/expenses/{expense_id}"
        }

    except KeyError as e:
        return {
            "error": f"Missing required argument: {e}",
            "status": "error"
        }
    except Exception as e:
        # Cancel reservation on any error
        if "reservation_id" in arguments:
            try:
                cache_manager.cancel_reservation(arguments["reservation_id"])
            except Exception:
                pass  # Reservation already cancelled or expired

        return {
            "error": f"Failed to create expense: {e}",
            "status": "error"
        }


async def handle_sync_cache(
    cache_manager: CacheManager,
    splitwise_client: SplitwiseClient,
    arguments: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Handle splitwise_sync_cache tool.

    Syncs by Splitwise's updated_after timestamp (when an expense was created
    or changed), NOT by expense date, so a newly created expense with an older
    date is still picked up.

    Modes:
      - default: incremental, from the stored ``last_sync`` watermark (a full
        sync if there is none yet)
      - ``full: true``: no filter, refetch everything
      - ``updated_after`` / ``since_date``: explicit window. ``since_date`` is
        treated as ``updated_after`` at 00:00 UTC of that date. An explicit
        window or a ``limit`` never moves the stored watermark.

    Args:
        cache_manager: Cache manager instance
        splitwise_client: Splitwise API client
        arguments: Tool arguments
            - group_id: str
            - full: bool (optional)
            - updated_after: str (ISO-8601 timestamp, optional)
            - since_date: str (YYYY-MM-DD, optional)
            - limit: int (optional; default fetches everything)

    Returns:
        {
            "synced_count": int,
            "mode": "incremental" | "full" | "window",
            "updated_after": str or None (filter used for this sync),
            "last_sync": str (UTC watermark the next incremental sync will use),
            "previous_last_sync": str or None,
            "last_sync_at": str (same as last_sync),
            "last_successful_sync": str or None (actual, un-backdated start time
                of the last complete sync; use this for freshness checks),
            "cache_size": int,
            "partner_balance": str or None (USD, "12.34"; POSITIVE = partner owes
                payer, NEGATIVE = payer owes partner; Splitwise's own group
                balance, also stored in splitwise_sync_state),
            "partner_balance_at": str or None (UTC ISO-8601 of that fetch),
            "balance_error": str or None (set if the group fetch failed; the
                sync itself still succeeded)
        }
    """
    try:
        # group_id = arguments["group_id"]  # Already in client config
        since_date = arguments.get("since_date")
        explicit_updated_after = arguments.get("updated_after")
        full = bool(arguments.get("full", False))
        limit = arguments.get("limit") or 0

        previous_last_sync = cache_manager.get_last_sync()
        # Capture BEFORE the request so anything changed during the sync is
        # re-fetched next time; back off a minute to absorb clock skew.
        started_at = datetime.now(timezone.utc)
        watermark = (
            started_at - timedelta(seconds=SYNC_OVERLAP_SECONDS)
        ).strftime("%Y-%m-%dT%H:%M:%SZ")

        if explicit_updated_after:
            mode, updated_after = "window", explicit_updated_after
        elif since_date:
            mode, updated_after = "window", f"{since_date}T00:00:00Z"
        elif full:
            mode, updated_after = "full", None
        elif previous_last_sync:
            mode, updated_after = "incremental", previous_last_sync
        else:
            # Nothing synced yet: pull everything once
            mode, updated_after = "full", None

        # Fetch expenses from Splitwise API (including deleted for proper cache sync)
        try:
            expenses = splitwise_client.get_expenses_for_sync(
                days=None,
                updated_after=updated_after,
                limit=limit
            )
        except SplitwiseError as e:
            return {
                "error": f"Splitwise API error: {e}",
                "status": "error"
            }

        # Sync to cache
        cache_manager.sync_expenses(expenses)

        # Only a complete, non-explicit fetch may advance the watermark
        if mode != "window" and not limit:
            cache_manager.set_last_sync(watermark)
            # Un-backdated start time: what freshness checks compare against
            cache_manager.set_last_successful_sync(
                started_at.strftime("%Y-%m-%dT%H:%M:%SZ")
            )
        last_sync = cache_manager.get_last_sync()

        # Record Splitwise's own group balance. A cached subset of expenses can
        # never reproduce it, so it is fetched, not computed. A failure here
        # must not fail the sync; it is reported instead.
        partner_balance = None
        partner_balance_at = None
        balance_error = None
        try:
            balance = splitwise_client.get_partner_balance()
            partner_balance = f"{Decimal(balance):.2f}"
            partner_balance_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            cache_manager.set_sync_state("partner_balance", partner_balance)
            cache_manager.set_sync_state("partner_balance_at", partner_balance_at)
        except (SplitwiseError, requests.RequestException, ArithmeticError, TypeError, ValueError) as e:
            balance_error = f"Could not fetch group balance: {e}"


        return {
            "partner_balance": partner_balance,
            "partner_balance_at": partner_balance_at,
            "balance_error": balance_error,
            "synced_count": len(expenses),
            "mode": mode,
            "updated_after": updated_after,
            "last_sync": last_sync,
            "previous_last_sync": previous_last_sync,
            "last_sync_at": last_sync,
            "last_successful_sync": cache_manager.get_last_successful_sync(),
            "cache_size": cache_manager.count_expenses()
        }

    except KeyError as e:
        return {
            "error": f"Missing required argument: {e}",
            "status": "error"
        }
    except Exception as e:
        return {
            "error": f"Failed to sync cache: {e}",
            "status": "error"
        }


def _stored_shares(raw_json, payer_id, partner_id):
    """
    Owed shares recorded by Splitwise for (payer, partner), or None.

    Reads ``users[].owed_share`` from the cached API JSON, so an expense is
    reported exactly as stored (including a ``remainder_to="payer"`` cent).
    Returns None when the JSON is missing/malformed, either user is absent, or
    the stored owed shares do not add up to the cost, so the caller recomputes.
    """
    try:
        data = json.loads(raw_json) if raw_json else None
        users = {str(u.get("user_id")): u for u in (data or {}).get("users") or []}
        payer = users[str(payer_id)]
        partner = users[str(partner_id)]
        owed = (Decimal(str(payer["owed_share"])), Decimal(str(partner["owed_share"])))
        if sum(owed) != to_cents(data["cost"]):
            return None
        return float(owed[0]), float(owed[1])
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
        return None


async def handle_get_expenses(
    cache_manager: CacheManager,
    arguments: Dict[str, Any],
    splitwise_client: Optional[SplitwiseClient] = None,
) -> Dict[str, Any]:
    """
    Handle splitwise_get_expenses tool.

    Args:
        cache_manager: Cache manager instance
        arguments: Tool arguments
            - group_id: str
            - start_date: str (YYYY-MM-DD)
            - end_date: str (YYYY-MM-DD, optional)

    Returns:
        {
            "expenses": [
                {
                    "id": str,
                    "description": str,
                    "amount": float,
                    "date": str,
                    "payer_owes": float,
                    "partner_owes": float
                }
            ],
            "total_count": int
        }
    """
    try:
        # group_id = arguments["group_id"]  # Could filter by group in future
        start_date = arguments["start_date"]
        end_date = arguments.get("end_date")

        # Get expenses from cache
        expenses = cache_manager.get_expenses_for_timeframe(
            start_date=start_date,
            end_date=end_date
        )

        # Format expenses for output
        formatted_expenses = []
        for exp in expenses:
            # Prefer the shares Splitwise stored (cached raw_json users); fall
            # back to a 50/50 recompute using the configured remainder_to.
            stored = None
            remainder_to = "partner"
            if splitwise_client is not None:
                remainder_to = splitwise_client.remainder_to
                stored = _stored_shares(
                    exp.raw_json, splitwise_client.payer_id, splitwise_client.partner_id
                )
            if stored is not None:
                payer_owes, partner_owes = stored
            else:
                payer_owes, partner_owes = calculate_split(
                    exp.cost, "50/50", remainder_to=remainder_to
                )

            formatted_expenses.append({
                "id": exp.expense_id,
                "description": exp.description,
                "amount": exp.cost,
                "date": exp.date,
                "payer_owes": payer_owes,
                "partner_owes": partner_owes
            })

        return {
            "expenses": formatted_expenses,
            "total_count": len(formatted_expenses)
        }

    except KeyError as e:
        return {
            "error": f"Missing required argument: {e}",
            "status": "error"
        }
    except Exception as e:
        return {
            "error": f"Failed to get expenses: {e}",
            "status": "error"
        }


async def handle_delete_expense(
    cache_manager: CacheManager,
    splitwise_client: SplitwiseClient,
    arguments: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Handle splitwise_delete_expense tool.

    Args:
        cache_manager: Cache manager instance
        splitwise_client: Splitwise API client
        arguments: Tool arguments
            - expense_id: str
            - group_id: str

    Returns:
        {
            "status": "deleted",
            "expense_id": str
        }
    """
    try:
        expense_id = arguments["expense_id"]
        # group_id = arguments["group_id"]  # Could validate group in future

        # Delete from Splitwise
        try:
            splitwise_client.delete_expense(expense_id)
        except SplitwiseError as e:
            return {
                "error": f"Splitwise API error: {e}",
                "status": "error"
            }

        # Delete from cache
        cache_manager.delete_expense(expense_id)

        return {
            "status": "deleted",
            "expense_id": expense_id
        }

    except KeyError as e:
        return {
            "error": f"Missing required argument: {e}",
            "status": "error"
        }
    except Exception as e:
        return {
            "error": f"Failed to delete expense: {e}",
            "status": "error"
        }


async def handle_create_comment(
    splitwise_client: SplitwiseClient,
    arguments: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Handle splitwise_create_comment tool.

    Args:
        splitwise_client: Splitwise API client
        arguments: Tool arguments
            - expense_id: str
            - content: str

    Returns:
        {
            "status": "created",
            "comment_id": str,
            "content": str
        }
    """
    try:
        expense_id = arguments["expense_id"]
        content = arguments["content"]

        try:
            comment = splitwise_client.create_comment(expense_id, content)
        except SplitwiseError as e:
            return {
                "error": f"Splitwise API error: {e}",
                "status": "error"
            }

        return {
            "status": "created",
            "comment_id": str(comment["id"]),
            "content": comment["content"]
        }

    except KeyError as e:
        return {
            "error": f"Missing required argument: {e}",
            "status": "error"
        }
    except Exception as e:
        return {
            "error": f"Failed to create comment: {e}",
            "status": "error"
        }


async def handle_find_by_order_id(
    cache_manager: CacheManager,
    arguments: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Handle splitwise_find_by_order_id tool.

    Searches cached Splitwise expenses for an order ID in the notes field.
    This is the most reliable duplicate detection method.

    Args:
        cache_manager: Cache manager instance
        arguments: Tool arguments
            - order_id: str (Amazon order ID)
            - group_id: str (optional, for future filtering)

    Returns:
        {
            "found": bool,
            "expense": {
                "expense_id": str,
                "description": str,
                "cost": float,
                "date": str,
                "notes": str
            } or None
        }
    """
    try:
        order_id = arguments["order_id"]

        # Search for expense by order_id in notes
        expense = cache_manager.find_by_order_id(order_id)

        if expense:
            return {
                "found": True,
                "expense": expense
            }
        else:
            return {
                "found": False,
                "expense": None
            }

    except KeyError as e:
        return {
            "error": f"Missing required argument: {e}",
            "status": "error"
        }
    except Exception as e:
        return {
            "error": f"Failed to find expense: {e}",
            "status": "error"
        }
