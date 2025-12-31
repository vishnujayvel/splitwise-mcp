# Technical Design: Open Source Release

## Overview

**Purpose**: This feature prepares the Splitwise MCP Server for public release on GitHub by sanitizing personal data, implementing flexible configuration management, adding proper licensing, comprehensive documentation, and CI/CD automation.

**Users**: Open-source developers who want to manage shared expenses with roommates/partners using Claude Code or other MCP-compatible AI assistants.

**Impact**: Transforms an internal working tool into a production-ready, publicly distributable package. Changes personal variable names to generic identifiers, adds environment variable configuration support, and creates all necessary artifacts for open-source distribution.

### Goals
- Remove all personal identifiers from codebase (user IDs, names, paths)
- Implement flexible configuration loading (env vars, config files)
- Create comprehensive documentation for new users
- Add MIT license and CI/CD automation
- Ensure package installs and runs correctly

### Non-Goals
- Adding new MCP tools or features
- Changing the core duplicate detection algorithm
- Modifying the SQLite cache schema
- Publishing to PyPI (future consideration)

## Architecture

### Existing Architecture Analysis

The Splitwise MCP Server has a well-established architecture that will be preserved:

```mermaid
graph TB
    subgraph "MCP Client"
        CC[Claude Code]
    end

    subgraph "Splitwise MCP Server"
        S[server.py] --> T[tools.py]
        S --> C[client.py]
        T --> CM[cache.py]
        T --> C
        CM --> DB[(SQLite)]
    end

    C --> API[Splitwise API]

    CC <--> S
```

**Existing patterns preserved**:
- MCP server entry point in `server.py`
- Tool handlers in `tools.py`
- API client in `client.py`
- SQLite cache manager in `cache.py`

**Changes required**:
- Configuration loading in `server.py` (new `load_config()` function)
- Variable renaming across all modules
- New files: LICENSE, config.example.json, .github/workflows/ci.yml, README.md rewrite

### Technology Alignment

This design aligns with the existing technology stack:
- **Language**: Python 3.10+ (unchanged)
- **Protocol**: MCP SDK (unchanged)
- **Database**: SQLite (unchanged)
- **No new dependencies**: Configuration uses stdlib only (os, json, pathlib)

### Key Design Decisions

**Decision 1: Variable Naming Convention**
- **Context**: Personal names (vishnu, silas) must be removed for open-source release
- **Selected Approach**: Use `payer_id` and `partner_id` as generic identifiers
- **Rationale**: These terms are domain-appropriate (expense splitting context), clearly indicate roles, and are not tied to any specific names
- **Trade-offs**: Existing users of the internal tool will need to update their config files

**Decision 2: Configuration Loading Priority**
- **Context**: Need flexible configuration for different deployment scenarios
- **Selected Approach**: Priority order: (1) Environment variables, (2) SPLITWISE_CONFIG_PATH file, (3) ./config.json
- **Rationale**: Environment variables are standard for secrets in production; file path override supports custom deployments; local config.json enables simple development
- **Trade-offs**: More complex config loading code, but provides flexibility

**Decision 3: Minimal Code Changes**
- **Context**: The server already works correctly
- **Selected Approach**: Only change what's necessary for open-source release (renaming, config loading)
- **Rationale**: Reduces risk of introducing bugs, maintains proven functionality
- **Trade-offs**: Some code patterns could be improved but are left as-is

## Components and Interfaces

### Configuration Module

#### ConfigurationError (New Exception)

**Responsibility**: Provide clear error messages when configuration is invalid or missing.

```python
class ConfigurationError(Exception):
    """Raised when required configuration is missing or invalid."""
    pass
```

#### load_config() Function (New)

**Responsibility**: Load and validate configuration from multiple sources.

**Location**: `src/splitwise_mcp/server.py`

```python
def load_config() -> dict:
    """
    Load configuration from environment variables or config file.

    Priority:
    1. Environment variables (SPLITWISE_API_KEY, SPLITWISE_GROUP_ID, etc.)
    2. Config file at SPLITWISE_CONFIG_PATH
    3. Config file at ./config.json

    Returns:
        dict: Configuration with keys: api_key, group_id, payer_id, partner_id

    Raises:
        ConfigurationError: If required configuration is missing
    """
```

**Contract**:
- **Preconditions**: None (function handles missing config gracefully)
- **Postconditions**: Returns valid config dict or raises ConfigurationError
- **Required fields**: api_key, group_id, payer_id, partner_id

### Modified Components

#### SplitwiseClient (client.py)

**Changes**:
- Rename `vishnu_user_id` → `payer_id`
- Rename `silas_user_id` → `partner_id`
- Update all comments to use generic terms
- Rename internal variables: `vishnu_owed` → `payer_owed`, `silas_owed` → `partner_owed`

**Interface Change**:
```python
# Before
self.vishnu_user_id = config["vishnu_user_id"]
self.silas_user_id = config["silas_user_id"]

# After
self.payer_id = config["payer_id"]
self.partner_id = config["partner_id"]
```

#### Tool Schemas (server.py)

**Changes**:
- Rename `vishnu_user_id` → `payer_id` in create_expense schema
- Rename `silas_user_id` → `partner_id` in create_expense schema
- Update descriptions to use generic terms

