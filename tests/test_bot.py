"""Tests for TelegramBotHub mobile control center, security, routing, and commands."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from telegram_mcp_server.bot import TelegramBotHub, resolve_safe_workspace_path
from telegram_mcp_server.config import Settings
from telegram_mcp_server.storage import StateStore


def _make_update(
    *,
    chat_id: int = 1001,
    user_id: int = 1001,
    text: str = "",
    reply_to_mid: int | None = None,
    callback_data: str | None = None,
    callback_message_text: str = "Original notification",
):
    msg = SimpleNamespace(
        text=text,
        caption=None,
        reply_text=AsyncMock(),
        reply_document=AsyncMock(),
        set_reaction=AsyncMock(),
        reply_to_message=(SimpleNamespace(message_id=reply_to_mid) if reply_to_mid else None),
    )
    query = None
    if callback_data is not None:
        query = SimpleNamespace(
            data=callback_data,
            answer=AsyncMock(),
            edit_message_text=AsyncMock(),
            message=SimpleNamespace(text=callback_message_text),
        )
    return SimpleNamespace(
        effective_chat=SimpleNamespace(id=chat_id),
        effective_user=SimpleNamespace(id=user_id),
        message=msg,
        callback_query=query,
    )


def _make_context(args: list[str] | None = None):
    return SimpleNamespace(args=args or [], bot=SimpleNamespace(get_file=AsyncMock()))


def test_resolve_safe_workspace_path_blocks_traversal(tmp_path: Path):
    proj = tmp_path / "project"
    proj.mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("top-secret", encoding="utf-8")
    good = proj / "src" / "app.py"
    good.parent.mkdir()
    good.write_text("print('ok')", encoding="utf-8")

    assert resolve_safe_workspace_path(str(proj), "src/app.py") == good.resolve()
    assert resolve_safe_workspace_path(str(proj), "../secret.txt") is None
    assert resolve_safe_workspace_path(str(proj), "/etc/passwd") is None


async def test_bot_rejects_unauthorized_users(tmp_path: Path):
    settings = Settings(bot_token="123:test", chat_id="1001", allowed_chat_ids=("1001",))
    store = StateStore(tmp_path / "state.db")
    hub = TelegramBotHub(settings, store)

    evil_update = _make_update(chat_id=9999, user_id=9999, text="steal data")
    await hub.cmd_sessions(evil_update, _make_context())
    await hub.handle_text(evil_update, _make_context())
    evil_update.message.reply_text.assert_not_awaited()

    evil_cb = _make_update(chat_id=9999, user_id=9999, callback_data="dash:refresh")
    await hub.handle_callback(evil_cb, _make_context())
    evil_cb.callback_query.answer.assert_not_awaited()


async def test_bot_swipe_reply_routing_and_action_buttons(tmp_path: Path):
    settings = Settings(bot_token="123:test", chat_id="1001", allowed_chat_ids=("1001",))
    store = StateStore(tmp_path / "state.db")
    hub = TelegramBotHub(settings, store)

    store.upsert_session(
        "agy-web-11", client_type="antigravity-app", chat_id="1001", pid=os.getpid(), status="waiting"
    )
    store.upsert_session(
        "claude-api-22", client_type="claude-code", chat_id="1001", pid=os.getpid(), status="waiting"
    )
    store.record_message_route(5050, "1001", "claude-api-22", question_id="q_99")

    # Swipe-reply routes directly to claude-api-22 with question_id=q_99
    upd = _make_update(chat_id=1001, user_id=1001, text="Use PostgreSQL", reply_to_mid=5050)
    await hub.handle_text(upd, _make_context())

    popped = store.pop_inbox("claude-api-22", question_id="q_99")
    assert popped is not None
    assert popped.content == "Use PostgreSQL"
    assert popped.reply_to_question_id == "q_99"
    assert store.count_pending("agy-web-11") == 0

    # Dynamic action button preserves original text and prevents double execution
    store.create_action("btn1", "agy-web-11", "💡 Run linter", "ruff check .", question_id="q_10")
    cb1 = _make_update(callback_data="act:btn1", callback_message_text="✅ Lint check summary")
    await hub.handle_callback(cb1, _make_context())
    assert store.pop_inbox("agy-web-11").content == "ruff check ."
    edited_text = cb1.callback_query.edit_message_text.call_args.args[0]
    assert "Lint check summary" in edited_text
    assert "Run linter" in edited_text

    # Second click on same button is rejected cleanly
    cb2 = _make_update(callback_data="act:btn1")
    await hub.handle_callback(cb2, _make_context())
    assert store.count_pending("agy-web-11") == 0


async def test_bot_sessions_dashboard_file_ls_clear_launch(tmp_path: Path):
    proj = tmp_path / "myapp"
    proj.mkdir()
    (proj / "main.py").write_text("print('hi')\n", encoding="utf-8")

    settings = Settings(bot_token="123:test", chat_id="1001", allowed_chat_ids=("1001",))
    store = StateStore(tmp_path / "state.db")
    hub = TelegramBotHub(settings, store)

    store.upsert_session(
        "codex-myapp-ab12",
        client_type="codex-app",
        project_path=str(proj),
        chat_id="1001",
        pid=os.getpid(),
        status="waiting",
    )

    # /sessions
    u_dash = _make_update()
    await hub.cmd_sessions(u_dash, _make_context())
    assert "codex-myapp-ab12" in u_dash.message.reply_text.call_args.args[0]

    # /use ab12 (suffix resolution)
    u_use = _make_update()
    await hub.cmd_use(u_use, _make_context(["ab12"]))
    assert store.get_active_session("1001") == "codex-myapp-ab12"

    # /clear drains queued messages
    store.enqueue_message("codex-myapp-ab12", "nevermind")
    u_clear = _make_update()
    await hub.cmd_clear(u_clear, _make_context())
    assert store.count_pending("codex-myapp-ab12") == 0

    # /launch prints safe manual launch instructions
    u_launch = _make_update()
    await hub.cmd_launch(u_launch, _make_context())
    assert "Antigravity" in u_launch.message.reply_text.call_args.args[0]

    # /ls & /file
    u_ls = _make_update()
    await hub.cmd_ls(u_ls, _make_context())
    assert "main.py" in u_ls.message.reply_text.call_args.args[0]

    u_file = _make_update()
    await hub.cmd_file(u_file, _make_context(["main.py"]))
    assert "print('hi')" in u_file.message.reply_text.call_args.args[0]

    # /file ../outside.txt blocked
    u_bad = _make_update()
    await hub.cmd_file(u_bad, _make_context(["../outside.txt"]))
    assert "安全限制" in u_bad.message.reply_text.call_args.args[0]

    # /exit delivers 'exit' without removing session
    u_exit = _make_update()
    await hub.cmd_exit(u_exit, _make_context())
    popped_exit = store.pop_inbox("codex-myapp-ab12")
    assert popped_exit is not None and popped_exit.content == "exit"

    # /close on live session delivers 'exit' and marks offline (keeps message readable!)
    u_close = _make_update()
    await hub.cmd_close(u_close, _make_context(["ab12"]))
    assert store.get_session("codex-myapp-ab12").status == "offline"
    popped_close = store.pop_inbox("codex-myapp-ab12")
    assert popped_close is not None and popped_close.content == "exit"

