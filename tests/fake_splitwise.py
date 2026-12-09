"""
An in-memory stand-in for the Splitwise HTTP API, used by the tool tests.

It replaces ``requests.get`` and ``requests.post`` and answers the endpoints
the client uses with the response shapes documented at
https://dev.splitwise.com, including the cases where Splitwise answers
200 OK for a request it rejected. No test ever talks to the real API.
"""

from datetime import datetime, timezone
from decimal import Decimal
from itertools import count
from typing import Any, Dict, List, Optional
from unittest.mock import Mock
from urllib.parse import urlparse

import requests

API_KEY = "test-key-not-real"
GROUP_ID = "777"
PAYER_ID = "1"
PARTNER_ID = "2"

CONFIG = {
    "api_key": API_KEY,
    "group_id": GROUP_ID,
    "payer_id": PAYER_ID,
    "partner_id": PARTNER_ID,
}


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _response(status: int, payload: Optional[Dict[str, Any]] = None, text: str = "") -> Mock:
    resp = Mock()
    resp.status_code = status
    resp.text = text or (str(payload) if payload is not None else "")
    resp.json.return_value = payload if payload is not None else {}
    return resp


class FakeSplitwiseAPI:
    """
    Stateful fake. Knobs for failure modes:

    - ``fail_status``: endpoint name -> HTTP status to return (e.g. {"create_expense": 500})
    - ``reject``: endpoint name -> ``errors`` dict returned with 200 OK
    - ``timeout_after_create``: create the expense, then raise requests.Timeout
    """

    def __init__(self) -> None:
        self.expenses: Dict[int, Dict[str, Any]] = {}
        self.comments: List[Dict[str, Any]] = []
        self.calls: List[Dict[str, Any]] = []
        self.ids = count(5000)
        self.comment_ids = count(900)
        self.fail_status: Dict[str, int] = {}
        self.reject: Dict[str, Dict[str, Any]] = {}
        self.timeout_after_create = False

    # ----- seeding -------------------------------------------------------

    def add_expense(
        self,
        description: str,
        cost: str,
        date: str,
        payer_owed: str,
        partner_owed: str,
        details: Optional[str] = None,
        updated_at: str = "2026-01-01T00:00:00Z",
        deleted: bool = False,
    ) -> int:
        """Seed an expense as if it had been entered in the Splitwise app."""
        expense_id = next(self.ids)
        self.expenses[expense_id] = {
            "id": expense_id,
            "group_id": int(GROUP_ID),
            "description": description,
            "details": details,
            "cost": cost,
            "currency_code": "USD",
            "date": f"{date}T00:00:00Z",
            "created_at": updated_at,
            "updated_at": updated_at,
            "deleted_at": updated_at if deleted else None,
            "users": [
                {"user_id": int(PAYER_ID), "paid_share": cost, "owed_share": payer_owed},
                {"user_id": int(PARTNER_ID), "paid_share": "0.00", "owed_share": partner_owed},
            ],
        }
        return expense_id

    def live(self) -> List[Dict[str, Any]]:
        return [e for e in self.expenses.values() if e["deleted_at"] is None]

    # ----- transport -----------------------------------------------------

    def _record(self, method: str, url: str, headers, params=None, data=None) -> str:
        assert headers and headers.get("Authorization") == f"Bearer {API_KEY}", "missing Bearer auth"
        path = urlparse(url).path
        assert path.startswith("/api/v3.0/"), f"unexpected URL {url}"
        endpoint = path[len("/api/v3.0/"):]
        self.calls.append({"method": method, "endpoint": endpoint, "params": params, "data": data})
        return endpoint

    def get(self, url, headers=None, params=None, timeout=None, **kwargs):
        assert timeout, "every request must set a timeout"
        endpoint = self._record("GET", url, headers, params=params)
        name = endpoint.split("/")[0]
        if name in self.fail_status:
            return _response(self.fail_status[name], text=f"{name} failed")
        if endpoint == "get_expenses":
            return self._get_expenses(params or {})
        if name == "get_group":
            return self._get_group(endpoint.split("/")[1])
        if name == "get_expense":
            return self._get_expense(int(endpoint.split("/")[1]))
        raise AssertionError(f"unexpected GET {endpoint}")

    def post(self, url, headers=None, data=None, timeout=None, **kwargs):
        assert timeout, "every request must set a timeout"
        endpoint = self._record("POST", url, headers, data=data)
        name = endpoint.split("/")[0]
        if name in self.fail_status:
            return _response(self.fail_status[name], text=f"{name} failed")
        if name == "create_expense":
            return self._create_expense(data)
        if name == "delete_expense":
            return self._delete_expense(int(endpoint.split("/")[1]))
        if name == "create_comment":
            return self._create_comment(data)
        raise AssertionError(f"unexpected POST {endpoint}")

    def install(self, monkeypatch) -> "FakeSplitwiseAPI":
        monkeypatch.setattr(requests, "get", self.get)
        monkeypatch.setattr(requests, "post", self.post)
        return self

    # ----- endpoints -----------------------------------------------------

    def _create_expense(self, data: Dict[str, str]):
        if "create_expense" in self.reject:
            return _response(200, {"expenses": [], "errors": self.reject["create_expense"]})
        cost = Decimal(data["cost"])
        owed = Decimal(data["users__0__owed_share"]) + Decimal(data["users__1__owed_share"])
        paid = Decimal(data["users__0__paid_share"]) + Decimal(data["users__1__paid_share"])
        if owed != cost or paid != cost:
            # What Splitwise really does with shares that do not add up
            return _response(200, {"expenses": [], "errors": {"base": ["shares do not add up"]}})
        expense_id = next(self.ids)
        now = utc_now()
        expense = {
            "id": expense_id,
            "group_id": int(data["group_id"]),
            "description": data["description"],
            "details": data.get("details"),
            "cost": data["cost"],
            "currency_code": "USD",
            "category": {"id": int(data["category_id"])} if data.get("category_id") else None,
            "date": f"{data['date']}T00:00:00Z",
            "created_at": now,
            "updated_at": now,
            "deleted_at": None,
            "users": [
                {
                    "user_id": int(data[f"users__{i}__user_id"]),
                    "paid_share": data[f"users__{i}__paid_share"],
                    "owed_share": data[f"users__{i}__owed_share"],
                }
                for i in (0, 1)
            ],
        }
        self.expenses[expense_id] = expense
        if self.timeout_after_create:
            raise requests.Timeout("read timed out")
        return _response(200, {"expenses": [expense], "errors": {}})

    def _get_expenses(self, params: Dict[str, Any]):
        assert str(params.get("group_id")) == GROUP_ID
        rows = sorted(self.expenses.values(), key=lambda e: e["id"])
        if params.get("updated_after"):
            rows = [e for e in rows if e["updated_at"] > params["updated_after"]]
        if params.get("dated_after"):
            rows = [e for e in rows if e["date"][:10] >= params["dated_after"]]
        offset = int(params.get("offset") or 0)
        limit = int(params.get("limit") or 0)
        rows = rows[offset:offset + limit] if limit else rows[offset:]
        return _response(200, {"expenses": rows})

    def _get_group(self, group_id: str):
        if group_id != GROUP_ID:
            return _response(404, text="Not Found")
        partner_owes = sum(
            (Decimal(u["owed_share"]) for e in self.live() for u in e["users"]
             if str(u["user_id"]) == PARTNER_ID),
            Decimal("0"),
        )
        debts = []
        if partner_owes:
            debts.append({"from": int(PARTNER_ID), "to": int(PAYER_ID),
                          "amount": f"{partner_owes:.2f}", "currency_code": "USD"})
        members = [
            {"id": int(PAYER_ID), "balance": [{"currency_code": "USD", "amount": f"{partner_owes:.2f}"}]},
            {"id": int(PARTNER_ID), "balance": [{"currency_code": "USD", "amount": f"{-partner_owes:.2f}"}]},
        ]
        return _response(200, {"group": {"id": int(GROUP_ID), "members": members,
                                          "original_debts": debts, "simplified_debts": debts}})

    def _get_expense(self, expense_id: int):
        expense = self.expenses.get(expense_id)
        if expense is None:
            return _response(404, {"errors": {"base": ["Expense not found"]}}, text="Expense not found")
        return _response(200, {"expense": expense})

    def _delete_expense(self, expense_id: int):
        if "delete_expense" in self.reject:
            return _response(200, {"success": False, "errors": self.reject["delete_expense"]})
        expense = self.expenses.get(expense_id)
        if expense is None or expense["deleted_at"] is not None:
            return _response(200, {"success": False, "errors": {"base": ["Expense not found"]}})
        expense["deleted_at"] = expense["updated_at"] = utc_now()
        return _response(200, {"success": True, "errors": {}})

    def _create_comment(self, data: Dict[str, str]):
        if "create_comment" in self.reject:
            return _response(200, {"errors": self.reject["create_comment"]})
        if int(data["expense_id"]) not in self.expenses:
            return _response(404, text="Not Found")
        comment = {"id": next(self.comment_ids), "content": data["content"],
                   "relation_id": int(data["expense_id"])}
        self.comments.append(comment)
        return _response(200, {"comment": comment})
