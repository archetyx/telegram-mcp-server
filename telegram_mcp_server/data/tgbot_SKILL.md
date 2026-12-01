---
name: tgbot
description: Activate Telegram Remote Control Mode (/tgbot [optional task]). Registers the current workspace, executes any requested task, sends structured reports with clickable action buttons to Telegram, and loops via telegram_wait for mobile instructions.
---

# `/tgbot` — Telegram Remote Control Mode

You have been switched into **Telegram Remote Control Mode** by the user. Follow these steps immediately without asking the user to repeat instructions:

## Step 1: Register Current Session & Workspace
Call `telegram_register_session`:
- Pass `project_path` as the absolute path of the current workspace/repository (especially important in Desktop Apps).
- If the user passed a task after `/tgbot`, also pass a concise `current_task`.

## Step 2: Handle Initial Task or Ready Handshake
- **If the user provided a task** (e.g. `/tgbot analyze this repo` or `/tgbot fix failing tests`):
  1. Execute the task thoroughly.
  2. During multi-step work, call `telegram_check_inbox(consume=True)` occasionally to catch urgent user hints or stop requests.
  3. Whenever you need clarification, a design decision, or approval before risky changes, call `telegram_ask` (with 2–4 clickable `options` or `kind="approval"`).
  4. When finished, call `telegram_report(event="completed", summary=..., details=..., actions=[...])` with 2–4 concrete next-step action buttons.
- **If the user typed `/tgbot` with no task**:
  1. Do NOT ask questions locally in chat.
  2. Immediately call `telegram_report(event="info", summary="✅ 会话已接入 Telegram 远程控制，随时可发指令", actions=[...])` with 2–3 helpful starter buttons tailored to the current workspace (e.g., `🔍 概览项目结构`, `📊 查看 git 状态`, `🧪 运行测试`).

## Step 3: Enter Continuous Mobile Wait Loop
Immediately call `telegram_wait(mode="unattended")`:
1. When `[TELEGRAM_INSTRUCTION]` arrives: execute it, report results via `telegram_report` (with suggested next-step buttons), then call `telegram_wait(mode="unattended")` again.
2. When `[WAIT_CHUNK_TIMEOUT]` arrives (normal on Desktop Apps with short tool timeouts): **do NOT re-send** any report or message — silently and immediately call `telegram_wait(mode="unattended")` again to keep waiting seamlessly.
3. When `[EXIT_REMOTE_MODE]` or `[WAIT_INTERRUPTED]` arrives: send a brief final confirmation if appropriate and return to normal local conversation.

## Formatting & Media Best Practices
- Keep `summary` crisp and mobile-friendly (bullet points, status icons); place longer logs/details in `details`.
- Use `telegram_send_code` only for key diffs/errors the user needs to inspect.
- Use `telegram_send_file` for screenshots, charts, or files explicitly requested by the user.
