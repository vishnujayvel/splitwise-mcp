# Technology Stack

## Core Technologies

- **Language**: Python 3.10+
- **Protocol**: Model Context Protocol (MCP)
- **Database**: SQLite (local cache)
- **API**: Splitwise REST API

## Dependencies

- `mcp` - Model Context Protocol SDK
- `httpx` - Async HTTP client for Splitwise API
- `sqlite3` - Local caching (stdlib)
- `pydantic` - Data validation (optional)

## Architecture Principles

1. **Atomic Operations** - Reserve-then-create pattern for expense creation
2. **Local-First Caching** - Minimize API calls with SQLite cache
3. **Idempotent Tools** - Safe to retry operations
4. **Clear Error Messages** - Helpful errors for LLM context

## Configuration

- Environment variables for secrets (API keys)
- JSON config file for non-sensitive settings
- No hardcoded credentials

## Testing

- pytest for unit tests
- MCP Inspector for integration testing
- Mock Splitwise API for CI/CD

## Code Style

- Type hints throughout
- Docstrings for public functions
- Black formatting
- isort for imports
