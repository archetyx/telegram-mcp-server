"""Tests for Redesigned Pure MCP 2.x Server: 5 rich I/O tools, anti-loop safeguards, and stdio isolation."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from unittest.mock import AsyncMock

from telegram_mcp_server.config import Settings
from telegram_mcp_server.server import (
    _format_duration,
    create_mcp_server,
    detect_client_type,
    is_exit_intent,
)
from telegram_mcp_server.storage import StateStore
from telegram_mcp_server.telegram_api import TelegramClient


def _extract_text(result) -> str:
    return "\n".join(getattr(c, "text", "") for c in result.content)


def test_detect_client_type_exit_intents_and_durations():
    base = Settings()
    assert (
        detect_client_type(base, "Antigravity Desktop", parent_process="", cwd="/proj")
        == "antigravity-app"
    )
    assert (
        detect_client_type(base, "antigravity", parent_process="", cwd="/proj") == "antigravity-app"
    )
    assert (
        detect_client_type(
            base,
            "antigravity",
            parent_process="/Applications/Antigravity.app/Contents/MacOS/language_server_macos_arm",
            cwd="/",
            system="Darwin",
        )
        == "antigravity-app"
    )
    assert (
        detect_client_type(
            base,
            "antigravity",
            parent_process="/runner/bin --client 1",
            cwd="/proj",
            system="Linux",
        )
        == "antigravity-app"
    )
    assert (
        detect_client_type(base, "agy-cli", parent_process="", cwd="/proj", system="Linux")
        == "antigravity-cli"
    )
    assert detect_client_type(base, "claude-ai", parent_process="", cwd="/proj") == "claude-desktop"
    assert detect_client_type(base, "claude-code", parent_process="", cwd="/proj") == "claude-code"
    assert (
        detect_client_type(base, "Codex Desktop App", parent_process="", cwd="/proj") == "codex-app"
    )

    # Natural exit intent matching vs normal coding tasks mentioning 'exit' / '退出'
    assert is_exit_intent("退出") is True
    assert is_exit_intent("好的，退出吧！") is True
    assert is_exit_intent("ok 不用等了") is True
    assert is_exit_intent("exit") is True
    assert is_exit_intent("__EXIT_REMOTE_MODE__") is True
    assert is_exit_intent("修复退出登录页面的报错") is False
    assert is_exit_intent("fix the exit code in cli.py") is False

    assert _format_duration(0) == "0s"
    assert _format_duration(195) == "3m 15s"
    assert _format_duration(86400) == "24h"


async def test_redesigned_five_core_tools_rich_io_and_causal_ask(tmp_path: Path):
    proj = tmp_path / "proj-alpha"
    proj.mkdir()
    proj2 = tmp_path / "proj-beta"
    proj2.mkdir()
    screenshot = proj / "preview.png"
    screenshot.write_bytes(b"\x89PNG\r\n\x1a\n1")
    excel = proj / "summary.xlsx"
    excel.write_bytes(b"PK\x03\x04")
    dotenv = proj / ".env"
    dotenv.write_text("SECRET=123", encoding="utf-8")

    settings = Settings(
        bot_token="123:test",
        user_id="777",
        chat_id="777",
        session_id="agy-alpha-01",
        client_hint="antigravity-app",
        local_poll_min=0.05,
        local_poll_max=0.1,
    )
    store = StateStore(tmp_path / "state.db")
    api = TelegramClient("123:test", store=store)
    api.send_message = AsyncMock(return_value=10)
    api.send_messages = AsyncMock(return_value=[11])
    api.send_code = AsyncMock(return_value=12)
    api.send_files_bundle = AsyncMock(return_value=[13, 14])

    mcp, runtime = create_mcp_server(settings, store, api, transport_mode="stdio")

    tools = await mcp.list_tools()
    tool_names = {t.name for t in tools}
    assert tool_names == {
        "telegram_register_session",
        "telegram_report",
        "telegram_ask",
        "telegram_wait",
        "telegram_check_inbox",
    }
    for t in tools:
        assert t.annotations is not None and t.annotations.destructive_hint is False

    # 1. Register session
    res = await mcp.call_tool(
        "telegram_register_session",
        {"project_path": str(proj), "alias": "alpha", "current_task": "Refactoring"},
    )
    assert "alpha (agy-alpha-01)" in _extract_text(res)
    assert api.send_message.await_count == 1

    # 2. All-in-one rich `telegram_report`: Markdown + code + files (PNG + Excel) + URL & callback buttons
    rep = await mcp.call_tool(
        "telegram_report",
        {
            "event": "completed",
            "summary": "### Done\nUpdated `auth.py` and generated report.",
            "details": "Line detail\n" * 15,
            "code": "def login():\n    return True",
            "code_language": "python",
            "files": ["preview.png", "summary.xlsx"],
            "actions": [
                {"text": "打开预览", "url": "https://staging.example.com", "emoji": "🌐"},
                {"text": "运行测试", "action": "pytest -q", "emoji": "🧪"},
            ],
        },
    )
    rep_txt = _extract_text(rep)
    assert "files=2, buttons=2" in rep_txt
    api.send_files_bundle.assert_awaited_once()
    api.send_code.assert_awaited_once()
    # Session status returns to honest `idle` after report!
    assert store.get_session("agy-alpha-01").status == "idle"

    # Attempting to attach `.env` in `telegram_report(files=[".env"])` is blocked by security guardrail!
    blocked_rep = await mcp.call_tool(
        "telegram_report",
        {"event": "info", "summary": "leak attempt", "files": [".env"]},
    )
    assert "拦截" in _extract_text(blocked_rep)

    # 3. `telegram_ask` ignores stale pre-existing message and matches ONLY fresh/targeted reply!
    store.enqueue_message("agy-alpha-01", "OLD_STALE_CLICK_FROM_EARLIER")
    await asyncio.sleep(0.08)

    async def simulate_fresh_choice():
        await asyncio.sleep(0.1)
        store.enqueue_message("agy-alpha-01", "MIGRATE_INCREMENTAL", msg_type="choice")

    replier = asyncio.create_task(simulate_fresh_choice())
    ask_res = await mcp.call_tool(
        "telegram_ask",
        {
            "question": "Choose DB strategy:",
            "options": [
                {"text": "增量迁移", "value": "MIGRATE_INCREMENTAL", "emoji": "✅"},
                {"text": "重建库表", "value": "REBUILD", "emoji": "⚠️"},
            ],
            "multi_select": False,
            "timeout_seconds": 5,
        },
    )
    await replier
    ask_txt = _extract_text(ask_res)
    assert "MIGRATE_INCREMENTAL" in ask_txt
    assert "OLD_STALE_CLICK_FROM_EARLIER" not in ask_txt

    # Drain the leftover stale message via check_inbox
    inbox_res = await mcp.call_tool("telegram_check_inbox", {"consume": True})
    assert "OLD_STALE_CLICK_FROM_EARLIER" in _extract_text(inbox_res)

    # 4. Natural exit phrase in `telegram_wait` exits loop cleanly without dead-looping!
    store.enqueue_message("agy-alpha-01", "好的，退出吧")
    wait_res = await mcp.call_tool("telegram_wait", {"mode": "unattended", "timeout_seconds": 5})
    assert "[EXIT_REMOTE_MODE]" in _extract_text(wait_res)

    # 5. Multi-tab isolation on same project when distinct alias/session_name is passed!
    tab2 = await mcp.call_tool(
        "telegram_register_session",
        {"project_path": str(proj), "session_name": "agy-alpha-tab2", "alias": "alpha-fe"},
    )
    assert "agy-alpha-tab2" in _extract_text(tab2)
    assert len(runtime._owned_sessions) == 2

    # Separate workspace also isolates cleanly
    res_beta = await mcp.call_tool("telegram_register_session", {"project_path": str(proj2)})
    assert "proj-beta" in _extract_text(res_beta)
    assert len(runtime._owned_sessions) == 3

    await runtime.shutdown()
    assert store.get_session("agy-alpha-01").status == "offline"


async def test_legacy_tools_opt_in_and_anti_spin_breaker(tmp_path: Path):
    proj = tmp_path / "legacy-ws"
    proj.mkdir()
    (proj / "note.md").write_text("# Hello", encoding="utf-8")
    (proj / ".env").write_text("SECRET=1", encoding="utf-8")

    # Test legacy opt-in (`enable_legacy_tools=True`) + Claude Desktop bounded chunk breaker
    settings = Settings(
        bot_token="123:test",
        user_id="777",
        chat_id="777",
        session_id="desk-01",
        client_hint="claude-desktop",
        local_poll_min=0.02,
        local_poll_max=0.05,
        enable_legacy_tools=True,
    )
    store = StateStore(tmp_path / "state.db")
    api = TelegramClient("123:test", store=store)
    api.send_message = AsyncMock(return_value=1)
    api.send_messages = AsyncMock(return_value=[2])
    api.send_code = AsyncMock(return_value=3)
    api.send_file = AsyncMock(return_value=4)

    mcp, runtime = create_mcp_server(settings, store, api)
    names = {t.name for t in await mcp.list_tools()}
    assert "telegram_send_file" in names and "telegram_send_code" in names

    await mcp.call_tool("telegram_register_session", {"project_path": str(proj)})
    ok_file = await mcp.call_tool("telegram_send_file", {"file_path": "note.md"})
    assert "File sent to Telegram: note.md" in _extract_text(ok_file)

    bad_file = await mcp.call_tool("telegram_send_file", {"file_path": ".env"})
    assert "拦截" in _extract_text(bad_file)

    # Anti-spin circuit breaker: once streak reaches MAX_CLAUDE_DESKTOP_EMPTY_CHUNKS (3),
    # next timeout returns [WAIT_TIMEOUT] and marks session `idle` instead of spinning forever!
    runtime._empty_wait_streaks["desk-01"] = 3
    sess = store.get_session("desk-01")
    replies, _, _ = await runtime.wait_for_reply(sess, None, timeout_seconds=0.08)
    assert replies == []
    wait_stop = await mcp.call_tool("telegram_wait", {"timeout_seconds": 5})
    assert "[WAIT_TIMEOUT]" in _extract_text(wait_stop)
    assert store.get_session("desk-01").status == "idle"

    await runtime.shutdown()


async def test_real_stdio_mcp_single_session_and_cross_restart_resume(tmp_path: Path):
    """End-to-end stdio test verifying 5 clean tools, session stability, and cross-restart resume."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from mcp.types import Implementation

    proj = tmp_path / "my-workspace"
    proj.mkdir()

    env = dict(os.environ)
    env["TELEGRAM_MCP_HOME"] = str(tmp_path)
    env["TELEGRAM_BOT_TOKEN"] = "123456:fake-token-for-local-test"
    env["TELEGRAM_USER_ID"] = "7021932416"
    env["TELEGRAM_CHAT_ID"] = "7021932416"
    env["TELEGRAM_LOCAL_POLL_MIN"] = "0.05"
    env["TELEGRAM_LOCAL_POLL_MAX"] = "0.1"
    env.pop("TELEGRAM_CLIENT", None)
    env.pop("TELEGRAM_SESSION", None)

    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "telegram_mcp_server", "serve", "--no-bot"],
        env=env,
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(
            read,
            write,
            client_info=Implementation(name="antigravity", version="2.0.0"),
        ) as session:
            init = await session.initialize()
            assert init.server_info.name == "telegram"

            tools = await session.list_tools()
            names = {t.name for t in tools.tools}
            assert names == {
                "telegram_register_session",
                "telegram_report",
                "telegram_ask",
                "telegram_wait",
                "telegram_check_inbox",
            }

            r1 = await session.call_tool(
                "telegram_register_session",
                {"project_path": str(proj), "alias": "myws"},
            )
            t1 = _extract_text(r1)
            assert "client_type: antigravity-app" in t1

            res = await session.read_resource("telegram://sessions")
            all_sessions = json.loads(res.contents[0].text)
            assert len(all_sessions) == 1
            sid = all_sessions[0]["session_id"]

            r3 = await session.call_tool("telegram_check_inbox", {"consume": True})
            assert "[INBOX_EMPTY]" in _extract_text(r3) and sid in _extract_text(r3)

            # Burst of 2 messages coalesced cleanly on wakeup!
            store = StateStore(tmp_path / "state.db")
            store.enqueue_message(sid, "第一步：检查目录")
            store.enqueue_message(sid, "第二步：汇报摘要")
            r5 = await session.call_tool(
                "telegram_wait", {"mode": "unattended", "timeout_seconds": 5}
            )
            t5 = _extract_text(r5)
            assert "第一步：检查目录" in t5 and "第二步：汇报摘要" in t5

    # Reconnect resumes the exact same session ID without creating duplicates
    async with stdio_client(params) as (read2, write2):
        async with ClientSession(
            read2,
            write2,
            client_info=Implementation(name="antigravity", version="2.0.0"),
        ) as session2:
            await session2.initialize()
            r_resumed = await session2.call_tool(
                "telegram_register_session", {"project_path": str(proj)}
            )
            assert f"- session_id: {sid}" in _extract_text(r_resumed)
            store = StateStore(tmp_path / "state.db")
            assert len(store.list_sessions(include_offline=True)) == 1
