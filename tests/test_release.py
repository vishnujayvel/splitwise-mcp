"""
Packaging and startup checks: the installed command starts a working MCP
server, configuration is normalized, and the cache lands somewhere writable.
"""

import asyncio
import json
import os
import re
import sys
from pathlib import Path

import pytest

import splitwise_mcp
from splitwise_mcp import config as cfg
from splitwise_mcp.config import load_config, resolve_cache_path

ROOT = Path(__file__).resolve().parent.parent
ENV_KEYS = [
    "SPLITWISE_API_KEY", "SPLITWISE_GROUP_ID", "SPLITWISE_PAYER_ID", "SPLITWISE_PARTNER_ID",
    "SPLITWISE_REMAINDER_TO", "SPLITWISE_CONFIG_PATH", "SPLITWISE_CACHE_PATH",
]


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path


class TestPackaging:
    def test_versions_match(self):
        pyproject = (ROOT / "pyproject.toml").read_text()
        version = re.search(r'^version = "([^"]+)"', pyproject, re.M).group(1)
        assert splitwise_mcp.__version__ == version

    def test_console_script_is_declared(self):
        pyproject = (ROOT / "pyproject.toml").read_text()
        assert 'splitwise-mcp = "splitwise_mcp.server:run"' in pyproject
        from splitwise_mcp.server import run
        assert callable(run)

    def test_example_config_has_no_real_key(self):
        example = json.loads((ROOT / "config.example.json").read_text())
        assert example["splitwise"]["api_key"] == "YOUR_SPLITWISE_API_KEY"


class TestConfigNormalization:
    def test_numeric_ids_in_json_become_strings(self, clean_env):
        (clean_env / "config.json").write_text(json.dumps({"splitwise": {
            "api_key": " k ", "group_id": 777, "payer_id": 1, "partner_id": 2}}))
        config = load_config()
        assert (config["api_key"], config["group_id"], config["payer_id"], config["partner_id"]) == \
            ("k", "777", "1", "2")

    def test_config_path_expands_home(self, clean_env, monkeypatch):
        monkeypatch.setenv("HOME", str(clean_env))
        (clean_env / "sw.json").write_text(json.dumps({"splitwise": {
            "api_key": "k", "group_id": "7", "payer_id": "1", "partner_id": "2"}}))
        monkeypatch.setenv("SPLITWISE_CONFIG_PATH", "~/sw.json")
        assert load_config()["group_id"] == "7"


class TestCachePath:
    def test_default_is_in_home(self, clean_env, monkeypatch):
        monkeypatch.setenv("HOME", str(clean_env / "home"))
        path = resolve_cache_path()
        assert path == clean_env / "home" / ".splitwise-mcp" / "splitwise_cache.db"
        assert path.parent.is_dir()

    def test_legacy_cache_in_cwd_is_kept(self, clean_env):
        (clean_env / "splitwise_cache.db").write_bytes(b"")
        assert resolve_cache_path() == cfg.LEGACY_CACHE_PATH

    def test_env_override_expands_home_and_creates_dir(self, clean_env, monkeypatch):
        monkeypatch.setenv("HOME", str(clean_env))
        monkeypatch.setenv("SPLITWISE_CACHE_PATH", "~/data/sw/cache.db")
        path = resolve_cache_path()
        assert path == clean_env / "data" / "sw" / "cache.db"
        assert path.parent.is_dir()


class TestServerStartsOverStdio:
    """Start the real server process and talk MCP to it over stdio."""

    def test_initialize_and_list_tools(self, tmp_path):
        stdio = pytest.importorskip("mcp.client.stdio")
        from mcp import ClientSession

        env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(tmp_path),
            "SPLITWISE_API_KEY": "test-key-not-real",
            "SPLITWISE_GROUP_ID": "777",
            "SPLITWISE_PAYER_ID": "1",
            "SPLITWISE_PARTNER_ID": "2",
            "PYTHONPATH": str(ROOT / "src"),
        }
        params = stdio.StdioServerParameters(
            command=sys.executable, args=["-m", "splitwise_mcp"], env=env, cwd=str(tmp_path))

        async def scenario():
            async with stdio.stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    init = await session.initialize()
                    tools = await session.list_tools()
                    found = await session.call_tool("splitwise_find_by_order_id", {"order_id": "x"})
                    return init, tools, found

        init, tools, found = asyncio.run(asyncio.wait_for(scenario(), timeout=60))
        assert init.serverInfo.name == "splitwise-mcp-server"
        assert len(tools.tools) == 9
        assert json.loads(found.content[0].text) == {"found": False, "expense": None}
        # Cache went to the home directory, not the working directory
        assert (tmp_path / ".splitwise-mcp" / "splitwise_cache.db").exists()

    def test_missing_config_exits_with_clear_error(self, tmp_path):
        import subprocess
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path),
               "PYTHONPATH": str(ROOT / "src")}
        proc = subprocess.run([sys.executable, "-m", "splitwise_mcp"], env=env, cwd=tmp_path,
                              capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        assert proc.returncode != 0
        assert proc.returncode == 1
        assert "Missing required configuration fields" in proc.stderr
        assert "Traceback" not in proc.stderr