**Schema Change**:
```python
# Before
"vishnu_user_id": {"type": "string", "description": "Vishnu's Splitwise user ID"}
"silas_user_id": {"type": "string", "description": "Silas's Splitwise user ID"}

# After
"payer_id": {"type": "string", "description": "Primary payer's Splitwise user ID"}
"partner_id": {"type": "string", "description": "Partner's Splitwise user ID"}
```

#### Tool Handlers (tools.py)

**Changes**:
- Rename all `vishnu_*` variables to `payer_*`
- Rename all `silas_*` variables to `partner_*`
- Update response field names: `vishnu_owes` → `payer_owes`, `silas_owes` → `partner_owes`

**Response Change**:
```python
# Before
{"vishnu_owes": 3.86, "silas_owes": 3.86}

# After
{"payer_owes": 3.86, "partner_owes": 3.86}
```

### New Files

#### config.example.json

**Purpose**: Template configuration file with placeholder values.

```json
{
  "splitwise": {
    "api_key": "YOUR_SPLITWISE_API_KEY",
    "group_id": "YOUR_GROUP_ID",
    "payer_id": "YOUR_USER_ID",
    "partner_id": "PARTNER_USER_ID"
  }
}
```

#### LICENSE

**Purpose**: MIT License file for open-source distribution.

#### .github/workflows/ci.yml

**Purpose**: GitHub Actions workflow for automated testing.

```yaml
name: CI
on: [push, pull_request]
jobs:
  test:
    runs-on: ubuntu-latest
    strategy:
      matrix:
        python-version: ['3.10', '3.11', '3.12']
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
      - run: pip install -e .[dev]
      - run: pytest
```

## Data Models

No changes to the SQLite schema. The cache tables remain:

- `splitwise_cache`: Stores synced expenses
- `splitwise_reservations`: Stores pending expense reservations

The only data model change is in the API response format where field names change from personal names to generic names.

## Requirements Traceability

| Req | Summary | Components | Files |
|-----|---------|------------|-------|
| 1.1-1.5 | Personal data sanitization | SplitwiseClient, tools, server | client.py, tools.py, server.py, README.md |
| 2.1-2.5 | Configuration management | load_config() | server.py, config.example.json |
| 3.1-3.6 | Documentation | README | README.md |
| 4.1-4.2 | Licensing | LICENSE file | LICENSE |
| 5.1-5.5 | CI/CD | GitHub Actions | .github/workflows/ci.yml, pyproject.toml |
| 6.1-6.3 | Code quality | ConfigurationError, logging | server.py |
| 7.1-7.3 | Package structure | Package config | pyproject.toml, .gitignore |

## Error Handling

### Configuration Errors

**Strategy**: Fail fast with clear, actionable error messages.

```python
class ConfigurationError(Exception):
    """Raised when required configuration is missing or invalid."""
    pass

# Example error message
raise ConfigurationError(
    "Missing required configuration. Set environment variables:\n"
    "  SPLITWISE_API_KEY=your_api_key\n"
    "  SPLITWISE_GROUP_ID=your_group_id\n"
    "  SPLITWISE_PAYER_ID=your_user_id\n"
    "  SPLITWISE_PARTNER_ID=partner_user_id\n"
    "Or create config.json (see config.example.json)"
)
```

### Logging

**Strategy**: Support configurable log levels via LOG_LEVEL environment variable.

```python
log_level = os.environ.get("LOG_LEVEL", "INFO")
logging.basicConfig(level=getattr(logging, log_level.upper(), logging.INFO))
```

## Testing Strategy

### Unit Tests
- `test_load_config_from_env`: Verify environment variable loading
- `test_load_config_from_file`: Verify config file loading
- `test_load_config_priority`: Verify env vars override file
- `test_load_config_missing`: Verify ConfigurationError raised
- `test_calculate_split`: Verify payer/partner split calculation

### Integration Tests
- `test_server_startup`: Verify server initializes with valid config
- `test_create_expense_flow`: Verify reserve → create workflow with new field names
- `test_duplicate_detection`: Verify existing duplicate detection still works

### CI/CD Tests
- Multi-Python version testing (3.10, 3.11, 3.12)
- Dependency installation verification
- pytest discovery and execution

## File Change Summary

| File | Action | Changes |
|------|--------|---------|
| `src/splitwise_mcp/server.py` | Modify | Add load_config(), ConfigurationError, rename fields in schemas |
| `src/splitwise_mcp/client.py` | Modify | Rename vishnu→payer, silas→partner throughout |
| `src/splitwise_mcp/tools.py` | Modify | Rename vishnu→payer, silas→partner in all handlers |
| `tests/test_soft_delete.py` | Modify | Update test fixtures with new field names |
| `README.md` | Rewrite | Complete rewrite for public audience |
| `pyproject.toml` | Modify | Add author, repository, keywords, classifiers |
| `config.example.json` | Create | Template configuration file |
| `LICENSE` | Create | MIT license |
| `.github/workflows/ci.yml` | Create | GitHub Actions CI workflow |
| `CLAUDE.md` | Modify | Remove personal paths and references |
