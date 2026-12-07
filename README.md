# Telegram MCP Server

A pure MCP 2.0 mobile bridge connecting desktop AI coding sessions with your private Telegram—built primarily for **Antigravity** (Desktop App / IDE / `agy` CLI, which currently has no mobile app), and also ideal for **Claude Code CLI**, **Claude Desktop**, and **Codex** users running custom or third-party API endpoints without official subscription mobile sync.

[![CI](https://github.com/archetyx/telegram-mcp-server/actions/workflows/ci.yml/badge.svg)](https://github.com/archetyx/telegram-mcp-server/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/telegram-mcp-server?color=blue&label=PyPI)](https://pypi.org/project/telegram-mcp-server/)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/)
[![MCP](https://img.shields.io/badge/MCP-2.0-purple)](https://modelcontextprotocol.io/)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![LINUX DO](https://img.shields.io/badge/LINUX-DO-FFB003.svg?logo=data:image/svg%2bxml;base64,DQo8c3ZnIHhtbG5zPSJodHRwOi8vd3d3LnczLm9yZy8yMDAwL3N2ZyIgd2lkdGg9IjEwMCIgaGVpZ2h0PSIxMDAiPjxwYXRoIGQ9Ik00Ni44Mi0uMDU1aDYuMjVxMjMuOTY5IDIuMDYyIDM4IDIxLjQyNmM1LjI1OCA3LjY3NiA4LjIxNSAxNi4xNTYgOC44NzUgMjUuNDV2Ni4yNXEtMi4wNjQgMjMuOTY4LTIxLjQzIDM4LTExLjUxMiA3Ljg4NS0yNS40NDUgOC44NzRoLTYuMjVxLTIzLjk3LTIuMDY0LTM4LjAwNC0yMS40M1EuOTcxIDY3LjA1Ni0uMDU0IDUzLjE4di02LjQ3M0MxLjM2MiAzMC43ODEgOC41MDMgMTguMTQ4IDIxLjM3IDguODE3IDI5LjA0NyAzLjU2MiAzNy41MjcuNjA0IDQ2LjgyMS0uMDU2IiBzdHlsZT0ic3Ryb2tlOm5vbmU7ZmlsbC1ydWxlOmV2ZW5vZGQ7ZmlsbDojZWNlY2VjO2ZpbGwtb3BhY2l0eToxIi8+PHBhdGggZD0iTTQ3LjI2NiAyLjk1N3EyMi41My0uNjUgMzcuNzc3IDE1LjczOGE0OS43IDQ5LjcgMCAwIDEgNi44NjcgMTAuMTU3cS00MS45NjQuMjIyLTgzLjkzIDAgOS43NS0xOC42MTYgMzAuMDI0LTI0LjM4N2E2MSA2MSAwIDAgMSA5LjI2Mi0xLjUwOCIgc3R5bGU9InN0cm9rZTpub25lO2ZpbGwtcnVsZTpldmVub2RkO2ZpbGw6IzE5MTkxOTtmaWxsLW9wYWNpdHk6MSIvPjxwYXRoIGQ9Ik03Ljk4IDcwLjkyNmMyNy45NzctLjAzNSA1NS45NTQgMCA4My45My4xMTNRODMuNDI2IDg3LjQ3MyA2Ni4xMyA5NC4wODZxLTE4LjgxIDYuNTQ0LTM2LjgzMi0xLjg5OC0xNC4yMDMtNy4wOS0yMS4zMTctMjEuMjYyIiBzdHlsZT0ic3Ryb2tlOm5vbmU7ZmlsbC1ydWxlOmV2ZW5vZGQ7ZmlsbDojZjlhZjAwO2ZpbGwtb3BhY2l0eToxIi8+PC9zdmc+)](https://linux.do)

English | [简体中文](README-CN.md)

## Features

- **Rich Outbound Delivery**: Push Markdown summaries (rendered as native Telegram HTML with tap-to-copy `code`), collapsible `<blockquote expandable>` logs, syntax-highlighted diffs, URL buttons, photo albums, and `.md`/`.docx`/`.xlsx`/`.pptx`/`.pdf` deliverables.
- **Interactive Decisions**: Unblock mid-task choices and approvals from your phone via single-select buttons, `multi_select` checkboxes, or direct swipe-replies (**0.5s** local wakeup).
- **Multi-Session Routing**: Run concurrent sessions across repositories (or multiple tabs on the same repo) with automatic OS file-lock leader failover and exact `message_id` reply routing.
- **Deterministic & Loop-Free**: Causal `(question_id, asked_at)` matching prevents stale replies from hijacking prompts; explicit `waiting` / `running` / `idle` states and timeout circuit breakers prevent infinite tool loops.
- **Security First**: 100% official MCP (zero OAuth access, zero CLI wrapping), locked strictly to your personal numeric Telegram `USER_ID` in 1-on-1 private chat, with outbound secret-file guardrails.

---

## Quick Start

### 1. Install

```bash
# Recommended (uv)
uv tool install -U telegram-mcp-server

# Or via pip / pipx
pip install -U telegram-mcp-server

# Or run setup directly without global install
uvx --refresh telegram-mcp-server setup
```

### 2. Setup (One-Time)

```bash
telegram-mcp-server setup
```

1. Create a **dedicated private bot** via `@BotFather` (`/newbot`), and disable group access (`/setjoingroups` → `Disable`).
2. Enter your Bot Token and your **personal numeric Telegram `USER_ID`** (positive integer; type `?` in the wizard after messaging your bot to look it up).
3. The wizard writes owner-only credentials to `~/.telegram-mcp/config.json` (`0600`), configures detected AI clients (without exposing tokens in client configs), and installs the `/tgbot` skill.

### 3. Usage

Restart your AI client and run inside chat:

- **`/tgbot once <task>`** — **Non-blocking mode (daily default)**: Executes the task, uses `telegram_ask` on mobile if a decision is needed, sends the final report/files via `telegram_report`, and returns to normal desktop chat.
- **`/tgbot [task]`** — **Continuous remote mode**: Reports completion and waits via `telegram_wait` for follow-up instructions/screenshots from Telegram. Send `exit` or tap **`[⏹️ End Remote Wait]`** to stop.

*(Codex users: `/prompts:tgbot` or `$tgbot`. Run `telegram-mcp-server doctor` anytime to verify configuration.)*

---

## MCP Tools & Bot Commands

### Core MCP Tools

| Tool | Description |
| :--- | :--- |
| `telegram_register_session` | Bind workspace `project_path` and short `alias` (supports multi-tab isolation) |
| `telegram_report` | Send summary, collapsible `details`, `code`, `files` (images/albums, Office/PDF/MD), and `url` / callback `actions` |
| `telegram_ask` | Send single-select, `multi_select=True`, or `kind="approval"` prompt (+ optional `files`/`urls`) and wait for answer |
| `telegram_wait` | Wait for next mobile instruction with 0.5s wakeup, multi-photo album coalescing, and anti-spin timeout |
| `telegram_check_inbox` | Non-blocking check for queued mobile messages or attachments during long tasks |

> Set `TELEGRAM_LEGACY_TOOLS=1` to expose deprecated aliases (`telegram_send_code`, `telegram_send_file`, `telegram_session_info`).

### Telegram Mobile Commands

| Command | Action |
| :--- | :--- |
| `/sessions` (`/s`) | Open interactive session switcher, status view, and offline cleanup |
| `/use <id\|alias\|off>` | Pin or unpin the active target session |
| `/to <id\|alias> [msg]` | Route a message to a specific session and pin it |
| `/ls [id] [dir]` | Browse workspace directories/files via inline buttons (secret files hidden) |
| `/file [id] <path>` | Preview or download a workspace file (`download` suffix forces attachment) |
| `/exit` · `/stop` · `/clear` | Exit remote wait, enqueue stop signal, or clear unread inbox |
| `/rename [id] <alias>` · `/close <id>` | Set short session alias or close session |

> **Tip**: Swipe left on *any* text, photo, or document message in Telegram to reply directly to that exact session and question.

---

## Security & Architecture

```mermaid
flowchart LR
    TG["Telegram Mobile (Private User ID)"] <--> API["Telegram Bot API"]
    API <--> Hub["Bot Leader (OS flock) + Security Guardrails"]
    Hub <--> DB[("SQLite WAL (state.db)")]
    DB <-->|"0.5s Poll + 15s Heartbeat"| MCP["Antigravity · Claude · Codex"]
```

- **ToS-Safe Pure MCP**: Never reads vendor OAuth credentials or spawns `agy` / `claude` / `codex` subprocesses. All sessions are user-launched in official clients.
- **Private 1-on-1 Lock**: Enforces `chat.type == "private"` AND whitelisted positive `USER_ID`. Group/channel IDs (`< 0`) and unauthorized users are silently rejected.
- **Secret Protection**: Symlink-aware denylist blocks `~/.ssh`, `~/.aws`, `~/.gnupg`, `~/.telegram-mcp`, `.git/`, `.env*` (allowing `.env.example`), `*.pem`, `*.key`, `id_rsa*`, and `*service-account*.json`. Bot tokens live only in `0600` `~/.telegram-mcp/config.json` and are scrubbed from logs and errors.
- **Resilient Multi-Process Hub**: Shared SQLite WAL store + cross-platform OS file lock (`flock`/`msvcrt`) ensures only one process polls Telegram while any standby window takes over within 2.5s if the leader closes (or run `telegram-mcp-server daemon start` for a dedicated background process).

---

## Configuration & Uninstall

| Client | User Config | Project Config |
| :--- | :--- | :--- |
| **Antigravity (Desktop App / IDE / `agy` CLI)** | `~/.gemini/config/mcp_config.json` | `.agents/mcp_config.json` |
| **Claude Code (`claude` CLI / IDE)** | `~/.claude.json` + `~/.claude/settings.json` | `.mcp.json` |
| **Claude Desktop** | `~/Library/Application Support/Claude/claude_desktop_config.json` *(macOS)*<br>`%APPDATA%\Claude\claude_desktop_config.json` *(Windows)* | — |
| **Codex (Desktop App / `codex` CLI)** | `~/.codex/config.toml` | `.codex/config.toml` |

Optional overrides (`~/.telegram-mcp/config.json` or env vars): `TELEGRAM_BOT_TOKEN`, `TELEGRAM_USER_ID`, `TELEGRAM_PROXY` (e.g. `http://127.0.0.1:7890` for GUI apps behind firewalls/proxies), `TELEGRAM_WAIT_TIMEOUT` (default `86400`s on CLI/Apps, `50`s on Claude Desktop), `TELEGRAM_MCP_HOME`, `TELEGRAM_LEGACY_TOOLS`.

### Uninstall

Cleanly remove client MCP entries, `/tgbot` skills, and `~/.telegram-mcp` state before uninstalling the package:

```bash
telegram-mcp-server uninstall --purge
uv tool uninstall telegram-mcp-server   # or: pip uninstall telegram-mcp-server
```

## Development

```bash
uv venv .venv && uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/pytest -v
```

## License

[MIT](LICENSE)
