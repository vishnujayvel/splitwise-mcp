# Implementation Plan

## Overview

This plan transforms the Splitwise MCP Server from an internal tool to a production-ready open-source package. Tasks are ordered to build incrementally: configuration first, then code sanitization, testing, artifacts, and documentation.

---

- [x] 1. Implement flexible configuration management
- [x] 1.1 Add configuration loading with environment variable support
  - Create a configuration error exception for clear error messaging
  - Implement configuration loading function with priority: env vars > SPLITWISE_CONFIG_PATH > ./config.json
  - Support environment variables: SPLITWISE_API_KEY, SPLITWISE_GROUP_ID, SPLITWISE_PAYER_ID, SPLITWISE_PARTNER_ID
  - Validate all required fields are present and non-empty
  - Raise descriptive error with guidance when configuration is missing
  - _Requirements: 2.1, 2.2, 2.3, 2.4, 6.1_

- [x] 1.2 Add configurable logging support
  - Support LOG_LEVEL environment variable for configuring log verbosity
  - Default to INFO level when not specified
  - Apply logging configuration at server startup
  - _Requirements: 6.2_

- [x] 1.3 Update server startup to use new configuration loading
  - Replace hardcoded config path with flexible configuration loader
  - Remove broken path that assumes old directory structure
  - Initialize Splitwise client with loaded configuration
  - _Requirements: 2.1_

- [x] 2. Sanitize personal data in Splitwise API client
- [x] 2.1 Rename user identifier variables in API client
  - Change vishnu_user_id to payer_id throughout the client
  - Change silas_user_id to partner_id throughout the client
  - Update config dictionary key references
  - _Requirements: 1.1_

- [x] 2.2 Update split calculation and API request building
  - Rename vishnu_owed to payer_owed in split calculations
  - Rename silas_owed to partner_owed in split calculations
  - Update comments to use generic terms (payer, partner) instead of personal names
  - Preserve the calculation logic unchanged
  - _Requirements: 1.1, 1.3_

- [x] 3. Sanitize personal data in MCP tool definitions
- [x] 3.1 Update tool schemas in server
  - Rename vishnu_user_id to payer_id in create_expense tool schema
  - Rename silas_user_id to partner_id in create_expense tool schema
  - Update schema descriptions to use "Primary payer" and "Partner" instead of personal names
  - Update split ratio description to use generic terms
  - _Requirements: 1.1, 1.2_

- [x] 3.2 Update tool handlers for expense creation
  - Rename vishnu_user_id to payer_id in argument handling
  - Rename silas_user_id to partner_id in argument handling
  - Update validation messages to use generic terms
  - Change response fields from vishnu_owes/silas_owes to payer_owes/partner_owes
  - _Requirements: 1.1, 6.3_

- [x] 3.3 Update tool handlers for expense retrieval
  - Change response fields in get_expenses handler from vishnu_owes/silas_owes to payer_owes/partner_owes
  - Update any comments referencing personal names
  - _Requirements: 1.1, 1.3, 6.3_

- [x] 4. Update and create tests
- [x] 4.1 Update existing test fixtures
  - Change vishnu_user_id to payer_id in test configuration
  - Change silas_user_id to partner_id in test configuration
  - Ensure tests still pass with renamed fields
  - _Requirements: 1.1_

- [x] 4.2 Add configuration loading tests
  - Test loading configuration from environment variables
  - Test loading configuration from file path specified by SPLITWISE_CONFIG_PATH
  - Test loading configuration from ./config.json
  - Test environment variables take priority over file configuration
  - Test ConfigurationError raised when required fields missing
  - _Requirements: 2.1, 2.2, 2.3, 2.4, 5.4_

- [x] 5. Create open-source release artifacts
- [x] 5.1 Create example configuration file
  - Create config.example.json with placeholder values
  - Include all required fields: api_key, group_id, payer_id, partner_id
  - Use descriptive placeholder values (YOUR_SPLITWISE_API_KEY, etc.)
  - _Requirements: 2.5_

- [x] 5.2 Create MIT license file
  - Create LICENSE file with MIT license text
  - Include current year and author name
  - _Requirements: 4.1_

- [x] 5.3 Create GitHub Actions CI workflow
  - Create workflow triggered on push and pull request to main
  - Configure matrix testing for Python 3.10, 3.11, and 3.12
  - Install package dependencies including dev dependencies
  - Run pytest test suite
  - _Requirements: 5.1, 5.2, 5.3_

- [x] 5.4 Update package metadata
  - Add author information to pyproject.toml
  - Add repository URL to pyproject.toml
  - Add keywords for discoverability (splitwise, mcp, expense, etc.)
  - Add Python classifiers for PyPI compatibility
  - _Requirements: 5.5_

