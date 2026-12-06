# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [2.0.2] - 2026-12-06

### Added & Improved
- **Clean Uninstall Command (`telegram-mcp-server uninstall [--purge]`)**: Safely stops the background daemon, removes only the `telegram` entry from Antigravity / Claude Desktop / Claude Code CLI / Codex configs while preserving other MCP servers, cleans `/tgbot` skills, and optionally purges `~/.telegram-mcp`.
- **GUI Proxy Support (`TELEGRAM_PROXY` / `proxy_url`)**: Allows GUI Desktop Apps (Antigravity Desktop, Claude Desktop, Codex App) that do not inherit shell `HTTPS_PROXY` to connect to `api.telegram.org` via HTTP/SOCKS proxy configured in `~/.telegram-mcp/config.json`, with proxy credentials masked in logs and diagnostics.
- **3-OS GitHub Actions CI (`.github/workflows/ci.yml`)**: Automated pytest verification across `ubuntu-latest`, `macos-latest`, and `windows-latest`, plus 64-bit Windows `OpenProcess` handle type safety in `storage.py`.
- **Client Naming & Documentation Cleanup**: Accurately distinguishes `Claude Desktop` and `Claude Code CLI` (removing legacy `"Claude Code App"` references), refines positioning for Antigravity and third-party API Claude/Codex users, and removes obsolete `v0.2` documentation files.

## [2.0.1] - 2026-12-06

### Security, Rich Mobile Bridge & CI Automation
- **Mandatory Private `USER_ID` Lock & Bot Privacy Warnings**: Enforces positive personal `USER_ID` in `setup` and runtime `private` chat validation, rejecting all group/supergroup/channel IDs and auditing `can_join_groups`.
- **Symlink-Aware Super-Secret Guardrail & Token Redaction (`security.py`)**: Blocks `~/.ssh`, `~/.aws`, `~/.gnupg`, `~/.telegram-mcp`, `.env*`, `*.pem`, `*.key`, `id_rsa*`, and `*service-account*.json` across outbound files and `/file` `/ls`; scrubs Bot Tokens from rotating logs and exceptions; omits plaintext secrets from client MCP configs by default.
- **Redesigned 5-Tool Rich Mobile I/O**:
  - Unified `telegram_report` supporting Markdown → Telegram HTML, `<blockquote expandable>` collapsible details, `code`, `files` (`sendMediaGroup` photo albums + `.md`/`.docx`/`.xlsx`/`.pptx`/`.pdf`), and `url` / callback buttons.
  - Enhanced `telegram_ask` with `multi_select=True` live checkboxes, anti-truncation numbered descriptions, HTML/URL-preserving button clicks, and `(question_id, asked_at)` causal matching to prevent stale inbox hijacks.
  - Hardened `telegram_wait` with media-group album coalescing, natural exit matching, honest `idle` status transitions, and anti-spin circuit breakers.
- **Automated GitHub Release → PyPI Pipeline**: Added `.github/workflows/publish-pypi.yml` for automated test verification and PyPI publishing on every GitHub Release.

## [2.0.0] - 2026-11-30

### Major Architectural Refactor (100% Pure Official MCP Remote Control Hub)

#### Added
- **MCP 2.x Native Server (`mcp>=2.0.0`)** supporting both `stdio` and `streamable-http` transports, MCP `instructions`, `remote_control` Prompt, and read-only `telegram://sessions` Resource.
- **ToS-Compliant by Design**: 100% pure official MCP protocol — zero OAuth credential handling, zero third-party CLI subprocess wrapping, zero cross-agent orchestration.
- **Full 6-Surface Client Support**:
  - Antigravity Desktop App / IDE / `agy` CLI (`~/.gemini/config/mcp_config.json`, `.agents/mcp_config.json`)
  - Claude Code CLI / Desktop App (`~/.claude.json`, `.mcp.json`, `~/.claude/settings.json`)
  - Claude Desktop Chat/Cowork App (OS-specific `claude_desktop_config.json`)
  - Codex Desktop App / `codex` CLI (`~/.codex/config.toml`, `.codex/config.toml`)
- **Dedicated Background Hub Daemon (`telegram-mcp-server daemon start|stop|status|logs|run`)** with optional `--http` shared MCP endpoint.
- **8 Focused Core MCP Tools**:
  - `telegram_register_session` (explicit workspace binding for Desktop Apps)
  - `telegram_report` (unified structured reporting + 1–6 dynamic action buttons + auto-chunking)
  - `telegram_ask` (atomic question / decision / approval + wait with 15s MCP progress heartbeats)
  - `telegram_wait` (0.5s local wakeup + desktop-safe chunked continuation)
  - `telegram_check_inbox` (non-blocking mid-task inbox check)
  - `telegram_send_code`, `telegram_send_file`, `telegram_session_info`
- **Companion Agent Skill (`skills/telegram-remote-control/SKILL.md`)** + `telegram-mcp-server install-skill` & `telegram-mcp-server doctor`.
- **Interactive Telegram Dashboard (`/sessions`)** with one-tap switching, pruning, queue clearing (`/clear`), directory browser (`/ls`), renaming (`/rename`), and safe launch hints (`/launch`).
- **Comprehensive automated test suite** (`tests/`).

