"""Tests for TelegramBotHub private auth, secret guardrails, polls, HTML preservation, and albums."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from telegram_mcp_server.bot import TelegramBotHub, resolve_safe_workspace_path
from telegram_mcp_server.config import Settings
from telegram_mcp_server.storage import StateStore


def _make_update(
    *,
    chat_id: int = 1001,
    user_id: int = 1001,
    chat_type: str = "private",
    text: str = "",
    reply_to_mid: int | None = None,
    callback_data: str | None = None,
    callback_message_text: str = "Original notification",
    callback_message_html: str | None = None,
    callback_reply_markup: Any = None,
    media_group_id: str | None = None,
    photo_unique_id: str | None = None,
    caption: str | None = None,
):
    photos = None
    if photo_unique_id:
        photos = [SimpleNamespace(file_id=f"fid_{photo_unique_id}", file_unique_id=photo_unique_id)]

    msg = SimpleNamespace(
        text=text,
        caption=caption,
        photo=photos,
        document=None,
        media_group_id=media_group_id,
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
            edit_message_reply_markup=AsyncMock(),
            message=SimpleNamespace(
                text=callback_message_text,
                text_html=callback_message_html,
                reply_markup=callback_reply_markup,
            ),
        )
    return SimpleNamespace(
        effective_chat=SimpleNamespace(id=chat_id, type=chat_type),
        effective_user=SimpleNamespace(id=user_id),
        message=msg,
        callback_query=query,
    )


def _make_context(args: list[str] | None = None):
    async def _fake_download(dest: str) -> None:
        Path(dest).write_bytes(b"fake-image-bytes")

    tg_file = SimpleNamespace(download_to_drive=AsyncMock(side_effect=_fake_download))
    return SimpleNamespace(
        args=args or [], bot=SimpleNamespace(get_file=AsyncMock(return_value=tg_file))
    )


def test_resolve_safe_workspace_path_blocks_traversal_and_secrets(tmp_path: Path):
    proj = tmp_path / "project"
    proj.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("top-secret", encoding="utf-8")
    good = proj / "src" / "app.py"
    good.parent.mkdir()
    good.write_text("print('ok')", encoding="utf-8")
    dotenv = proj / ".env"
    dotenv.write_text("API_KEY=123", encoding="utf-8")
    pem = proj / "private.key"
    pem.write_text("KEY", encoding="utf-8")

    assert resolve_safe_workspace_path(str(proj), "src/app.py") == good.resolve()
    assert resolve_safe_workspace_path(str(proj), "../secret.txt") is None
    assert resolve_safe_workspace_path(str(proj), "/etc/passwd") is None
    assert resolve_safe_workspace_path(str(proj), ".env") is None
    assert resolve_safe_workspace_path(str(proj), "private.key") is None


async def test_bot_rejects_unauthorized_users_and_all_group_chats(tmp_path: Path):
    settings = Settings(bot_token="123:test", user_id="1001", chat_id="1001")
    store = StateStore(tmp_path / "state.db")
    hub = TelegramBotHub(settings, store)

    # Stranger private chat rejected
    evil_update = _make_update(chat_id=9999, user_id=9999, text="steal data")
    await hub.cmd_sessions(evil_update, _make_context())
    await hub.handle_text(evil_update, _make_context())
    evil_update.message.reply_text.assert_not_awaited()

    # Group / Supergroup message rejected EVEN IF sent by user_id=1001!
    grp_update = _make_update(chat_id=-100555666, user_id=1001, chat_type="supergroup", text="hi")
    await hub.cmd_sessions(grp_update, _make_context())
    await hub.handle_text(grp_update, _make_context())
    grp_update.message.reply_text.assert_not_awaited()


async def test_swipe_reply_html_preservation_url_retention_and_multiselect_poll(tmp_path: Path):
    settings = Settings(bot_token="123:test", user_id="1001", chat_id="1001")
    store = StateStore(tmp_path / "state.db")
    hub = TelegramBotHub(settings, store)

    store.upsert_session(
        "agy-web-11",
        client_type="antigravity-app",
        chat_id="1001",
        pid=os.getpid(),
        status="waiting",
    )
    store.upsert_session(
        "claude-api-22",
        client_type="claude-code",
        chat_id="1001",
        pid=os.getpid(),
        status="waiting",
    )
    store.record_message_route(5050, "1001", "claude-api-22", question_id="q_99")

    # Swipe-reply routes directly to claude-api-22 with question_id=q_99
    upd = _make_update(chat_id=1001, user_id=1001, text="Use PostgreSQL", reply_to_mid=5050)
    await hub.handle_text(upd, _make_context())
    popped = store.pop_inbox("claude-api-22", question_id="q_99")
    assert popped is not None and popped.content == "Use PostgreSQL"
    assert store.count_pending("agy-web-11") == 0

    # Action button click preserves `text_html` (`<b>`, `<code>`) AND keeps URL link buttons intact!
    store.create_action("btn1", "agy-web-11", "💡 Run linter", "ruff check .", question_id="q_10")
    existing_kb = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("💡 Run linter", callback_data="act:btn1")],
            [InlineKeyboardButton("🌐 Preview Staging", url="https://staging.example.com")],
        ]
    )
    cb1 = _make_update(
        callback_data="act:btn1",
        callback_message_text="Lint check summary",
        callback_message_html="✅ <b>Lint check</b> in <code>app.py</code>",
        callback_reply_markup=existing_kb,
    )
    await hub.handle_callback(cb1, _make_context())
    assert store.pop_inbox("agy-web-11").content == "ruff check ."
    edited_html = cb1.callback_query.edit_message_text.call_args.args[0]
    edited_kb = cb1.callback_query.edit_message_text.call_args.kwargs["reply_markup"]
    assert "<b>Lint check</b>" in edited_html and "<code>app.py</code>" in edited_html
    assert (
        edited_kb is not None
        and edited_kb.inline_keyboard[0][0].url == "https://staging.example.com"
    )

    # Multi-select poll toggle + submit
    store.create_poll(
        "q_poll1",
        "agy-web-11",
        [
            {"label": "iOS", "value": "ios", "text": "iOS Client"},
            {"label": "Android", "value": "android", "text": "Android Client"},
        ],
    )
    cb_toggle0 = _make_update(callback_data="mopt:q_poll1:0")
    await hub.handle_callback(cb_toggle0, _make_context())
    cb_toggle0.callback_query.edit_message_reply_markup.assert_awaited_once()

    cb_toggle1 = _make_update(callback_data="mopt:q_poll1:1")
    await hub.handle_callback(cb_toggle1, _make_context())

    cb_sub = _make_update(
        callback_data="msub:q_poll1",
        callback_message_html="🧭 <b>Choose platforms</b>",
    )
    await hub.handle_callback(cb_sub, _make_context())
    poll_msg = store.pop_inbox("agy-web-11", question_id="q_poll1")
    assert poll_msg is not None and poll_msg.content == "ios, android"


async def test_media_group_album_coalescing_and_pending_queue(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_MCP_HOME", str(tmp_path))
    settings = Settings(bot_token="123:test", user_id="1001", chat_id="1001")
    store = StateStore(tmp_path / "state.db")
    hub = TelegramBotHub(settings, store, media_group_window=0.08)

    store.upsert_session(
        "agy-solo", client_type="antigravity-app", chat_id="1001", pid=os.getpid(), status="waiting"
    )

    # Send 2 photos belonging to the same media_group_id -> coalesced into ONE inbox message!
    ctx = _make_context()
    p1 = _make_update(
        media_group_id="alb_1", photo_unique_id="u1", caption="Compare these 2 screens"
    )
    p2 = _make_update(media_group_id="alb_1", photo_unique_id="u2")
    await hub.handle_photo(p1, ctx)
    await hub.handle_photo(p2, ctx)
    await asyncio.sleep(0.16)

    items = store.pop_inbox_batch("agy-solo")
    assert len(items) == 1
    assert len(items[0].attachments) == 2
    assert "Compare these 2 screens" in items[0].content


async def test_bot_sessions_dashboard_interactive_ls_secret_block_and_exit(tmp_path: Path):
    proj = tmp_path / "myapp"
    proj.mkdir()
    (proj / "main.py").write_text("print('hi')\n", encoding="utf-8")
    (proj / ".env").write_text("SECRET=1\n", encoding="utf-8")

    settings = Settings(bot_token="123:test", user_id="1001", chat_id="1001")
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

    u_dash = _make_update()
    await hub.cmd_sessions(u_dash, _make_context())
    assert "codex-myapp-ab12" in u_dash.message.reply_text.call_args.args[0]

    u_use = _make_update()
    await hub.cmd_use(u_use, _make_context(["ab12"]))
    assert store.get_active_session("1001") == "codex-myapp-ab12"

    store.enqueue_message("codex-myapp-ab12", "nevermind")
    u_clear = _make_update()
    await hub.cmd_clear(u_clear, _make_context())
    assert store.count_pending("codex-myapp-ab12") == 0

    u_launch = _make_update()
    await hub.cmd_launch(u_launch, _make_context())
    assert "Antigravity" in u_launch.message.reply_text.call_args.args[0]

    # /ls shows main.py + interactive buttons, and hides `.env`!
    u_ls = _make_update()
    await hub.cmd_ls(u_ls, _make_context())
    ls_out = u_ls.message.reply_text.call_args.args[0]
    assert "main.py" in ls_out and ".env" not in ls_out
    assert u_ls.message.reply_text.call_args.kwargs["reply_markup"] is not None

    u_file = _make_update()
    await hub.cmd_file(u_file, _make_context(["main.py"]))
    assert "print('hi')" in u_file.message.reply_text.call_args.args[0]

    # /file ../outside.txt and /file .env both blocked!
    u_bad = _make_update()
    await hub.cmd_file(u_bad, _make_context(["../outside.txt"]))
    assert "安全限制" in u_bad.message.reply_text.call_args.args[0]

    u_env = _make_update()
    await hub.cmd_file(u_env, _make_context([".env"]))
    assert "拦截" in u_env.message.reply_text.call_args.args[0]

    u_exit = _make_update()
    await hub.cmd_exit(u_exit, _make_context())
    popped_exit = store.pop_inbox("codex-myapp-ab12")
    assert popped_exit is not None and popped_exit.content == "exit"

    u_close = _make_update()
    await hub.cmd_close(u_close, _make_context(["ab12"]))
    assert store.get_session("codex-myapp-ab12").status == "offline"
    popped_close = store.pop_inbox("codex-myapp-ab12")
    assert popped_close is not None and popped_close.content == "exit"
