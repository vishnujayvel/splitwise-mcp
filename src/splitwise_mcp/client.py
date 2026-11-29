"""
Splitwise API client for expense creation.

Based on Splitwise API v3.0 patterns from Splitsage Chrome extension.
Migrated from scripts/splitwise_client.py for use in MCP server.
"""

from decimal import Decimal, InvalidOperation

import requests
from typing import Dict, Any, Optional

from .splitting import REMAINDER_CHOICES, calculate_split

# Seconds to wait for Splitwise before giving up on a request
REQUEST_TIMEOUT = 30


class SplitwiseError(Exception):
    """Raised when Splitwise API returns an error."""
    pass


class SplitwiseClient:
    """
    Splitwise API v3.0 client for creating expenses.

    Uses form-encoded POST requests (not JSON) following Splitwise API v3.0 spec.
    """

    API_BASE_URL = "https://secure.splitwise.com/api/v3.0"
    ENDPOINT_CREATE_EXPENSE = "/create_expense"
    ENDPOINT_GET_EXPENSES = "/get_expenses"
    ENDPOINT_GET_GROUP = "/get_group/{group_id}"
    ENDPOINT_DELETE_EXPENSE = "/delete_expense/{expense_id}"
    ENDPOINT_COMMENTS = "/expenses/{expense_id}/comments"
    ENDPOINT_CREATE_COMMENT = "/create_comment"

    def __init__(self, config: Dict[str, str]):
        """
        Initialize Splitwise client with configuration.

        Args:
            config: Configuration dictionary with keys:
                - api_key: Splitwise API key
                - group_id: Splitwise group ID
                - payer_id: Primary payer's Splitwise user ID
                - partner_id: Partner's Splitwise user ID
                - remainder_to: (optional) "partner" (default) or "payer"; who owes
                  the leftover cent when a split does not divide evenly
        """
        self.api_key = config["api_key"]
        self.group_id = config["group_id"]
        self.payer_id = config["payer_id"]
        self.partner_id = config["partner_id"]
        # Who absorbs the leftover cent when a split does not divide evenly
        self.remainder_to = config.get("remainder_to") or "partner"
        if self.remainder_to not in REMAINDER_CHOICES:
            raise ValueError(
                f"Invalid remainder_to: {self.remainder_to!r}. Use 'partner' or 'payer'"
            )
        self.base_url = self.API_BASE_URL

    def identity_arguments(self) -> Dict[str, str]:
        """User-id arguments that handle_create_expense validates against config."""
        return {"payer_id": self.payer_id, "partner_id": self.partner_id}

    def create_expense(
        self,
        description: str,
        amount: float,
        date: str,
        split_ratio: str = "50/50",
        order_id: Optional[str] = None,
        category_id: Optional[int] = None
    ) -> Dict[str, Any]:
        """
        Create an expense in Splitwise.

        Args:
            description: Expense description
            amount: Total amount
            date: Date in YYYY-MM-DD format
            split_ratio: Either integer percentages "X/Y" with X+Y=100 ("50/50",
                   "100/0" = 100% payer, "0/100" = 100% partner), or exact dollar
                   shares "payer:X,partner:Y" (e.g. "payer:55.87,partner:44.13")
                   whose sum must equal ``amount`` within $0.01.
            order_id: Optional order ID (added to details field for traceability)
            category_id: Optional numeric Splitwise category id

        Returns:
            Created expense dictionary from API response

        Raises:
            SplitwiseError: If API returns error status
        """
        # Calculate split amounts based on ratio
        payer_owed, partner_owed = self._calculate_split(amount, split_ratio)

        # Build form-encoded data (Splitwise API v3.0 uses form encoding, not JSON)
        data = {
            "cost": f"{amount:.2f}",
            "description": description,
            "date": date,
            "group_id": self.group_id,
            # Payer always pays upfront (paid_share = amount)
            "users__0__user_id": self.payer_id,
            "users__0__paid_share": f"{amount:.2f}",
            "users__0__owed_share": f"{payer_owed:.2f}",
            # Partner never pays upfront
            "users__1__user_id": self.partner_id,
            "users__1__paid_share": "0.00",
            "users__1__owed_share": f"{partner_owed:.2f}",
        }

        # Add order ID to details field for traceability
        if order_id:
            data["details"] = f"Order #{order_id}"

        if category_id is not None:
            data["category_id"] = str(category_id)

        # Make API request with Bearer token
        headers = {
            "Authorization": f"Bearer {self.api_key}"
        }

        response = requests.post(
            f"{self.base_url}{self.ENDPOINT_CREATE_EXPENSE}",
            headers=headers,
            data=data,  # Form-encoded, not JSON
            timeout=REQUEST_TIMEOUT
        )

        # Check for errors
        if response.status_code != 200:
            raise SplitwiseError(
                f"Splitwise API error {response.status_code}: {response.text}"
            )

        result = response.json()

        # Handle different response structures
        if "expenses" in result and len(result["expenses"]) > 0:
            expense = result["expenses"][0]
        elif "expense" in result:
            expense = result["expense"]
        else:
            raise SplitwiseError(f"Unexpected API response structure: {result}")

        return expense

    def get_expenses(self, days: int = 7, limit: int = 0, dated_after: Optional[str] = None) -> list[Dict[str, Any]]:
        """
        Get recent expenses from the group for duplicate detection.

        Args:
            days: Number of days to look back (default: 7, ignored if dated_after provided)
            limit: Max expenses to return (0 = all, default: 0)
            dated_after: Explicit start date in YYYY-MM-DD format (overrides days parameter)

        Returns:
            List of expense dictionaries

        Raises:
            SplitwiseError: If API returns error status

        Note:
            Splitwise API default limit is 20 expenses per page.
            Setting limit=0 fetches ALL expenses in one call.
        """
        from datetime import datetime, timedelta

        # Calculate dated_after parameter
        if dated_after is None:
            dated_after = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")

        headers = {
            "Authorization": f"Bearer {self.api_key}"
        }

        # Build URL with query parameters
        # limit=0 means "fetch all" per Splitwise API docs
        url = (
            f"{self.base_url}{self.ENDPOINT_GET_EXPENSES}"
            f"?group_id={self.group_id}"
            f"&dated_after={dated_after}"
            f"&limit={limit}"
        )

        response = requests.get(url, headers=headers, timeout=REQUEST_TIMEOUT)

        if response.status_code != 200:
            raise SplitwiseError(
                f"Get expenses error {response.status_code}: {response.text}"
            )

        result = response.json()
        expenses = result.get("expenses", [])

        # Filter out soft-deleted expenses (deleted_at is not None)
        # Splitwise API returns deleted expenses by default - we must filter them
        active_expenses = [e for e in expenses if e.get("deleted_at") is None]
        return active_expenses

    def get_expenses_for_sync(
        self,
        days: Optional[int] = 7,
        limit: int = 0,
        dated_after: Optional[str] = None,
        updated_after: Optional[str] = None,
    ) -> list[Dict[str, Any]]:
        """
        Get expenses for cache sync, INCLUDING deleted ones.

        This is used by sync_cache to properly remove soft-deleted expenses from the local cache.
        For duplicate detection and display, use get_expenses() instead.

        Prefer ``updated_after``: it selects by when an expense was created or
        changed, so an expense created today with an older *date* is still
        returned. ``dated_after`` filters by the expense date and misses those.

        Args:
            days: Look-back in days, used only when neither ``updated_after`` nor
                ``dated_after`` is given. ``None`` means no filter (full sync).
            limit: Max expenses to return (0 = all, default: 0)
            dated_after: Start date in YYYY-MM-DD format (filters by expense date)
            updated_after: ISO-8601 UTC timestamp (e.g. "2026-01-31T12:00:00Z");
                only expenses created/updated after it are returned

        Returns:
            List of ALL expense dictionaries including soft-deleted ones
        """
        from datetime import datetime, timedelta

        headers = {
            "Authorization": f"Bearer {self.api_key}"
        }

        params: Dict[str, Any] = {"group_id": self.group_id}
        if updated_after:
            params["updated_after"] = updated_after
        elif dated_after:
            params["dated_after"] = dated_after
        elif days is not None:
            params["dated_after"] = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")

        # Page through results so large incremental syncs are never truncated
        page_size = 100
        offset = 0
        collected: list[Dict[str, Any]] = []
        for _ in range(1000):  # hard stop against a misbehaving server
            page_params = dict(params, limit=page_size, offset=offset)
            response = requests.get(
                f"{self.base_url}{self.ENDPOINT_GET_EXPENSES}",
                headers=headers,
                params=page_params,
                timeout=REQUEST_TIMEOUT,
            )

            if response.status_code != 200:
                raise SplitwiseError(
                    f"Get expenses error {response.status_code}: {response.text}"
                )

            # Return ALL expenses including deleted for sync purposes
            page = response.json().get("expenses", [])
            collected.extend(page)
            if limit and len(collected) >= limit:
                return collected[:limit]
            if len(page) < page_size:
                break
            offset += page_size

        return collected

    def get_group(self) -> dict[str, Any]:
        """
        Fetch the configured group (members with per-currency ``balance[]``).

        Raises:
            SplitwiseError: If API returns error status or no group in response
        """
        response = requests.get(
            f"{self.base_url}{self.ENDPOINT_GET_GROUP.format(group_id=self.group_id)}",
            headers={"Authorization": f"Bearer {self.api_key}"},
            timeout=REQUEST_TIMEOUT,
        )
        if response.status_code != 200:
            raise SplitwiseError(
                f"Get group error {response.status_code}: {response.text}"
            )
        group = response.json().get("group")
        if not isinstance(group, dict):
            raise SplitwiseError("Unexpected get_group response: no 'group'")
        return group

    def get_partner_balance(self, currency: str = "USD") -> Decimal:
        """
        Splitwise's own net balance between partner and payer, in ``currency``.

        Sign convention: POSITIVE = partner owes payer, NEGATIVE = payer owes
        partner. Splitwise reports each member's balance as positive when that
        member is owed money, so this is the partner's balance negated.
        Splitwise omits currencies a member is settled in, so a missing
        ``currency`` entry (or an empty ``balance[]``) is 0.00.

        Raises:
            SplitwiseError: If the group cannot be fetched or the partner is
                not a member of it.
        """
        group = self.get_group()
        for member in group.get("members") or []:
            if str(member.get("id")) != str(self.partner_id):
                continue
            for entry in member.get("balance") or []:
                if entry.get("currency_code") == currency:
                    try:
                        amount = Decimal(str(entry.get("amount")))
                    except InvalidOperation as e:
                        raise SplitwiseError(f"Bad balance amount: {entry!r}") from e
                    return -amount if amount else Decimal("0.00")
            return Decimal("0.00")
        raise SplitwiseError(f"Partner {self.partner_id} is not a member of group {self.group_id}")

    def delete_expense(self, expense_id: str) -> Dict[str, Any]:
        """
        Delete an expense from Splitwise.

        Args:
            expense_id: ID of the expense to delete

        Returns:
            API response dictionary

        Raises:
            SplitwiseError: If API returns error status
        """
        headers = {
            "Authorization": f"Bearer {self.api_key}"
        }

        url = f"{self.base_url}{self.ENDPOINT_DELETE_EXPENSE.format(expense_id=expense_id)}"

        response = requests.post(url, headers=headers, timeout=REQUEST_TIMEOUT)

        if response.status_code != 200:
            raise SplitwiseError(
                f"Delete expense error {response.status_code}: {response.text}"
            )

        result = response.json()
        return result

    def create_comment(self, expense_id: str, content: str) -> Dict[str, Any]:
        """
        Create a comment on an existing Splitwise expense.

        Args:
            expense_id: ID of the expense to comment on
            content: Comment text

        Returns:
            Created comment dictionary from API response

        Raises:
            SplitwiseError: If API returns error status
        """
        headers = {
            "Authorization": f"Bearer {self.api_key}"
        }

        data = {
            "expense_id": expense_id,
            "content": content,
        }

        response = requests.post(
            f"{self.base_url}{self.ENDPOINT_CREATE_COMMENT}",
            headers=headers,
            data=data,  # Form-encoded, not JSON
            timeout=REQUEST_TIMEOUT
        )

        if response.status_code != 200:
            raise SplitwiseError(
                f"Create comment error {response.status_code}: {response.text}"
            )

        result = response.json()

        if "comment" not in result:
            raise SplitwiseError(f"Unexpected API response structure: {result}")

        return result["comment"]

    def calculate_split(self, amount: float, split_ratio: str) -> tuple[float, float]:
        """
        Public wrapper around :meth:`_calculate_split`.

        Validates ``split_ratio`` and returns ``(payer_owed, partner_owed)`` without
        touching the Splitwise API. Raises ValueError on an invalid ratio.
        """
        return self._calculate_split(amount, split_ratio)

    def _calculate_split(self, amount: float, split_ratio: str) -> tuple[float, float]:
        """
        Calculate owed shares (payer, partner) for ``split_ratio``.

        Shares are whole cents and sum exactly to ``amount``. When a percentage
        split does not divide evenly, the leftover cent(s) go to the person
        configured by ``remainder_to`` (the partner by default). See
        :mod:`splitwise_mcp.splitting` for the accepted ratio forms.

        Raises:
            ValueError: If the ratio is malformed or does not reconcile with amount.
        """
        return calculate_split(
            amount,
            split_ratio,
            payer_name="payer",
            partner_name="partner",
            remainder_to=self.remainder_to,
        )
