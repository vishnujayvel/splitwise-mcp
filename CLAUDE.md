# Splitwise MCP Server - Open Source Preparation

## Kiro Spec-Driven Development

This project uses Kiro-style spec-driven development. Steering docs are in `.claude/steering/`.

### Workflow Commands

```
/kiro:spec-init "open-source-release"     # Initialize spec
/kiro:spec-requirements open-source-release  # Generate requirements
/kiro:spec-design open-source-release        # Create technical design
/kiro:spec-tasks open-source-release         # Generate implementation tasks
/kiro:spec-impl open-source-release          # Execute tasks with TDD
/kiro:spec-status open-source-release        # Check progress
```

### Quick Start

1. Run `/kiro:spec-init "Prepare Splitwise MCP server for open-source release - sanitize sensitive data, add config management, improve docs, production-ready"`
2. Follow the spec workflow: requirements → design → tasks → implementation

---

## Project Goal

Prepare this Splitwise MCP server for open-source release on GitHub. This is a Model Context Protocol (MCP) server that provides tools for managing Splitwise expenses with atomic duplicate prevention.

## Current State

- **Source**: Extracted from private `vishnu-engine/expense-splitter` project
- **Location**: `/Users/vishnu/workplace/splitwise-mcp/` (standalone repo)
- **Status**: Working code, needs cleanup for open-source
- **License**: Need to add MIT license

## Known Issues (Must Fix)

### 1. Broken Config Path
`src/splitwise_mcp/server.py:294` has hardcoded path assuming old directory structure:
```python
config_path = Path(__file__).parent.parent.parent.parent / "data" / "config.json"
```
**Fix**: Use environment variable `SPLITWISE_CONFIG_PATH` or `./config.json`

### 2. Hardcoded Personal Names
`src/splitwise_mcp/client.py:43-44` uses personal names:
```python
self.vishnu_user_id = config["vishnu_user_id"]
self.silas_user_id = config["silas_user_id"]
```
**Fix**: Rename to `user1_id` / `user2_id` or `payer_id` / `partner_id`

## Key Features (to highlight in open-source release)

1. **Atomic Reservation Pattern** - Prevents duplicate expenses via reservation + confirmation
2. **Duplicate Detection** - Description similarity, amount, and date matching
3. **Local SQLite Cache** - Fast duplicate checks without API calls
4. **Configurable Split Ratios** - Support for custom split percentages (50/50, 75/25, etc.)
5. **Order ID Tracking** - Link expenses to source orders (Amazon, etc.)

## Tasks to Complete

### 1. Remove Sensitive Data
Files to sanitize:
- `README.md` - Remove personal user IDs, group IDs, names (Vishnu, Silas)
- `src/splitwise_mcp/` - Check for hardcoded IDs

Personal data to replace:
- User IDs: `4276888`, `52573204` → `YOUR_USER_ID`, `PARTNER_USER_ID`
- Group ID: `43404128` → `YOUR_GROUP_ID`
- Names: Vishnu, Silas → generic terms like "User 1", "User 2"

### 2. Create Example Config
Create `config.example.json`:
```json
{
  "splitwise": {
    "api_key": "YOUR_SPLITWISE_API_KEY",
    "group_id": "YOUR_GROUP_ID",
    "user1_id": "YOUR_USER_ID",
    "user2_id": "PARTNER_USER_ID"
  }
}
```

### 3. Update Configuration Loading
- Make config path configurable via environment variable
- Support both `config.json` and environment variables for secrets
- Add validation for required config fields

### 4. Add License
Create `LICENSE` file with MIT license.

### 5. Improve Documentation
Update README.md with:
- [ ] Clear installation instructions
- [ ] Configuration guide (API key setup, user IDs)
- [ ] Usage examples with generic data
- [ ] MCP tool documentation (all 7 tools)
- [ ] Contributing guidelines
- [ ] Troubleshooting section

### 6. API/Tool Documentation
Document each MCP tool:
1. `splitwise_check_duplicate` - Check for duplicate expenses
2. `splitwise_reserve_expense` - Atomically reserve expense slot
3. `splitwise_create_expense` - Create expense with reservation
4. `splitwise_sync_cache` - Sync local cache with Splitwise API
5. `splitwise_get_expenses` - Query cached expenses
6. `splitwise_delete_expense` - Delete expense
7. `splitwise_find_by_order_id` - Find expense by order ID

### 7. Production Readiness
- [ ] Add proper error handling
- [ ] Add logging configuration
- [ ] Add tests for all tools
- [ ] Add CI/CD workflow (.github/workflows/)
- [ ] Add type hints throughout
- [ ] Add pyproject.toml metadata (author, repo URL, keywords)

### 8. Create GitHub Repo
```bash
gh repo create splitwise-mcp --public --description "MCP server for Splitwise with atomic duplicate prevention"
git remote add origin https://github.com/vishnujayvel/splitwise-mcp.git
git push -u origin main
```

## File Structure (Target)

```
splitwise-mcp/
├── .github/
│   └── workflows/
│       └── ci.yml
├── src/
│   └── splitwise_mcp/
│       ├── __init__.py
│       ├── server.py
│       ├── cache.py
│       └── tools.py
├── tests/
│   └── test_*.py
├── .gitignore
├── config.example.json
├── LICENSE
├── README.md
├── pyproject.toml
└── CLAUDE.md
```

## Commands Reference

```bash
# Install in development mode
pip install -e .

# Run tests
pytest

# Start MCP server (for testing)
python -m splitwise_mcp.server

# Test with MCP Inspector
npx @modelcontextprotocol/inspector python -m splitwise_mcp.server
```

## Notes

- Original code is in `vishnu-engine/expense-splitter/splitwise-mcp-server/`
- This is a fresh repo extraction - no git history from original
- Focus on making it useful for anyone splitting expenses with a partner/roommate
