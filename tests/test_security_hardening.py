"""
Security regression tests. All HTTP is mocked.

1. expense_id is placed in a URL path; a crafted id such as
   "1/../../delete_group/42" must never reach requests (it would be normalized
   to POST /delete_group/42).
2. get_expenses sends its values as encoded query params, so a crafted
   dated_after cannot add or override fields such as group_id.
3. A new cache file is created owner-only (0600).
"""

import asyncio
import os
import stat
import sys
import tempfile
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from splitwise_mcp.cache import CacheManager
from splitwise_mcp.client import SplitwiseClient, SplitwiseError, validate_expense_id
from splitwise_mcp.tools import handle_create_comment, handle_delete_expense

CONFIG = {"api_key": "k", "group_id": "7", "payer_id": "1", "partner_id": "2"}

BAD_IDS = [
    "1/../../delete_group/42",
    "../delete_group/42",
    "1?x=",
    "1#frag",
    "12 34",
    "",
    "-5",
    "1.0",
    "abc",
    None,
    True,
]


def ok_response(body):
    resp = Mock()
    resp.status_code = 200
    resp.json.return_value = body
    return resp


@pytest.mark.parametrize("bad", BAD_IDS)
def test_validate_expense_id_rejects_non_numeric(bad):
    with pytest.raises(ValueError):
        validate_expense_id(bad)


@pytest.mark.parametrize("good,expected", [("123", "123"), (123, "123"), (" 42 ", "42")])
def test_validate_expense_id_accepts_numeric(good, expected):
    assert validate_expense_id(good) == expected


@pytest.mark.parametrize("bad", ["1/../../delete_group/42", "1?x=", "abc"])
def test_delete_expense_never_sends_crafted_path(bad):
    client = SplitwiseClient(CONFIG)
    with patch("splitwise_mcp.client.requests.post") as post:
        with pytest.raises(ValueError):
            client.delete_expense(bad)
    post.assert_not_called()


def test_delete_expense_numeric_id_hits_delete_endpoint():
    client = SplitwiseClient(CONFIG)
    in_group = ok_response({"expense": {"id": 123, "group_id": 7}})
    with patch("splitwise_mcp.client.requests.get", return_value=in_group) as get, \
         patch("splitwise_mcp.client.requests.post", return_value=ok_response({"success": True})) as post:
        client.delete_expense("123")
    assert get.call_args.args[0].endswith("/get_expense/123")
    assert post.call_args.args[0].endswith("/delete_expense/123")


@pytest.mark.parametrize("group_id", [8, None, "70"])
def test_delete_expense_refuses_other_group(group_id):
    client = SplitwiseClient(CONFIG)
    other = ok_response({"expense": {"id": 123, "group_id": group_id}})
    with patch("splitwise_mcp.client.requests.get", return_value=other), \
         patch("splitwise_mcp.client.requests.post") as post:
        with pytest.raises(SplitwiseError, match="not in the configured group"):
            client.delete_expense("123")
    post.assert_not_called()


def test_delete_expense_stops_when_lookup_fails():
    client = SplitwiseClient(CONFIG)
    missing = Mock(status_code=404, text="not found")
    with patch("splitwise_mcp.client.requests.get", return_value=missing), \
         patch("splitwise_mcp.client.requests.post") as post:
        with pytest.raises(SplitwiseError):
            client.delete_expense("123")
    post.assert_not_called()


def test_create_comment_rejects_crafted_id():
    client = SplitwiseClient(CONFIG)
    with patch("splitwise_mcp.client.requests.post") as post:
        with pytest.raises(ValueError):
            client.create_comment("1/../x", "hi")
    post.assert_not_called()


def test_delete_tool_returns_error_and_keeps_cache():
    with tempfile.TemporaryDirectory() as d:
        cache = CacheManager(os.path.join(d, "c.db"))
        client = SplitwiseClient(CONFIG)
        with patch("splitwise_mcp.client.requests.post") as post:
            result = asyncio.run(handle_delete_expense(
                cache, client, {"expense_id": "1/../../delete_group/7", "group_id": "7"}
            ))
        post.assert_not_called()
        assert result["status"] == "error"
        assert "Invalid expense_id" in result["error"]
        cache.close()


def test_comment_tool_returns_error():
    client = SplitwiseClient(CONFIG)
    with patch("splitwise_mcp.client.requests.post") as post:
        result = asyncio.run(handle_create_comment(client, {"expense_id": "x", "content": "c"}))
    post.assert_not_called()
    assert result["status"] == "error"


def test_get_expenses_encodes_query_values():
    client = SplitwiseClient(CONFIG)
    with patch("splitwise_mcp.client.requests.get", return_value=ok_response({"expenses": []})) as get:
        client.get_expenses(dated_after="2026-01-01&group_id=999")
    url = get.call_args.args[0]
    assert "?" not in url
    params = get.call_args.kwargs["params"]
    assert params["group_id"] == "7"
    assert params["dated_after"] == "2026-01-01&group_id=999"


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
def test_new_cache_file_is_owner_only():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "cache.db")
        cache = CacheManager(path)
        mode = stat.S_IMODE(os.stat(path).st_mode)
        cache.close()
        assert mode == 0o600


def test_in_memory_cache_still_works():
    cache = CacheManager(":memory:")
    assert cache.get_expenses_for_timeframe("2020-01-01") == []
    cache.close()
