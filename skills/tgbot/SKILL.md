---
name: tgbot
description: Activate Telegram Remote Control Mode (/tgbot [optional task] or /tgbot once <task>). Connects immediately without extra exploration, reports with clickable buttons, and optionally loops via telegram_wait.
---

# `/tgbot` — Telegram Remote Control Mode

Act **immediately** — do **NOT** spend turns exploring files or reading tool schema JSON files before registering!

## Step 1: Register Current Session & Workspace
Immediately call `telegram_register_session`:
- Pass `project_path` as the absolute path of the current workspace/repository (especially important in Desktop Apps whose cwd may be `/`).
- If the user passed a task after `/tgbot`, also pass a concise `current_task`.
- Note the returned `session_id` (reused automatically in `stdio` mode; pass it explicitly if running multiple concurrent workspaces).

## Step 2: Check Mode & Execute
- **Non-blocking One-Shot Mode (`/tgbot once <task>` or `/tgbot report <task>`)**:
  1. Execute the requested task.
  2. Call `telegram_report(event="completed", summary=..., details=..., actions=[...])`.
  3. **STOP** and return to normal desktop chat — do **NOT** call `telegram_wait`.
- **Remote Control with Task (`/tgbot <task>`)**:
  1. Execute the task thoroughly.
  2. Call `telegram_check_inbox(consume=True)` occasionally during long tasks to catch user hints/stop requests.
  3. Whenever you need clarification, a decision, or approval before risky changes, call `telegram_ask` (with 2–4 clickable `options` or `kind="approval"`).
  4. When finished, call `telegram_report(event="completed", summary=..., details=..., actions=[...])` with 2–4 concrete next-step buttons.
  5. Continue to Step 3.
- **Instant Remote Control (`/tgbot` with no task)**:
  1. Do **NOT** explore directories or ask questions locally.
  2. Immediately call `telegram_report(event="info", summary="✅ 会话已接入 Telegram 远程控制，随时可发指令", actions=[{"emoji": "🔍", "text": "概览项目结构", "action": "简要介绍当前项目的目录结构与核心模块"}, {"emoji": "📊", "text": "查看 Git 状态", "action": "查看当前 git status 和最近提交记录"}, {"emoji": "🧪", "text": "检查并运行测试", "action": "检查项目测试配置并运行测试"}])`.
  3. Immediately continue to Step 3.

## Step 3: Enter Continuous Mobile Wait Loop
Call `telegram_wait(mode="unattended")` (pass `session_id` returned in Step 1; defaults to 24h persistent wait with 15s progress keepalives on Antigravity/Claude Code/Codex):
1. When `[TELEGRAM_INSTRUCTION]` arrives: execute it, report results via `telegram_report` (with suggested next-step buttons), then call `telegram_wait(mode="unattended", session_id=...)` again.
2. When `[WAIT_CHUNK_TIMEOUT]` arrives: **do NOT re-send** any report or re-register — silently call `telegram_wait(mode="unattended", session_id=...)` again.
3. When `[EXIT_REMOTE_MODE]` or `[WAIT_INTERRUPTED]` arrives: acknowledge briefly and return to normal desktop conversation.

## Formatting & Media Best Practices
- Keep `summary` concise and mobile-friendly (bullet points, status icons); put longer logs in `details`.
- Use `telegram_send_code` only for key diffs/errors the user needs to inspect.
- Use `telegram_send_file` for screenshots, charts, or files explicitly requested by the user.
