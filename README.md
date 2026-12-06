# Telegram MCP Server

> **Turn Your Private Telegram into a Safe, Native-Feeling Mobile Terminal for Antigravity, Claude Code & Codex**
> 100% Pure Official MCP · Private User-ID Locked · Rich Multi-Format Deliverables · Deterministic Zero-Loop Engine

[![PyPI](https://img.shields.io/pypi/v/telegram-mcp-server?color=blue&label=PyPI)](https://pypi.org/project/telegram-mcp-server/)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/)
[![MCP](https://img.shields.io/badge/MCP-2.0-purple)](https://modelcontextprotocol.io/)
[![Security](https://img.shields.io/badge/Auth-Private%20User%20ID%20Locked-critical)](#five-layer-defense-in-depth-security)
[![ToS Safe](https://img.shields.io/badge/ToS-100%25%20Pure%20MCP-brightgreen)](#five-layer-defense-in-depth-security)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)

English | [简体中文](README-CN.md)

---

## 💡 Why This Exists

Coding with **Antigravity Desktop App / `agy` CLI**, **Claude Code**, or **Codex** is extraordinarily productive—until you step away from your desk (especially while **Antigravity has no official mobile app**):

- **☕ Walk away without flying blind**: Kick off a large refactor, test suite, or benchmark, grab coffee or commute, and get clean milestone summaries, error diagnostics, screenshots, or reports pushed straight to your phone.
- **🧭 Unblock mid-task decisions from your pocket**: When the agent hits an architectural fork or risky operation, it sends an interactive **single-choice, multi-select, or approval card** to Telegram. Tap once with your thumb (or swipe-reply with custom notes) and it wakes up in **0.5 seconds**.
- **📊 Review real deliverables—not raw text dumps**: Receive side-by-side UI screenshot albums, tap-to-copy code/commands, collapsible long logs, live preview URL buttons, and native `.md`, `.docx`, `.xlsx`, `.pptx`, or `.pdf` files right inside Telegram Mobile.
- **🛡️ Zero account risk & zero secret leaks**: Built on **100% pure official MCP** (never touches vendor OAuth tokens, never wraps or spawns `agy`/`claude`/`codex` CLIs), locked strictly to **your personal numeric Telegram `USER_ID` in 1-on-1 private chat**, with built-in guardrails blocking `.ssh`, `.aws`, `.env*`, and `*.pem/*.key` exfiltration.

**Philosophy**: A pure, transparent, high-fidelity bidirectional I/O bridge. It never makes hidden decisions behind your agent's back—it simply connects **Rich Output ↔ Clean Choice ↔ Precision Input** between your desktop session and your phone.

---

## 📱 Real Scenarios & Mobile Experience

### Scenario 1: Mid-Task Architectural Fork → One-Tap Single / Multi-Select / Approval

When Antigravity needs a decision mid-flight, it calls `telegram_ask`. Short buttons automatically pair in a 2-column grid, while longer options render numbered descriptions in the body so mobile buttons never hide context behind `...`:

```text
🧭 [auth · agy-app-auth-8f2a] 🚀 Decision Needed
Legacy columns detected on `users` table. Choose migration strategy:

1. ✅ Incremental migration — keep legacy columns & add index (zero downtime)
2. ⚠️ Clean rebuild — export backup & recreate schema (brief table lock)

👆 Tap a button below, or swipe-reply with custom instructions
┌────────────────────┬────────────────────┐
│  ✅ 1. Incremental │  ⚠️ 2. Clean Rebuild│
├────────────────────┴────────────────────┤
│       🌐 Open Schema Diff Preview       │
└─────────────────────────────────────────┘
```

- **0.5s instant wakeup**: Tapping an option preserves all HTML code/bold formatting and URL buttons on the message, appends `✅ Selected: ...`, and resumes your agent within half a second.
- **Interactive Multi-Select (`multi_select=True`)**: Toggle multiple checkboxes (`[☑️ Web UI]` `[⬜ iOS API]`) live on your phone and tap `[✅ Submit]` all at once.

---

### Scenario 2: Rich Deliverables in One Shot → Markdown, Collapsible Logs, Photo Albums & Office Docs

When a task completes, `telegram_report` delivers everything cleanly in one cohesive update—no raw `**markdown**` asterisks and no 5-message walls of logs:

```text
🖼️ [Swipeable Album: login_before.png | login_after.png]
📎 [auth] benchmark_2026.xlsx (142.8 KB)   ← Preview spreadsheets/PDFs natively in Telegram

✅ [auth · agy-app-auth-8f2a] 🚀 Completed
Auth & rate-limiting refactor finished
• Passed `32/32` integration tests (tap inline code on mobile to copy!)
• Reduced P99 latency from 180ms to 42ms

📝 Details (Tap to expand)
┌─────────────────────────────────────────┐
│ Modified: src/auth/jwt.py, middleware.py│
│ Benchmark breakdown & edge cases [Expand]│
└─────────────────────────────────────────┘
┌────────────────────┬────────────────────┐
│  🌐 Staging App    │   📄 View PR       │
└────────────────────┴────────────────────┘
```

---

### Scenario 3: Multi-Window Isolation & Multi-Screenshot Bug Reports

- **Multi-Session Console (`/sessions`)**: Running 3 Antigravity / Claude Code windows (or even multiple tabs on the same repo)? Check live status (`⏸️ Waiting` / `▶️ Running` / `💤 Idle`) and switch active targets in one tap.
- **Swipe-Reply to Anything**: Swipe left on *any* report, question, photo album, or Excel/Markdown attachment to route your reply straight back to that exact session and question.
- **Burst & Album Coalescing**: Select 3 bug screenshots together on your phone—the bridge automatically coalesces the album into a single multi-attachment payload so the agent sees all 3 images at once instead of jumping the gun on image #1.

---

## ⚡ 3-Minute Install & Setup

### 1. Quick Install

```bash
# Option A: Recommended — isolated global CLI via uv
uv tool install -U telegram-mcp-server

# Option B: Standard pip / pipx
pip install -U telegram-mcp-server
# or: pipx install telegram-mcp-server

# Option C: Zero-install instant wizard via uvx
uvx telegram-mcp-server@latest setup

# Option D: One-line installer script
curl -fsSL https://raw.githubusercontent.com/archetyx/telegram-mcp-server/main/install.sh | bash
```

> 💡 Want the bleeding-edge `main` branch directly from GitHub?
> `uv tool install --force git+https://github.com/archetyx/telegram-mcp-server.git`

---

### 2. Guided Security-First Setup (One-Time)

```bash
telegram-mcp-server setup
```

The interactive wizard handles everything in ~60 seconds:
1. **Auto-detects installed clients**: **Antigravity (Desktop App / IDE / `agy` CLI)**, **Claude Code (CLI / Desktop App)**, **Claude Desktop**, and **Codex (Desktop App / `codex` CLI)**.
2. **Verifies your dedicated private Bot**:
   - Create a personal bot via `@BotFather` (`/newbot`) — never share your Bot Token in groups or repos.
   - Run `/setjoingroups` → `Disable` in `@BotFather` (the wizard automatically checks `can_join_groups` and warns you if group-join is still enabled).
3. **Mandates your personal numeric Telegram `USER_ID`**:
   - Explicitly binds your positive personal `USER_ID` (rejecting all negative Group/Supergroup/Channel IDs). Don't know your numeric ID? Send any private message to your bot and type `?` in the wizard to look it up safely.
4. **Writes owner-only `0600` credentials & installs `/tgbot`**:
   - Stores credentials exclusively in `~/.telegram-mcp/config.json` (`0600`); client MCP config files omit plaintext Bot Tokens by default.

---

### 3. Two Everyday Workflows: Just Type `/tgbot`

Restart Antigravity (or Claude Code / Codex) and use either mode right inside the chat box:

| Slash Command | Workflow Mode | Best For |
| :--- | :--- | :--- |
| **`/tgbot once <task>`** | **Non-Blocking Companion Mode**<br>*(Recommended daily driver)* | Executes your task → asks via `telegram_ask` on your phone if a decision is needed → sends rich summary/screenshots/files via `telegram_report` → **stops cleanly without locking your desktop chat (100% zero loop risk)** |
| **`/tgbot`** or **`/tgbot <task>`** | **Continuous Remote Control Mode** | Registers the workspace and enters `telegram_wait` standby so you can keep dispatching tasks from your phone. Send **`exit`** / **`好的，退出吧`** or tap **`[⏹️ End Remote Wait]`** anytime to release immediately. |

> Run `telegram-mcp-server doctor` anytime for a full security, permissions, and connectivity audit.

---

## 🧰 Core MCP Tools & Mobile Commands

### 5 Orthogonal MCP Primitives

| Tool | Purpose |
| :--- | :--- |
| `telegram_register_session` | Bind/update real workspace `project_path` & short `alias` (supports multi-tab isolation on the same repository) |
| `telegram_report` | **Unified rich outbound delivery**: Markdown summary, collapsible `<blockquote expandable>` details, syntax-highlighted `code`, `files` (photo albums, `.md`, `.docx`, `.xlsx`, `.pptx`, `.pdf`), and `url` / callback `actions` |
| `telegram_ask` | **Atomic question / single-select / `multi_select=True` / `kind="approval"`**: 2–8 options, optional reference `files` & `urls`, and strict causal wait |
| `telegram_wait` | Remote instruction wait with 0.5s wakeup, burst coalescing, natural exit matching, and anti-spin circuit breaker |
| `telegram_check_inbox` | Non-blocking mid-task poll for queued mobile hints, screenshots, or stop signals |

*(Set `TELEGRAM_LEGACY_TOOLS=1` if you need deprecated single-purpose aliases `telegram_send_code`, `telegram_send_file`, `telegram_session_info`.)*

### Mobile Telegram Commands

- `/sessions` (`/s`) — Interactive multi-session dashboard (switch, inspect, browse files, prune offline)
- `/use <id|alias|off>` / `/to <id|alias> [message]` — Pin active session or target a specific session
- `/ls [id] [subpath]` — **Tap-to-browse workspace directory buttons** (automatically hides `.env*` & secret files)
- `/file [id] <path> [download]` — Preview code or download workspace deliverables (sandboxed + secret-protected)
- `/exit [id]` / `/stop [id]` / `/clear [id]` / `/rename [id] <alias>` / `/close <id>`

---

## 🏗️ Architecture & Engineering Design

```mermaid
flowchart TB
    Phone["📱 Your Private Telegram (1-on-1 Personal User ID Only)"]
    API["Telegram Bot API (Pooled Async HTTP + 429/Network Retry Backoff)"]

    subgraph Host["💻 Local Machine (~/.telegram-mcp/ · chmod 0700/0600)"]
        Leader["Bot Polling Hub (Atomic OS flock Leader Election · 2.5s Failover / Optional Daemon)"]
        Guard["Security Guardrails (Private User-ID Lock · Secret-File Denylist · Log/Error Token Redactor)"]
        DB[("SQLite WAL Shared Store (state.db)\nsessions | messages | question_polls | actions | message_routes")]
    end

    subgraph Clients["🚀 Official AI Coding Clients (User-Launched · 100% Pure MCP)"]
        C1["Antigravity Desktop App / IDE / agy CLI"]
        C2["Claude Code App / CLI & Claude Desktop"]
        C3["Codex Desktop App / codex CLI"]
    end

    Phone <-->|"Markdown->HTML · Collapsible Cards · Albums · Polls"| API
    API <--> Leader
    Leader <--> Guard <--> DB
    DB <-->|"0.5s Local SQLite Wakeup + 15s MCP Progress Heartbeats"| C1
    DB <--> C2
    DB <--> C3
```

1. **Multi-Window Resilience & 0.5s Wakeup**: Atomic OS file locks (`flock` / `msvcrt`) elect a single active Bot poller across all open IDE windows; if that window closes, any standby window takes over within **2.5 seconds** (or run `telegram-mcp-server daemon start` for a dedicated background hub). Waiting tools poll local SQLite WAL with zero Telegram API overhead and emit 15s MCP progress heartbeats.
2. **Causal Question Isolation (`question_id` + `asked_at`)**: Prevents stale pre-existing messages from ever hijacking a newly sent multiple-choice prompt, while coalescing multi-photo mobile albums (`media_group_id`) into a single turn.
3. **Deterministic Zero-Loop State Machine**: Cleanly separates `waiting`, `running`, and `idle` states, recognizes natural exit phrases without false-positiving on coding tasks mentioning `"exit"`, and enforces bounded timeout circuit breakers.

---

## 🛡️ Five-Layer Defense-in-Depth Security

1. **100% Official MCP Compliance**: Zero OAuth token access, zero CLI subprocess wrapping, zero cross-agent orchestration.
2. **Mandatory Personal `USER_ID` & Private-Chat Lock**: Enforces `chat.type == "private"` AND whitelisted positive `user_id` + `chat_id`. Group/Supergroup/Channel IDs (`< 0`) are rejected at validation and runtime; strangers messaging your bot are silently ignored.
3. **Symlink-Aware Super-Secret File Guardrail**: Blocks outbound exfiltration of `~/.ssh`, `~/.aws`, `~/.gnupg`, `~/.kube`, `~/.config/gcloud`, `~/.config/gh`, `~/.telegram-mcp`, `.git/`, `.env*` (allowing `.env.example` templates), `*.pem`, `*.key`, `*.p12`, `*.kdbx`, `id_rsa*`, and `*service-account*.json`.
4. **Zero Plaintext Secrets in Client Configs**: Credentials stay in `0600` `~/.telegram-mcp/config.json`—kept out of `~/.gemini/config/mcp_config.json`, `~/.claude.json`, and shell CLI history.
5. **Log Rotation & Automatic Token Redaction**: Suppresses `httpx` URL logging, scrubs `bot<id>:<token>` patterns across all logs and exception messages, and caps rotating logs at 2 MB.

---

## 🧪 Development & Tests

```bash
git clone https://github.com/archetyx/telegram-mcp-server.git
cd telegram-mcp-server
uv venv .venv
uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/pytest -v
```

## License

MIT License — see [LICENSE](LICENSE).
