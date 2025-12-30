# Splitwise MCP Server

**Status**: ✅ Implemented - Ready for testing
**Version**: 0.1.0
**Created**: December 13, 2025

Model Context Protocol (MCP) server for Splitwise expense management with atomic duplicate prevention.

## Overview

This MCP server provides 6 tools for managing Splitwise expenses with built-in duplicate detection and atomic reservation patterns to prevent race conditions.

**Key Features**:
- ✅ Atomic reservation pattern prevents duplicate expenses
- ✅ Server-validated 50/50 split calculations
- ✅ Comprehensive duplicate detection (description similarity + amount + date)
- ✅ Local SQLite cache for fast duplicate checks
- ✅ Type-safe tool schemas
- ✅ Automatic reservation expiry (5-minute TTL)

## Installation

```bash
cd splitwise-mcp-server
pip install -e .
```

## Configuration

The MCP server reads configuration from `../data/config.json`:

```json
{
  "splitwise": {
    "api_key": "YOUR_API_KEY",
    "group_id": "43404128",
    "vishnu_user_id": "4276888",
    "silas_user_id": "52573204"
  }
}
```

## MCP Tools

### 1. splitwise_check_duplicate

Check if an expense would be a duplicate.

**Input**:
```json
{
  "description": "Amazon - Trash Bags (Dec 12)",
  "amount": 7.72,
  "date": "2025-12-12",
  "group_id": "43404128"
}
```

**Output**:
```json
{
  "is_duplicate": true,
  "reason": "Similar expense found: 'Amazon - Trash Bags' ($7.72) on 2025-12-12",
  "existing_expense_id": "4201299216",
  "similarity_score": 1.0
}
```

### 2. splitwise_reserve_expense

Atomically reserve an expense slot (prevents race conditions).

**Input**:
```json
{
  "description": "Amazon - Trash Bags (Dec 12)",
  "amount": 7.72,
  "date": "2025-12-12",
  "group_id": "43404128"
}
```

**Output**:
```json
{
  "reservation_id": "temp_abc123def456",
  "expires_at": "2025-12-13T23:00:00Z",
  "is_duplicate": false,
  "reason": "Reservation created successfully"
}
```

### 3. splitwise_create_expense

Create expense and confirm reservation.

**Input**:
```json
{
  "reservation_id": "temp_abc123def456",
  "description": "Amazon - Trash Bags (Dec 12)",
  "amount": 7.72,
  "date": "2025-12-12",
  "group_id": "43404128",
  "vishnu_user_id": "4276888",
  "silas_user_id": "52573204",
  "order_id": "114-9098025-6987449"
}
```

**Output**:
```json
{
  "status": "created",
  "expense_id": "4201299216",
  "vishnu_owes": 3.86,
  "silas_owes": 3.86,
  "total": 7.72,
  "url": "https://secure.splitwise.com/#/expenses/4201299216"
}
```

### 4. splitwise_sync_cache

Sync local cache with Splitwise API.

**Input**:
```json
{
  "group_id": "43404128",
  "since_date": "2025-11-14",
  "limit": 100
}
```

**Output**:
```json
{
  "synced_count": 42,
  "last_sync_at": "2025-12-13T22:30:00Z",
  "cache_size": 156
}
```

### 5. splitwise_get_expenses

Query expenses from cache (fast, no API call).

**Input**:
```json
{
  "group_id": "43404128",
  "start_date": "2025-12-01",
  "end_date": "2025-12-13"
}
```

**Output**:
```json
{
  "expenses": [
    {
      "id": "4201299216",
      "description": "Amazon - Trash Bags (Dec 12)",
      "amount": 7.72,
      "date": "2025-12-12",
      "vishnu_owes": 3.86,
      "silas_owes": 3.86
    }
  ],
  "total_count": 14
}
```

### 6. splitwise_delete_expense

Delete expense from Splitwise and cache.

**Input**:
```json
{
  "expense_id": "4201298106",
  "group_id": "43404128"
}
```

**Output**:
```json
{
  "status": "deleted",
  "expense_id": "4201298106"
}
```

## Architecture

```
┌─────────────────────────────────────┐
│      Claude Code Agent              │
│   (Expense Splitter Skill)          │
└─────────────────────────────────────┘
                 │
                 ▼
     ┌───────────────────────┐
     │   MCP Protocol (JSON-RPC)  │
     └───────────────────────┘
                 │
                 ▼
┌─────────────────────────────────────┐
│   Splitwise MCP Server (Python)     │
├─────────────────────────────────────┤
│  • CacheManager (SQLite)            │
│  • SplitwiseClient (API v3.0)       │
│  • Tool Handlers (6 tools)          │
└─────────────────────────────────────┘
                 │
                 ▼
     ┌───────────────────────┐
     │   Splitwise API v3.0   │
     └───────────────────────┘
```

