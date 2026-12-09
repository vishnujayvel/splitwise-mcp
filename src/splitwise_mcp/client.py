"""
Splitwise API client for expense creation.

Based on Splitwise API v3.0 patterns from Splitsage Chrome extension.
Migrated from scripts/splitwise_client.py for use in MCP server.
"""

import re
from decimal import Decimal, InvalidOperation

import requests
from typing import Any, Dict, Optional

from .splitting import REMAINDER_CHOICES, calculate_split, to_cents

# Seconds to wait for Splitwise before giving up on a request
REQUEST_TIMEOUT = 30


class SplitwiseError(Exception):
    """Raised when Splitwise API returns an error."""
    pass


_EXPENSE_ID_RE = re.compile(r"^[0-9]{1,20}$")


def validate_expense_id(expense_id: Any) -> str:
    """
    Return ``expense_id`` as a string of digits, or raise ValueError.

    Splitwise expense ids are positive integers. The id is placed in a URL
    path, so anything else (``"1/../../delete_group/42"``, ``"1?x="``) could
    send the request to a different API endpoint: requests normalizes ``..``
    segments before sending. Tool input comes from a model that may have read
    untrusted text, so it is checked here rather than trusted.
    """
    if isinstance(expense_id, bool):
        raise ValueError(f"Invalid expense_id: {expense_id!r}")
    text = str(expense_id).strip()
    if not _EXPENSE_ID_RE.match(text):
        raise ValueError(f"Invalid expense_id: {expense_id!r} (expected a numeric Splitwise id)")
    return text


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
    ENDPOINT_GET_EXPENSE = "/get_expense/{expense_id}"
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
        # Normalize the amount to cents ONCE (ROUND_HALF_UP) so cost, paid_share
        # and the owed shares all come from the same exact value. Sub-cent inputs
        # are rounded, not rejected: callers pass floats (sums, conversions) where
        # tiny noise like 0.1 + 0.2 is legitimate.
        total = to_cents(amount)
        payer_owed, partner_owed = self._calculate_split(total, split_ratio)

        # Build form-encoded data (Splitwise API v3.0 uses form encoding, not JSON)
        data = {
            "cost": f"{total:.2f}",
            "description": description,
            "date": date,
            "group_id": self.group_id,
            # Payer always pays upfront (paid_share = amount)
            "users__0__user_id": self.payer_id,
            "users__0__paid_share": f"{total:.2f}",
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

        # Splitwise answers 200 OK even when it rejects the expense; the call
        # only succeeded if ``errors`` is empty (see dev.splitwise.com).
        errors = result.get("errors")
        if errors:
            raise SplitwiseError(f"Splitwise rejected the expense: {errors}")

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

        # limit=0 means "fetch all" per Splitwise API docs. Passed as params so
        # every value is URL-encoded and cannot add or override query fields.
        params: Dict[str, Any] = {
            "group_id": self.group_id,
            "dated_after": dated_after,
            "limit": limit,
        }
        response = requests.get(
            f"{self.base_url}{self.ENDPOINT_GET_EXPENSES}",
            headers=headers,
            params=params,
            timeout=REQUEST_TIMEOUT,
        )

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
        Pairwise net balance between partner and payer, in ``currency``.

        Sign convention: POSITIVE = partner owes payer, NEGATIVE = payer owes
        partner.

        A member's own ``balance[]`` is their total across the whole group, so
        it is wrong when the group has more than two members (debt to a third
        member would show up as debt to the payer). Instead the pairwise figure
        is netted from the group's debt records: ``original_debts`` when
        present, else ``simplified_debts``; each record is
        ``{from, to, amount, currency_code}`` meaning ``from`` owes ``to``.
        Result = (partner -> payer) - (payer -> partner), in ``currency`` only.

        With exactly two members and no debt records the pair is the whole
        group, so the member balance is used (a settled group reports none).
        With more than two members and no debt records the pairwise figure
        cannot be derived, so this raises rather than guess.

        Raises:
            SplitwiseError: If the group cannot be fetched, the partner is not a
                member, a debt amount is malformed, or the pairwise balance
                cannot be derived for a group of more than two members.
        """
        group = self.get_group()
        members = group.get("members") or []
        partner = str(self.partner_id)
        payer = str(self.payer_id)
        member = next((m for m in members if str(m.get("id")) == partner), None)
        if member is None:
            raise SplitwiseError(f"Partner {partner} is not a member of group {self.group_id}")

        debts = group.get("original_debts")
        if not debts:
            debts = group.get("simplified_debts")
        if debts:
            net = Decimal("0.00")
            for debt in debts:
                if debt.get("currency_code") != currency:
                    continue
                try:
                    amount = Decimal(str(debt.get("amount")))
                except InvalidOperation as e:
                    raise SplitwiseError(f"Bad debt amount: {debt!r}") from e
                src, dst = str(debt.get("from")), str(debt.get("to"))
                if src == partner and dst == payer:
                    net += amount
                elif src == payer and dst == partner:
                    net -= amount
            return net if net else Decimal("0.00")

        if len(members) > 2:
            raise SplitwiseError(
                f"Group {self.group_id} has {len(members)} members and no debt records; "
                "cannot derive the payer/partner balance"
            )
        # Two-member group: the partner's group balance is the pairwise balance.
        for entry in member.get("balance") or []:
            if entry.get("currency_code") == currency:
                try:
                    amount = Decimal(str(entry.get("amount")))
                except InvalidOperation as e:
                    raise SplitwiseError(f"Bad balance amount: {entry!r}") from e
                return -amount if amount else Decimal("0.00")
        return Decimal("0.00")

    def get_expense(self, expense_id: str) -> Dict[str, Any]:
        """
        Fetch one expense by id.

        Raises:
            SplitwiseError: If API returns error status or no expense
            ValueError: If ``expense_id`` is not a numeric Splitwise id
        """
        expense_id = validate_expense_id(expense_id)
        response = requests.get(
            f"{self.base_url}{self.ENDPOINT_GET_EXPENSE.format(expense_id=expense_id)}",
            headers={"Authorization": f"Bearer {self.api_key}"},
            timeout=REQUEST_TIMEOUT,
        )
        if response.status_code != 200:
            raise SplitwiseError(
                f"Get expense error {response.status_code}: {response.text}"
            )
        expense = response.json().get("expense")
        if not isinstance(expense, dict):
            raise SplitwiseError("Unexpected get_expense response: no 'expense'")
        return expense

    def delete_expense(self, expense_id: str) -> Dict[str, Any]:
        """
        Delete an expense from Splitwise.

        Args:
            expense_id: ID of the expense to delete

        Returns:
            API response dictionary

        Raises:
            SplitwiseError: If API returns error status
            ValueError: If ``expense_id`` is not a numeric Splitwise id
        """
        expense_id = validate_expense_id(expense_id)
        # The API key can reach every group the user is in. Only delete
        # expenses in the configured group, so a confused or misled agent
        # cannot delete expenses elsewhere.
        expense = self.get_expense(expense_id)
        if str(expense.get("group_id")) != str(self.group_id):
            raise SplitwiseError(
                f"Expense {expense_id} is not in the configured group {self.group_id}; "
                "refusing to delete it"
            )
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
        # Splitwise answers 200 OK even when the delete fails; it only
        # succeeded if ``success`` is true (see dev.splitwise.com).
        if not result.get("success"):
            raise SplitwiseError(
                f"Splitwise did not delete expense {expense_id}: {result.get('errors') or result}"
            )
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
            ValueError: If ``expense_id`` is not a numeric Splitwise id
        """
        expense_id = validate_expense_id(expense_id)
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

        errors = result.get("errors")
        if errors:
            raise SplitwiseError(f"Splitwise rejected the comment: {errors}")
        if "comment" not in result:
            raise SplitwiseError(f"Unexpected API response structure: {result}")

        return result["comment"]

    def calculate_split(self, amount: "float | Decimal", split_ratio: str) -> tuple[float, float]:
        """
        Public wrapper around :meth:`_calculate_split`.

        Validates ``split_ratio`` and returns ``(payer_owed, partner_owed)`` without
        touching the Splitwise API. Raises ValueError on an invalid ratio.
        """
        return self._calculate_split(amount, split_ratio)

    def _calculate_split(self, amount: "float | Decimal", split_ratio: str) -> tuple[float, float]:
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
