---
name: tgbot
description: Activate Telegram Mobile Bridge (/tgbot [optional task] or /tgbot once <task>). Delivers Markdown summaries, collapsible details, screenshots/documents, URL buttons, and interactive multiple-choice prompts cleanly without infinite loops.
---

# `/tgbot` — Telegram Mobile I/O Bridge

Act **immediately** — do **NOT** spend turns exploring files or reading tool schema JSON files before registering!

## Step 1: Register Current Session & Workspace
Immediately call `telegram_register_session`:
- Pass `project_path` as the absolute path of the current workspace/repository (especially important in Desktop Apps whose cwd may be `/`).
- Pass a short meaningful `alias` if running multiple tabs on the same repository.
- If the user passed a task after `/tgbot`, also pass a concise `current_task`.
- Note the returned `session_id` (reuse it across subsequent calls in this conversation).

## Step 2: Check Mode & Execute
- **Non-blocking Task & Summary Mode (`/tgbot once <task>` or `/tgbot report <task>`)**:
  1. Execute the requested task thoroughly.
  2. Whenever you need clarification, a decision, or approval mid-flight, call `telegram_ask` (supports single-choice `options`, `multi_select=True` checkboxes, `kind="approval"`, and reference `files` / `urls`).
  3. Send final deliverables via `telegram_report(event="completed", summary=..., details=..., code=..., files=[...], actions=[...])` — **attach `url` link buttons if helpful, but do NOT attach callback `action` buttons since you will stop locally**.
  4. **STOP** and return to normal desktop chat — do **NOT** call `telegram_wait`.

- **Remote Control with Task (`/tgbot <task>`)**:
  1. Execute the task thoroughly.
  2. Call `telegram_check_inbox(consume=True)` occasionally during long tasks to catch mobile hints or stop requests.
  3. Whenever you need a decision or approval before risky operations, call `telegram_ask` (with 2–6 clear `options`, `multi_select=True` when multiple items apply, or `kind="approval"`).
  4. When finished, call `telegram_report(event="completed", summary=..., details=..., code=..., files=[...], actions=[...])` with 2–4 concrete next-step `actions` (and any preview `url` buttons).
  5. Continue to Step 3.

- **Instant Remote Standby (`/tgbot` with no task)**:
  1. Do **NOT** explore directories locally first.
  2. Immediately call `telegram_report(event="info", summary="✅ 会话已接入 Telegram 移动交互桥，随时可派发指令", actions=[{"emoji": "🔍", "text": "概览项目结构", "action": "简要介绍当前项目的目录结构与核心模块"}, {"emoji": "📊", "text": "查看 Git 状态", "action": "查看当前 git status 和最近提交记录"}, {"emoji": "🧪", "text": "检查并运行测试", "action": "检查项目测试配置并运行测试"}])`.
  3. Immediately continue to Step 3.

## Step 3: Clean Mobile Wait Loop (Zero Infinite Spin)
Call `telegram_wait(mode="unattended", session_id=...)`:
1. When `[TELEGRAM_INSTRUCTION]` arrives: execute it, deliver results via `telegram_report` (including any generated screenshots, `.md` / Office / PDF files, or URLs), then call `telegram_wait(mode="unattended", session_id=...)` again.
2. When `[EXIT_REMOTE_MODE]`, `[WAIT_TIMEOUT]`, or `[WAIT_INTERRUPTED]` arrives: **STOP immediately** — do NOT call `telegram_wait` again; acknowledge briefly and finish the turn cleanly.

## Mobile Display Best Practices
- Write `summary` in crisp Markdown (`**bold**`, `` `inline_code` ``, `[Link](https://...)` — rendered natively on Telegram mobile with one-tap code copy).
- Put lengthy logs or explanations in `details` (automatically rendered as a sleek collapsible card on Telegram mobile).
- Pass screenshots, charts, `.md`, `.docx`, `.xlsx`, `.pptx`, or `.pdf` deliverables directly via `files=[...]` on `telegram_report` or `telegram_ask` (never attach secret files like `.env`, `*.pem`, `*.key`, or `~/.ssh`).
