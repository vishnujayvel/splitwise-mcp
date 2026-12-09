"""Configuration loading for Splitwise MCP Server."""

import json
import os
from pathlib import Path

# Cache file name used by earlier releases, relative to the working directory
LEGACY_CACHE_PATH = Path("splitwise_cache.db")


def default_cache_path() -> Path:
    """
    Where the SQLite cache lives when SPLITWISE_CACHE_PATH is not set.

    Earlier releases used ./splitwise_cache.db; it is kept if it already
    exists so an upgrade does not lose reservations. Otherwise the cache goes
    to ~/.splitwise-mcp/splitwise_cache.db, which works whatever directory the
    MCP client starts the server in (Claude Desktop starts it in "/", which
    is not writable).
    """
    if LEGACY_CACHE_PATH.exists():
        return LEGACY_CACHE_PATH
    return Path.home() / ".splitwise-mcp" / "splitwise_cache.db"


def resolve_cache_path() -> Path:
    """Cache path from SPLITWISE_CACHE_PATH (``~`` expanded) or the default; creates the parent directory."""
    configured = os.environ.get("SPLITWISE_CACHE_PATH")
    path = Path(configured).expanduser() if configured else default_cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


class ConfigurationError(Exception):
    """Raised when required configuration is missing or invalid."""
    pass


def load_config() -> dict:
    """
    Load configuration from environment variables or config file.

    Priority:
    1. Environment variables (SPLITWISE_API_KEY, SPLITWISE_GROUP_ID, etc.)
    2. Config file at SPLITWISE_CONFIG_PATH
    3. Config file at ./config.json

    Returns:
        dict: Configuration with keys: api_key, group_id, payer_id, partner_id,
              remainder_to ("partner" by default)

    Raises:
        ConfigurationError: If required configuration is missing
    """
    config = {}

    # Try to load from config file first (will be overridden by env vars)
    config_file_path = None

    # Check SPLITWISE_CONFIG_PATH
    if os.environ.get("SPLITWISE_CONFIG_PATH"):
        config_file_path = Path(os.environ["SPLITWISE_CONFIG_PATH"]).expanduser()
    # Check ./config.json
    elif Path("config.json").exists():
        config_file_path = Path("config.json")

    if config_file_path and config_file_path.exists():
        try:
            with open(config_file_path) as f:
                file_config = json.load(f)
                splitwise_config = file_config.get("splitwise", {})
                config["api_key"] = splitwise_config.get("api_key", "")
                config["group_id"] = splitwise_config.get("group_id", "")
                config["payer_id"] = splitwise_config.get("payer_id", "")
                config["partner_id"] = splitwise_config.get("partner_id", "")
                if splitwise_config.get("remainder_to"):
                    config["remainder_to"] = splitwise_config["remainder_to"]
        except (json.JSONDecodeError, IOError) as e:
            raise ConfigurationError(f"Failed to read config file {config_file_path}: {e}")

    # Environment variables override file config
    if os.environ.get("SPLITWISE_API_KEY"):
        config["api_key"] = os.environ["SPLITWISE_API_KEY"]
    if os.environ.get("SPLITWISE_GROUP_ID"):
        config["group_id"] = os.environ["SPLITWISE_GROUP_ID"]
    if os.environ.get("SPLITWISE_PAYER_ID"):
        config["payer_id"] = os.environ["SPLITWISE_PAYER_ID"]
    if os.environ.get("SPLITWISE_PARTNER_ID"):
        config["partner_id"] = os.environ["SPLITWISE_PARTNER_ID"]
    if os.environ.get("SPLITWISE_REMAINDER_TO"):
        config["remainder_to"] = os.environ["SPLITWISE_REMAINDER_TO"]

    # IDs may be numbers in a JSON config; the API and the tools use strings.
    # Stray whitespace from copy-paste is never meaningful in any of these.
    for key in ("api_key", "group_id", "payer_id", "partner_id"):
        value = config.get(key)
        config[key] = "" if value is None else str(value).strip()

    # Optional: who owes the leftover cent when a split does not divide evenly
    config["remainder_to"] = str(config.get("remainder_to") or "partner").strip().lower()
    if config["remainder_to"] not in ("partner", "payer"):
        raise ConfigurationError(
            f"Invalid remainder_to: {config['remainder_to']!r}. Use 'partner' (default) or 'payer'"
        )

    # Validate required fields
    required_fields = ["api_key", "group_id", "payer_id", "partner_id"]
    missing_fields = [f for f in required_fields if not config.get(f)]

    if missing_fields:
        raise ConfigurationError(
            f"Missing required configuration fields: {', '.join(missing_fields)}\n\n"
            "Set environment variables:\n"
            "  SPLITWISE_API_KEY=your_api_key\n"
            "  SPLITWISE_GROUP_ID=your_group_id\n"
            "  SPLITWISE_PAYER_ID=your_user_id\n"
            "  SPLITWISE_PARTNER_ID=partner_user_id\n\n"
            "Or create config.json (see config.example.json for template)"
        )

    return config
