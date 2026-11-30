---
name: telegram-remote-control
description: Use when the user asks to report progress to Telegram, enter unattended/remote-control mode, ask for mobile approval/decisions, or coordinate tasks from their phone via Telegram MCP Server.
---

# Telegram Remote Control Workflow

When the user enables Telegram remote control, unattended mode, or mobile reporting:

## 1. Register Workspace First (Especially in Desktop Apps)
Call `telegram_register_session(project_path="<actual workspace absolute path>")` so Telegram shows the real project directory and enables `/file` and `/ls` browsing cleanly.

## 2. Reporting Milestones (`telegram_report`)
After finishing a task or meaningful milestone, call `telegram_report`:
- Choose `event`: `completed`, `progress`, `error`, or `info`.
- Keep `summary` concise and structured (bullet points, key outcomes, test status).
- Put longer file lists, logs, or analysis in `details`.
- Include 2-4 concrete next-step `actions` buttons whenever helpful (e.g., fix errors, run tests, proceed to next module).

## 3. Asking Decisions & Approvals (`telegram_ask`)
Whenever you need clarification, an architectural choice, or permission for a risky action, call `telegram_ask`:
- `kind="question"` for open questions
- `kind="decision"` with 2-4 `options` for design choices
- `kind="approval"` for explicit Approve/Reject gates
- `telegram_ask` sends the message AND waits for the answer atomically.

## 4. Staying in Remote Control Loop (`telegram_wait`)
In unattended / remote-control mode:
1. Execute the task.
2. Periodically call `telegram_check_inbox(consume=True)` during long tasks to catch mid-flight user instructions or `stop`.
3. Report results via `telegram_report`.
4. Immediately call `telegram_wait(mode="unattended")` to receive the next instruction.
5. **Important for Desktop Apps**: If `telegram_wait` or `telegram_ask` returns `[WAIT_CHUNK_TIMEOUT]`, do **NOT** re-send the report or question. Simply call `telegram_wait` again immediately to continue waiting cleanly across client tool-timeout boundaries.
6. When `[EXIT_REMOTE_MODE]` is returned, stop looping and return to normal local conversation.

## 5. Sharing Code & Files
- Use `telegram_send_code` only for key diffs, errors, or snippets the user needs to inspect.
- Use `telegram_send_file` for screenshots, charts, or files the user explicitly requested.
