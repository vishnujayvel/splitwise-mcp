# Requirements Document

## Introduction

This specification defines the requirements for preparing the Splitwise MCP Server for open-source release on GitHub. The server provides Model Context Protocol (MCP) tools for Splitwise expense management with atomic duplicate prevention. The goal is to transform a working internal tool into a production-ready, publicly distributable package that any developer can use to manage shared expenses with partners/roommates.

## Requirements

### Requirement 1: Personal Data Sanitization

**Objective:** As a maintainer, I want all personal identifiers removed from the codebase, so that the repository can be safely published without exposing private information.

#### Acceptance Criteria

1. WHEN the codebase contains variable names `vishnu_user_id` or `silas_user_id` THEN the Splitwise MCP Server SHALL rename these to generic identifiers `payer_id` and `partner_id` throughout all source files.

2. WHEN MCP tool schemas contain personal name references (e.g., "Vishnu's Splitwise user ID") THEN the Splitwise MCP Server SHALL replace these with generic descriptions (e.g., "Primary payer's Splitwise user ID").

3. WHEN documentation or code comments reference personal names (Vishnu, Silas) THEN the Splitwise MCP Server SHALL replace these with generic terms ("User 1", "User 2", "payer", "partner").

4. WHEN the README contains hardcoded user IDs (4276888, 52573204) or group IDs (43404128) THEN the Splitwise MCP Server SHALL replace these with placeholder values (YOUR_USER_ID, PARTNER_USER_ID, YOUR_GROUP_ID).

5. WHEN source files contain paths referencing the original repository location (vishnu-engine/expense-splitter) THEN the Splitwise MCP Server SHALL remove or replace these references.

### Requirement 2: Configuration Management

**Objective:** As a developer using this server, I want flexible configuration options, so that I can easily set up the server in different environments without modifying source code.

#### Acceptance Criteria

1. WHEN the server starts THEN the Splitwise MCP Server SHALL load configuration from the following sources in priority order: (1) environment variables, (2) config file path specified by SPLITWISE_CONFIG_PATH environment variable, (3) ./config.json in current directory.

2. WHEN environment variables SPLITWISE_API_KEY, SPLITWISE_GROUP_ID, SPLITWISE_PAYER_ID, and SPLITWISE_PARTNER_ID are set THEN the Splitwise MCP Server SHALL use these values instead of config file values.

3. WHEN no configuration source provides required values (api_key, group_id, payer_id, partner_id) THEN the Splitwise MCP Server SHALL fail with a clear error message listing missing configuration.

4. WHEN the server loads configuration THEN the Splitwise MCP Server SHALL validate that all required fields are present and non-empty before initializing.

5. WHEN a config.example.json file is requested THEN the repository SHALL include a template file with placeholder values and comments explaining each field.

### Requirement 3: Documentation for Public Audience

**Objective:** As a new user, I want comprehensive documentation, so that I can understand, install, and use the server without prior context.

#### Acceptance Criteria

1. WHEN a user reads the README THEN the Splitwise MCP Server documentation SHALL include: project description, feature list, installation instructions, configuration guide, usage examples, and troubleshooting section.

2. WHEN a user needs to obtain a Splitwise API key THEN the documentation SHALL provide step-by-step instructions for registering an app at dev.splitwise.com and obtaining credentials.

3. WHEN a user needs to find their Splitwise user IDs and group ID THEN the documentation SHALL explain how to locate these values in the Splitwise app or API.

4. WHEN documenting MCP tools THEN the README SHALL describe all 7 tools (check_duplicate, reserve_expense, create_expense, sync_cache, get_expenses, delete_expense, find_by_order_id) with input schemas and example outputs.

5. WHEN providing usage examples THEN the documentation SHALL use only generic/placeholder values, not real user data.

6. WHEN a user wants to integrate with Claude Code THEN the documentation SHALL include a sample .mcp.json configuration with placeholders for paths.

### Requirement 4: Licensing and Legal

**Objective:** As an open-source contributor, I want clear licensing, so that I understand my rights and obligations when using or contributing to the project.

#### Acceptance Criteria

1. WHEN the repository is published THEN the Splitwise MCP Server SHALL include a LICENSE file containing the MIT License with the current year and author name.

2. WHEN the README references licensing THEN it SHALL include a "License" section stating the project is MIT licensed.

### Requirement 5: CI/CD and Quality Assurance

**Objective:** As a maintainer, I want automated testing and quality checks, so that contributions can be validated before merging.

#### Acceptance Criteria

1. WHEN a pull request is opened or push is made to main THEN GitHub Actions SHALL run the test suite using pytest.

2. WHEN the CI workflow runs THEN it SHALL test against Python 3.10, 3.11, and 3.12.

3. WHEN the CI workflow runs THEN it SHALL install dependencies and run linting checks.

4. WHEN tests exist in the tests/ directory THEN pytest SHALL be able to discover and execute them.

5. WHEN the pyproject.toml is published THEN it SHALL include metadata fields: author, repository URL, keywords, and classifiers for PyPI discoverability.

### Requirement 6: Code Quality Improvements

**Objective:** As a maintainer, I want the codebase to follow Python best practices, so that it is maintainable and extensible.

#### Acceptance Criteria

1. WHEN the server encounters configuration errors THEN the Splitwise MCP Server SHALL raise descriptive exceptions with actionable error messages.

2. WHEN the server starts THEN the Splitwise MCP Server SHALL support configurable logging levels via environment variable (LOG_LEVEL).

3. WHEN tool responses reference user-specific fields THEN they SHALL use generic field names (payer_owes, partner_owes) instead of personal names (vishnu_owes, silas_owes).

### Requirement 7: Package Structure

**Objective:** As a developer, I want a standard Python package structure, so that the server can be installed and imported conventionally.

#### Acceptance Criteria

1. WHEN a user runs `pip install -e .` THEN the package SHALL install correctly with all dependencies.

2. WHEN the package is installed THEN `python -m splitwise_mcp.server` SHALL start the MCP server.

3. WHEN the repository is cloned THEN it SHALL contain a .gitignore that excludes: Python bytecode, virtual environments, IDE files, config.json (secrets), database files, and .claude/settings.json.
