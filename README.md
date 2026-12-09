# Splitwise MCP Server

[![CI](https://github.com/vishnujayvel/splitwise-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/vishnujayvel/splitwise-mcp/actions/workflows/ci.yml)

A [Model Context Protocol](https://modelcontextprotocol.io) server that lets Claude (or any MCP client) add, find and delete shared expenses in one Splitwise group, without creating duplicates.

It is built for two people who split costs: one person pays, the other owes their share. Every expense goes through a reserve-then-create step backed by a local SQLite cache, so asking Claude to log the same Amazon order twice, or two runs racing each other, never produces two expenses.

## Features

- **No duplicates.** An expense is reserved before it is created. Order IDs (Amazon, Instacart, anything) are the primary key; fuzzy matching on description, amount and date catches the rest.
- **Exact cents.** Owed shares always add up to the total. The odd cent goes to the partner by default, or to the payer if you prefer.
- **Any split.** Percentages (`50/50`, `75/25`, `100/0`) or exact dollars (`payer:6.00,partner:4.00`).
- **Batch import.** Up to 100 expenses per call, with a dry run that sends nothing.
- **Fast lookups.** Queries hit the local cache. Syncing is incremental, so expenses entered late or with an old date are still picked up, and deletions made in the app are applied.
- **Balance check.** Each sync also reports Splitwise's own balance between the two of you.

## Contents

1. [Install](#install)
2. [Get your Splitwise API key and IDs](#get-your-splitwise-api-key-and-ids)
3. [Configure](#configure)
4. [Use with Claude Desktop](#use-with-claude-desktop)
5. [Use with Claude Code](#use-with-claude-code)
6. [Tool reference](#tool-reference)
7. [Limitations](#limitations)
8. [Troubleshooting](#troubleshooting)
9. [Development](#development)

## Install

You need Python 3.10 or newer.

The package will be published to PyPI as `mcp-splitwise`. Until the first release is out, install it from GitHub. The simplest way is [uv](https://docs.astral.sh/uv/), which runs the server without a manual install:

```bash
uvx --from git+https://github.com/vishnujayvel/splitwise-mcp splitwise-mcp
```

Or install it with pip, which gives you a `splitwise-mcp` command:

```bash
pip install git+https://github.com/vishnujayvel/splitwise-mcp
```

Or from a clone, for development:

```bash
git clone https://github.com/vishnujayvel/splitwise-mcp.git
cd splitwise-mcp
pip install -e ".[dev]"
```

Running `splitwise-mcp` (or `python -m splitwise_mcp`) with no configuration exits with a message listing what is missing. That is expected: the next two sections fill it in.

## Get your Splitwise API key and IDs

You need four values: an API key, the group ID, your user ID (the payer) and the other person's user ID (the partner).

### API key

1. Sign in to Splitwise and open <https://secure.splitwise.com/apps>.
2. Click **Register your application**. The name, description and homepage URL can be anything (for example "My Claude MCP" and your GitHub URL).
3. On the app's page, under **API keys**, click **Create API key** and copy it.

The key acts as your Splitwise account, with full access. Treat it like a password: keep it in an environment variable or a config file outside any git repository, and never paste it into an issue, a chat or a commit. If it leaks, delete it on the same page and create a new one.

The examples below read it from an environment variable:

```bash
export SPLITWISE_API_KEY="paste-your-key-here"
```

### Your user ID

```bash
curl -s -H "Authorization: Bearer $SPLITWISE_API_KEY" \
  https://secure.splitwise.com/api/v3.0/get_current_user
```

Your user ID is `user.id` in the response.

### Group ID and partner ID

```bash
curl -s -H "Authorization: Bearer $SPLITWISE_API_KEY" \
  https://secure.splitwise.com/api/v3.0/get_groups
```

Find your shared group in `groups[]`: its `id` is the group ID, and the other person's `id` in that group's `members[]` is the partner ID. With [jq](https://jqlang.org) installed, this prints a short list:

```bash
curl -s -H "Authorization: Bearer $SPLITWISE_API_KEY" \
  https://secure.splitwise.com/api/v3.0/get_groups \
  | jq '.groups[] | {group: .name, group_id: .id, members: [.members[] | {id, first_name}]}'
```

The group ID is also the number in the group's URL on the Splitwise website.

## Configure

Settings come from environment variables, a JSON file, or both. Environment variables win.

| Environment variable | JSON key | Required | Meaning |
|---|---|---|---|
| `SPLITWISE_API_KEY` | `api_key` | yes | Your API key |
| `SPLITWISE_GROUP_ID` | `group_id` | yes | The shared group |
| `SPLITWISE_PAYER_ID` | `payer_id` | yes | Your user ID; you pay each expense up front |
| `SPLITWISE_PARTNER_ID` | `partner_id` | yes | The other person's user ID |
| `SPLITWISE_REMAINDER_TO` | `remainder_to` | no | Who owes the odd cent: `partner` (default) or `payer` |
| `SPLITWISE_CONFIG_PATH` | | no | Path to the JSON file (default `./config.json`) |
| `SPLITWISE_CACHE_PATH` | | no | Path to the SQLite cache (default `~/.splitwise-mcp/splitwise_cache.db`) |
| `LOG_LEVEL` | | no | `DEBUG`, `INFO` (default), `WARNING` or `ERROR`; logs go to stderr |

A JSON file looks like [`config.example.json`](config.example.json):

```json
{
  "splitwise": {
    "api_key": "YOUR_SPLITWISE_API_KEY",
    "group_id": "YOUR_GROUP_ID",
    "payer_id": "YOUR_USER_ID",
    "partner_id": "PARTNER_USER_ID",
    "remainder_to": "partner"
  }
}
```

`config.json` is in `.gitignore`. IDs may be written as strings or numbers.

**Rounding.** A percentage split rounds the other person's share down and the `remainder_to` person owes the rest, so the shares always add up to the cost. For $5.49 at 50/50 the payer owes $2.74 and the partner owes $2.75.

**Cache location.** The cache defaults to your home directory so it works whatever folder the MCP client starts the server in. If an older install left `splitwise_cache.db` in the working directory, that file keeps being used.

## Use with Claude Desktop

Open **Settings → Developer → Edit Config** in Claude Desktop, or edit the file directly:

- macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
- Windows: `%APPDATA%\Claude\claude_desktop_config.json`

Add the server under `mcpServers`:

```json
{
  "mcpServers": {
    "splitwise": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/vishnujayvel/splitwise-mcp", "splitwise-mcp"],
      "env": {
        "SPLITWISE_API_KEY": "YOUR_SPLITWISE_API_KEY",
        "SPLITWISE_GROUP_ID": "YOUR_GROUP_ID",
        "SPLITWISE_PAYER_ID": "YOUR_USER_ID",
        "SPLITWISE_PARTNER_ID": "PARTNER_USER_ID"
      }
    }
  }
}
```

If you installed with pip instead, use `"command": "splitwise-mcp"` and `"args": []`.

Restart Claude Desktop completely. The Splitwise tools then appear in the tools menu of a new chat. Claude Desktop does not use your shell's `PATH`, so if it reports that `uvx` or `splitwise-mcp` cannot be found, put the full path in `command` (find it with `which uvx` or `which splitwise-mcp`). Server logs are in `~/Library/Logs/Claude/mcp-server-splitwise.log` on macOS and `%APPDATA%\Claude\logs\` on Windows.

## Use with Claude Code

Add it with one command. `--scope user` makes it available in every project; leave it out to add it to the current project only.

```bash
claude mcp add splitwise --scope user \
  -e SPLITWISE_API_KEY="$SPLITWISE_API_KEY" \
  -e SPLITWISE_GROUP_ID=YOUR_GROUP_ID \
  -e SPLITWISE_PAYER_ID=YOUR_USER_ID \
  -e SPLITWISE_PARTNER_ID=PARTNER_USER_ID \
  -- uvx --from git+https://github.com/vishnujayvel/splitwise-mcp splitwise-mcp
```

Check it with `claude mcp list`, or `/mcp` inside a session.

To share the setup with a team through a project's `.mcp.json`, reference environment variables instead of writing the key into the file:

```json
{
  "mcpServers": {
    "splitwise": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/vishnujayvel/splitwise-mcp", "splitwise-mcp"],
      "env": {
        "SPLITWISE_API_KEY": "${SPLITWISE_API_KEY}",
        "SPLITWISE_GROUP_ID": "${SPLITWISE_GROUP_ID}",
        "SPLITWISE_PAYER_ID": "${SPLITWISE_PAYER_ID}",
        "SPLITWISE_PARTNER_ID": "${SPLITWISE_PARTNER_ID}"
      }
    }
  }
}
```

Any other MCP client works the same way: run `splitwise-mcp` over stdio with the four variables set.

## Tool reference

Every tool returns JSON as text. On failure the result is `{"error": "...", "status": "error"}` rather than an exception.

| Tool | What it does | Calls Splitwise? |
|---|---|---|
| [`splitwise_sync_cache`](#splitwise_sync_cache) | Pull new, changed and deleted expenses into the cache; report the balance | yes |
| [`splitwise_find_by_order_id`](#splitwise_find_by_order_id) | Look up an expense by order ID | no |
| [`splitwise_check_duplicate`](#splitwise_check_duplicate) | Would this expense be a duplicate? | no |
| [`splitwise_reserve_expense`](#splitwise_reserve_expense) | Hold a slot for an expense for 5 minutes | no |
| [`splitwise_create_expense`](#splitwise_create_expense) | Create a reserved expense | yes |
| [`splitwise_push_batch`](#splitwise_push_batch) | Reserve and create up to 100 expenses | yes (not in dry run) |
| [`splitwise_create_comment`](#splitwise_create_comment) | Comment on an expense | yes |
| [`splitwise_get_expenses`](#splitwise_get_expenses) | List cached expenses in a date range | no |
| [`splitwise_delete_expense`](#splitwise_delete_expense) | Delete an expense | yes |

The usual flow is: sync the cache, then reserve and create (or push a batch). Duplicate checks only know about what is in the cache, so sync first in a new session.

Several tools take a `group_id` argument for compatibility; the server always uses the group from its configuration.

### splitwise_sync_cache

Syncs by when an expense was created or changed in Splitwise (`updated_after`), not by its date, so an expense entered today for last month is still picked up. Deleted expenses are removed from the cache. Results are paged, so large groups sync completely.

The first sync fetches everything. Later syncs are incremental from the stored `last_sync`.

```json
{"group_id": "YOUR_GROUP_ID"}
```

Optional arguments:

- `full: true` refetches everything.
- `updated_after` (ISO-8601 UTC, e.g. `2026-01-31T12:00:00Z`) or `since_date` (`YYYY-MM-DD`, read as midnight UTC) syncs an explicit window.
- `limit` caps how many expenses are fetched.

An explicit window or a `limit` never moves the stored `last_sync`.

```json
{
  "synced_count": 15,
  "mode": "incremental",
  "updated_after": "2026-01-30T11:59:00Z",
  "last_sync": "2026-01-31T12:04:00Z",
  "previous_last_sync": "2026-01-30T11:59:00Z",
  "last_sync_at": "2026-01-31T12:04:00Z",
  "last_successful_sync": "2026-01-31T12:05:00Z",
  "cache_size": 42,
  "partner_balance": "123.45",
  "partner_balance_at": "2026-01-31T12:05:01Z",
  "balance_error": null
}
```

- `mode` is `full`, `incremental` or `window`.
- `last_sync` is the watermark for the next incremental sync. It is the start of this sync minus one minute, to allow for clock skew. `last_sync_at` is the same value, kept for compatibility.
- `last_successful_sync` is when the last complete sync really started. Use it to judge how fresh the cache is.
- `partner_balance` is Splitwise's own balance between the two of you, in USD. A positive value means the partner owes the payer; a negative value means the payer owes the partner. If it cannot be fetched, the sync still succeeds and `balance_error` says why.

### splitwise_find_by_order_id

The most reliable duplicate check. Order IDs are stored in the expense's notes as `Order #<id>`.

```json
{"order_id": "113-6001239-5817844"}
```

```json
{
  "found": true,
  "expense": {
    "expense_id": "987654321",
    "description": "Amazon - Electronics",
    "cost": 49.99,
    "date": "2026-01-30T00:00:00Z",
    "order_id": "113-6001239-5817844",
    "group_id": "777"
  }
}
```

When nothing matches: `{"found": false, "expense": null}`.

### splitwise_check_duplicate

Looks for a cached expense or pending reservation within 7 days, within $1.00, and with a description that is more than 70% similar (by shared words).

```json
{
  "description": "Amazon - Electronics",
  "amount": 49.99,
  "date": "2026-01-30",
  "group_id": "YOUR_GROUP_ID",
  "order_id": "113-6001239-5817844"
}
```

`order_id` is optional. If both the new entry and a similar existing one have order IDs and the IDs differ, they are treated as different expenses.

```json
{
  "is_duplicate": false,
  "reason": "No duplicate found",
  "existing_expense_id": null,
  "similarity_score": 0.0
}
```

### splitwise_reserve_expense

Holds a slot for 5 minutes. It refuses if the order ID is already in the cache, already has a pending reservation, or if `splitwise_check_duplicate` would flag the expense.

```json
{
  "description": "Amazon - Electronics",
  "amount": 49.99,
  "date": "2026-01-30",
  "group_id": "YOUR_GROUP_ID",
  "order_id": "113-6001239-5817844"
}
```

```json
{
  "reservation_id": "temp_abc123def456",
  "expires_at": "2026-01-30T12:05:00",
  "is_duplicate": false,
  "reason": "Reservation created successfully",
  "existing_expense_id": null
}
```

When it refuses, `reservation_id` is `null`, `is_duplicate` is `true`, and `reason` (and `existing_expense_id` when known) say why.

### splitwise_create_expense

Creates the expense in Splitwise with the payer paying the full amount, then moves it from the reservation into the cache.

```json
{
  "reservation_id": "temp_abc123def456",
  "description": "Amazon - Electronics",
  "amount": 49.99,
  "date": "2026-01-30",
  "group_id": "YOUR_GROUP_ID",
  "payer_id": "YOUR_USER_ID",
  "partner_id": "PARTNER_USER_ID",
  "order_id": "113-6001239-5817844",
  "split_ratio": "50/50",
  "category_id": 18
}
```

- `payer_id` and `partner_id` must match the configuration. They are checked so Claude cannot quietly swap who owes whom.
- `split_ratio` is either `"X/Y"` (whole percentages for payer and partner, adding up to 100) or `"payer:X,partner:Y"` (dollar amounts that add up to `amount` within one cent). The default is `"50/50"`.
- `category_id` is optional: a numeric Splitwise category ID.
- `order_id` is optional but recommended. It is written to the notes as `Order #<id>`.

```json
{
  "status": "created",
  "expense_id": "987654321",
  "payer_owes": 24.99,
  "partner_owes": 25.0,
  "total": 49.99,
  "url": "https://secure.splitwise.com/#/expenses/987654321"
}
```

What can go wrong:

- **Invalid split, wrong IDs, or Splitwise rejects the expense:** the result is an error, the reservation is released, and nothing was created.
- **The reservation expired or does not exist:** the expense is still created. The status is `created_but_not_cached` with a `warning`; run `splitwise_sync_cache`.
- **Network timeout:** Splitwise may or may not have created the expense. The result has `"outcome": "unknown"` and the reservation is kept until it expires, so an immediate retry is refused instead of creating a second copy. Run `splitwise_sync_cache` and `splitwise_find_by_order_id` before trying again.

### splitwise_push_batch

Creates up to 100 expenses in one call. Each row goes through the same reserve, create and (optional) comment steps as the single-expense tools. A failing row never stops the batch.

```json
{
  "expenses": [
    {
      "order_id": "113-6001239-5817844",
      "source": "amazon",
      "title": "Amazon - Electronics",
      "cost": 49.99,
      "date": "2026-01-30",
      "split_ratio": "50/50",
      "comment": "Imported from order history",
      "category": 18
    }
  ],
  "dry_run": false
}
```

`order_id`, `title`, `cost` and `date` are required. `split_ratio` defaults to `"50/50"`. `source` is free text echoed back in the results. `category` is used only when it is a numeric category ID.

With `"dry_run": true`, nothing is sent to Splitwise and nothing is reserved: rows are validated and checked against the cache, and reported as `dry_run` (would be created), `duplicate` or `error`.

```json
{
  "results": [
    {
      "order_id": "113-6001239-5817844",
      "source": "amazon",
      "status": "created",
      "expense_id": 987654321,
      "owed": {"payer": 24.99, "partner": 25.0},
      "error": null
    }
  ],
  "summary": {"created": 1, "duplicate": 0, "error": 0}
}
```

`status` is `created`, `duplicate` (`expense_id` is the existing expense when known), `error`, or `dry_run`. If the expense was created but its comment failed, the status stays `created` and `error` describes the comment failure. In a dry run the summary also has a `dry_run` count. More than 100 rows is rejected as a whole.

### splitwise_create_comment

```json
{"expense_id": "987654321", "content": "Receipt is in the shared folder"}
```

```json
{"status": "created", "comment_id": "4242", "content": "Receipt is in the shared folder"}
```

### splitwise_get_expenses

Lists cached expenses dated in a range, newest first. It makes no API call, so sync first if you need the latest data.

```json
{"group_id": "YOUR_GROUP_ID", "start_date": "2026-01-01", "end_date": "2026-01-31"}
```

`end_date` defaults to today.

```json
{
  "expenses": [
    {
      "id": "987654321",
      "description": "Amazon - Electronics",
      "amount": 49.99,
      "date": "2026-01-30T00:00:00Z",
      "payer_owes": 24.99,
      "partner_owes": 25.0
    }
  ],
  "total_count": 1
}
```

`payer_owes` and `partner_owes` are the shares Splitwise stored. If those are missing (for example, a third person is on the expense), a 50/50 split is shown instead.

### splitwise_delete_expense

Deletes the expense in Splitwise, then removes it from the cache. If Splitwise refuses, the cache is left alone.

```json
{"expense_id": "987654321", "group_id": "YOUR_GROUP_ID"}
```

```json
{"status": "deleted", "expense_id": "987654321"}
```

## Limitations

- **Two people, one group.** Every expense is between the configured payer and partner in the configured group. Groups with more members work for syncing and the balance, but expenses are only ever split between those two. The `group_id` tool argument does not switch groups.
- **The payer always pays.** Each expense records the configured payer as having paid the full amount. Enter expenses the partner paid in the Splitwise app.
- **Currency.** New expenses use your Splitwise account's default currency. The balance in `splitwise_sync_cache` is reported in USD only.
- **No editing, payments or receipts.** To change an expense, delete it and create it again. Settle up and attach receipts in the Splitwise app.
- **Categories by ID only.** Category names are not looked up.
- **Duplicate checks are local.** They see only what is in this machine's cache plus pending reservations. Two machines with separate caches can each create the same expense unless both sync first; order IDs make that much less likely.
- **Reservations last 5 minutes.**
- **Personal API key.** The server authenticates as one Splitwise user with that user's full access. There is no OAuth flow.

## Troubleshooting

**"Missing required configuration fields"** — set the four required values (see [Configure](#configure)). In Claude Desktop they must be in the `env` block, because it does not read your shell profile.

**"Splitwise API error 401"** — the API key is wrong or was deleted. Create a new one at <https://secure.splitwise.com/apps>.

**"payer_id mismatch" or "partner_id mismatch"** — the IDs in the tool call differ from the configuration. Ask Claude to use the configured IDs, or fix the configuration.

**"Reservation … has expired"** — more than 5 minutes passed between reserve and create. Reserve again.

**A duplicate was not caught** — run `splitwise_sync_cache` first, and include an `order_id` whenever the expense has one. Fuzzy matching only looks 7 days either side of the date.

**"unable to open database file"** — the cache directory is not writable. Set `SPLITWISE_CACHE_PATH` to a writable location.

## Development

```bash
git clone https://github.com/vishnujayvel/splitwise-mcp.git
cd splitwise-mcp
pip install -e ".[dev]"

pytest                         # all tests; no network or API key needed
pytest --cov=splitwise_mcp     # with coverage
ruff check src tests           # lint

python -m splitwise_mcp        # run the server over stdio
npx @modelcontextprotocol/inspector python -m splitwise_mcp   # try tools in a browser UI
```

The tests never call the real Splitwise API. `tests/fake_splitwise.py` is an in-memory fake of the endpoints the server uses, including Splitwise's habit of answering 200 OK for requests it rejected. `tests/test_mcp_tools.py` drives every tool through the MCP server, and `tests/test_release.py` starts the real server process and talks to it over stdio.

CI runs the tests on Python 3.10 to 3.13, plus ruff, mypy, a package build and an install check.

## License

MIT. See [LICENSE](LICENSE).