- [x] 6. Rewrite documentation for public audience
- [x] 6.1 Write project overview and installation guide
  - Write clear project description explaining what the server does
  - List key features (atomic duplicate prevention, caching, split ratios)
  - Provide installation instructions using pip
  - Include prerequisites (Python 3.10+)
  - _Requirements: 3.1_

- [x] 6.2 Write configuration guide
  - Document how to obtain Splitwise API key from dev.splitwise.com
  - Explain how to find user IDs and group ID
  - Document environment variable configuration
  - Document config.json file configuration
  - Include Claude Code .mcp.json integration example
  - _Requirements: 3.2, 3.3, 3.6_

- [x] 6.3 Document all MCP tools
  - Document splitwise_check_duplicate with input schema and example output
  - Document splitwise_reserve_expense with input schema and example output
  - Document splitwise_create_expense with input schema and example output
  - Document splitwise_sync_cache with input schema and example output
  - Document splitwise_get_expenses with input schema and example output
  - Document splitwise_delete_expense with input schema and example output
  - Document splitwise_find_by_order_id with input schema and example output
  - Use only placeholder values in all examples
  - _Requirements: 3.4, 3.5_

- [x] 6.4 Add troubleshooting and license sections
  - Add troubleshooting section with common issues
  - Add License section referencing MIT license
  - Remove all personal data (user IDs, group IDs, paths)
  - _Requirements: 3.1, 4.2, 1.4, 1.5_

- [x] 7. Clean up project files
- [x] 7.1 Update CLAUDE.md for open-source context
  - Remove personal paths and references
  - Remove vishnu-engine/expense-splitter references
  - Update to reflect open-source project state
  - _Requirements: 1.5_

- [x] 7.2 Verify .gitignore completeness
  - Ensure Python bytecode excluded
  - Ensure virtual environments excluded
  - Ensure IDE files excluded
  - Ensure config.json (secrets) excluded
  - Ensure database files excluded
  - Ensure .claude/settings.json excluded
  - _Requirements: 7.3_

- [x] 7.3 Final verification
  - Verify pip install -e . works correctly
  - Verify python -m splitwise_mcp.server starts
  - Run full test suite
  - Grep for any remaining personal data (vishnu, silas, personal IDs)
  - _Requirements: 7.1, 7.2_

- [ ] 8. Promotion and outreach
- [ ] 8.1 Post to Reddit communities
  - Post to r/splitwise introducing the MCP server
  - Post to r/ClaudeAI showcasing AI-powered expense management
  - Post to r/selfhosted for automation enthusiasts
  - Post to r/Python for developer visibility
  - Follow each subreddit's rules for self-promotion

- [ ] 8.2 Share on developer platforms
  - Submit to Hacker News (Show HN)
  - Post on X/Twitter with relevant hashtags (#MCP #Claude #Splitwise)
  - Share on LinkedIn for professional network
  - Add to MCP servers directory/awesome-mcp lists if available

- [ ] 8.3 Reach out to Splitwise team
  - Contact Splitwise developer relations or API team
  - Propose listing in Splitwise's third-party integrations
  - Request feedback on API usage patterns
  - Explore potential partnership or feature collaboration

- [ ] 8.4 Create demo content
  - Record short demo video showing Claude creating expenses
  - Write blog post explaining the atomic reservation pattern
  - Create GIF showing the workflow in action

---

## Requirements Coverage Matrix

| Requirement | Tasks |
|-------------|-------|
| 1.1 Variable renaming | 2.1, 2.2, 3.1, 3.2, 3.3, 4.1 |
| 1.2 Schema descriptions | 3.1 |
| 1.3 Comments/docs | 2.2, 3.3 |
| 1.4 README IDs | 6.4 |
| 1.5 Path references | 6.4, 7.1 |
| 2.1 Config priority | 1.1, 1.3 |
| 2.2 Env var support | 1.1, 4.2 |
| 2.3 Missing config error | 1.1, 4.2 |
| 2.4 Field validation | 1.1, 4.2 |
| 2.5 config.example.json | 5.1 |
| 3.1 README content | 6.1, 6.4 |
| 3.2 API key guide | 6.2 |
| 3.3 User ID guide | 6.2 |
| 3.4 Tool documentation | 6.3 |
| 3.5 Placeholder examples | 6.3 |
| 3.6 MCP integration | 6.2 |
| 4.1 LICENSE file | 5.2 |
| 4.2 License section | 6.4 |
| 5.1 GitHub Actions | 5.3 |
| 5.2 Python versions | 5.3 |
| 5.3 Linting | 5.3 |
| 5.4 Test discovery | 4.2 |
| 5.5 pyproject.toml | 5.4 |
| 6.1 Config errors | 1.1 |
| 6.2 Logging | 1.2 |
| 6.3 Generic field names | 3.2, 3.3 |
| 7.1 pip install | 7.3 |
| 7.2 Module execution | 7.3 |
| 7.3 .gitignore | 7.2 |