## Database Schema

### splitwise_cache
```sql
CREATE TABLE splitwise_cache (
    expense_id TEXT PRIMARY KEY,
    description TEXT NOT NULL,
    cost REAL NOT NULL,
    date TEXT NOT NULL,
    created_at TEXT NOT NULL,
    group_id TEXT NOT NULL,
    raw_json TEXT,
    synced_at TEXT DEFAULT CURRENT_TIMESTAMP
);
```

### splitwise_reservations
```sql
CREATE TABLE splitwise_reservations (
    reservation_id TEXT PRIMARY KEY,
    description TEXT NOT NULL,
    cost REAL NOT NULL,
    date TEXT NOT NULL,
    group_id TEXT NOT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    expires_at TEXT NOT NULL
);
```

## Atomic Reservation Pattern

The server implements an atomic reservation pattern to prevent duplicate expenses:

1. **Reserve**: `splitwise_reserve_expense` creates a pending reservation with 5-minute TTL
2. **Create**: `splitwise_create_expense` creates the expense in Splitwise
3. **Confirm**: Reservation is converted to a real expense in cache
4. **Rollback**: On error, reservation is automatically cancelled

**Key Feature**: Uses `BEGIN EXCLUSIVE` transaction in SQLite to ensure the check-and-reserve operation is truly atomic, eliminating race conditions even under concurrent access.

## Testing

Run integration tests:

```bash
cd ..
python3 -m pytest tests/test_duplicate_race_conditions.py -v
```

All 10 tests should pass, including:
- ✅ Rapid successive syncs (duplicate detection)
- ✅ Concurrent syncs with 5 threads (only 1 creates)
- ✅ Reservation prevents duplicate during creation
- ✅ Reservation expiry cleanup
- ✅ Workflow order enforcement

## Usage in Claude Code

Add to `.mcp.json`:

```json
{
  "mcpServers": {
    "splitwise": {
      "command": "python3",
      "args": [
        "-m",
        "splitwise_mcp.server"
      ],
      "cwd": "/Users/vishnu/workplace/vishnu-engine/expense-splitter/splitwise-mcp-server/src"
    }
  }
}
```

Then use in skills:

```python
# Reserve expense slot
result = mcp__splitwise__reserve_expense(
    description="Amazon - Groceries",
    amount=25.99,
    date="2025-12-13",
    group_id="43404128"
)

if not result["is_duplicate"]:
    # Create expense
    expense = mcp__splitwise__create_expense(
        reservation_id=result["reservation_id"],
        description="Amazon - Groceries",
        amount=25.99,
        date="2025-12-13",
        group_id="43404128",
        vishnu_user_id="4276888",
        silas_user_id="52573204"
    )

    print(f"Created expense: {expense['url']}")
    print(f"Vishnu owes: ${expense['vishnu_owes']}")
```

## Migration from Scripts

**Before** (script-based):
```python
# sync_splitwise.py
dup_check = cache.check_duplicate(desc, amount, date)
if not dup_check['is_duplicate']:
    expense = client.create_expense(...)
    cache.sync_expenses([expense])  # ← 49-second race window!
```

**After** (MCP-based):
```python
# Via MCP tools
reservation = mcp__splitwise__reserve_expense(...)  # ← Atomic!
if not reservation['is_duplicate']:
    expense = mcp__splitwise__create_expense(
        reservation_id=reservation['reservation_id'],
        ...
    )
```

## Error Handling

All tools return structured errors:

```json
{
  "error": "Reservation temp_abc123 has expired",
  "status": "error",
  "tool": "splitwise_create_expense"
}
```

HTTP-like status codes:
- `400`: Invalid input (missing arguments, validation error)
- `410`: Reservation expired
- `500`: Internal server error
- `502`: Splitwise API error

## Benefits

1. **Prevents Bypasses**: Agent can only call MCP tools (can't create workaround scripts)
2. **Atomic Operations**: Reservation pattern eliminates race conditions
3. **Validated Calculations**: Server performs split math (no hallucinations)
4. **Type Safety**: MCP schemas validate inputs
5. **Better Error Handling**: Structured errors instead of script exceptions

## Next Steps

1. Add MCP server to `.mcp.json` configuration
2. Update Expense Splitter skill to use MCP tools
3. Test end-to-end workflow (scrape → sync)
4. Benchmark performance vs script-based approach

## References

- [Model Context Protocol Specification](https://modelcontextprotocol.io/docs)
- [Python MCP SDK](https://github.com/modelcontextprotocol/python-sdk)
- [Splitwise API v3.0 Documentation](https://dev.splitwise.com/)
- Incident Retros: `../RETRO_DUPLICATE_FAILURES.md`, `../DEEP_RETRO_ALL_FAILURES.md`