#### Fixed
- Replaced race-prone JSON + `fcntl` storage with **SQLite WAL** atomic multi-process store (cross-platform Windows/macOS/Linux).
- Replaced single-shot `/tmp/telegram-mcp-bot.lock` with **continuous atomic OS file-lock Leader Election & Automatic Failover**.
- Added strict **Chat/User ID allowlist authorization** on all bot commands, messages, attachments, and callbacks.
- Added **workspace path-traversal sandbox** on `/file` and `/ls`.
- Fixed missing `asyncio` import in `/delete` (`/close`), dead reply/callback handlers, and Bot restart losing pinned active session.
- Switched outbound formatting to **HTML-safe escaping with auto-chunking** and exact `message_id -> (session_id, question_id)` swipe-reply routing.

## [0.2.4] - 2024-10-22

### Fixed
- **Version Number** - Fixed `__init__.py` version to match package version
  - Previous 0.2.3 had incorrect version in `__init__.py` (showed 0.2.2)
  - Now correctly shows 0.2.4 when running `--version`

## [0.2.3] - 2024-10-22

### Fixed
- **Telegram Markdown Parsing** - Auto-fallback to plain text on 400 errors
  - Added automatic retry mechanism when Markdown parsing fails
  - Handles special characters (•, ✓, etc.) gracefully
  - Guarantees message delivery even if formatting fails
  - Affects `telegram_notify` and `telegram_notify_with_actions`

### Added
- **update_uvx_cache.sh** - Script to update uvx cached code
- **UPDATE_GUIDE.md** - Guide for updating uvx installations
- **CORRECT_USAGE.md** - Clarified tool usage to prevent AI confusion
- Tool descriptions now explicitly warn about correct usage context

### Improved
- Error handling in `send_telegram_message()` and `handle_telegram_notify_with_actions()`
- Documentation moved to `docs/` directory for better organization
- Cleaner project structure

## [0.2.2] - 2024-10-22

### Added
- **TOOLS_GUIDE.md** - Comprehensive tool usage guide with decision tree
- **GEMINI_TROUBLESHOOTING.md** - Complete Gemini CLI troubleshooting guide
- **fix_gemini_timeout.sh** - Script to fix Gemini timeout configuration

### Changed
- **Tool Descriptions** - Clarified relationship between tools
  - `telegram_notify` marked as basic version
  - `telegram_notify_with_actions` emphasized as recommended tool (⭐)
  - `telegram_unattended_mode` updated to recommend using `_with_actions`
- **Documentation** - Added `gemini --yolo` to all startup guides
- **Best Practices** - Updated recommendations for tool usage ratios

### Improved
- Tool selection guidance with decision tree
- Gemini CLI support and troubleshooting
- Documentation clarity and completeness

## [0.2.1] - 2024-10-22

### Added
- **--version flag** - Added version display to CLI
- **VERSION_CHECK.md** - Comprehensive version checking guide
- **QUICK_VERSION_CHECK.md** - Quick version verification methods

### Fixed
- Version display in help text
- uvx caching issues with `@latest` suffix

## [0.2.0] - 2024-10-22

### Added

#### 🎯 Dynamic Buttons System
- **New MCP Tool**: `telegram_notify_with_actions` - AI can now generate 2-4 contextual action buttons
- Smart button generation based on task completion, errors, questions, or progress updates
- Buttons are suggestions, not mandatory - users can ignore them and send custom commands
- Automatic button expiration (1 hour) with cleanup
- Persistent button storage in `~/.telegram-mcp-actions.json`

#### 📌 Session Context Management
- **New Command**: `/keep <session_id>` - Lock to a specific session for easier interaction
- `/keep` - Show currently locked session
- `/keep off` - Unlock session
- Improved `/to` command - can now lock sessions without sending messages
- All subsequent messages auto-route to locked session

#### 🎯 Smart Message Routing
- Intelligent session selection when no session is locked
- Single session: auto-send messages
- Multiple sessions: show selection buttons with status emoji (▶️ running, ⏸️ waiting, ⏹️ idle)
- No sessions: friendly error message with guidance

#### 💡 Enhanced User Experience
- Button clicks execute actions and update message status
- Clear visual feedback with emoji and status indicators
- Helpful hints: "💡 这些是建议的下一步，你也可以直接发送其他指令"
- Updated help documentation with new features

### Changed
- Improved message routing logic for better user experience
- Enhanced callback query handling for inline keyboards
- Better error messages and user guidance

### Technical
- Added `user_contexts` and `pending_messages` data structures
- Implemented `button_callback` and `handle_action_execution` handlers
- Added `handle_message` for smart routing
- Complete parameter validation (summary ≤ 200 chars, actions ≤ 4)
- ~350 lines of new, well-tested code
- No breaking changes - fully backward compatible

## [0.1.0] - 2024-01-XX

### Added
- Initial release
- Basic MCP server implementation
- Telegram bot integration
- Core tools: `telegram_notify`, `telegram_wait_reply`, `telegram_send`, etc.
- Session management
- Unattended mode support
- Multi-tool support (Claude Code, Codex, Gemini CLI)

[0.2.0]: https://github.com/batianVolyc/telegram-mcp-server/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/batianVolyc/telegram-mcp-server/releases/tag/v0.1.0
