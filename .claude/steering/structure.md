# Project Structure

## Directory Layout

```
splitwise-mcp/
├── .github/
│   └── workflows/
│       └── ci.yml              # GitHub Actions CI
├── .claude/
│   ├── specs/                  # Feature specifications
│   │   └── open-source-release/
│   └── steering/               # Project guidance
│       ├── product.md
│       ├── tech.md
│       └── structure.md
├── src/
│   └── splitwise_mcp/
│       ├── __init__.py         # Package init, version
│       ├── server.py           # MCP server entry point
│       ├── tools.py            # Tool definitions
│       ├── cache.py            # SQLite caching layer
│       └── client.py           # Splitwise API client
├── tests/
│   ├── __init__.py
│   ├── test_tools.py
│   ├── test_cache.py
│   └── conftest.py             # Pytest fixtures
├── .gitignore
├── config.example.json         # Example configuration
├── CLAUDE.md                   # Claude Code context
├── LICENSE                     # MIT License
├── README.md                   # Documentation
└── pyproject.toml              # Package metadata
```

## Key Files

| File | Purpose |
|------|---------|
| `src/splitwise_mcp/server.py` | MCP server, tool registration |
| `src/splitwise_mcp/tools.py` | Tool implementations |
| `src/splitwise_mcp/cache.py` | SQLite cache for duplicate detection |
| `src/splitwise_mcp/client.py` | Splitwise API wrapper |
| `config.example.json` | Template for user configuration |

## Naming Conventions

- **Files**: snake_case (e.g., `splitwise_mcp`)
- **Classes**: PascalCase (e.g., `SplitwiseClient`)
- **Functions**: snake_case (e.g., `check_duplicate`)
- **Constants**: UPPER_SNAKE_CASE (e.g., `DEFAULT_CACHE_TTL`)

## Import Order

1. Standard library
2. Third-party packages
3. Local modules
