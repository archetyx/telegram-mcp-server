"""Tests for Next-Gen Pure MCP 2.x Server tools, prompts, and resources."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from unittest.mock import AsyncMock

from telegram_mcp_server.config import Settings
from telegram_mcp_server.server import create_mcp_server, detect_client_type
from telegram_mcp_server.storage import StateStore
from telegram_mcp_server.telegram_api import TelegramClient


def _extract_text(result) -> str:
    return "\n".join(getattr(c, "text", "") for c in result.content)


def test_detect_client_type():
    base = Settings()
    assert detect_client_type(base, "Antigravity Desktop") == "antigravity-app"
    assert detect_client_type(base, "agy-cli") == "antigravity-cli"
    assert detect_client_type(base, "claude-ai") == "claude-desktop"
    assert detect_client_type(base, "claude-code") == "claude-code"
    assert detect_client_type(base, "codex-cli") == "codex-cli"
    assert detect_client_type(base, "Codex Desktop App") == "codex-app"
    assert detect_client_type(Settings(client_hint="antigravity-app"), "unknown") == "antigravity-app"


async def test_mcp_server_tools_prompts_and_resources(tmp_path: Path):
    proj = tmp_path / "proj-alpha"
    proj.mkdir()
    sample_file = proj / "hello.txt"
    sample_file.write_text("hello world", encoding="utf-8")

    settings = Settings(
        bot_token="123:test",
        chat_id="777",
        allowed_chat_ids=("777",),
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
    api.send_file = AsyncMock(return_value=13)

    mcp, runtime = create_mcp_server(settings, store, api)

    tools = await mcp.list_tools()
    tool_names = {t.name for t in tools}
    assert tool_names == {
        "telegram_register_session",
        "telegram_report",
        "telegram_ask",
        "telegram_wait",
        "telegram_check_inbox",
        "telegram_send_code",
        "telegram_send_file",
        "telegram_session_info",
    }

    prompts = await mcp.list_prompts()
    assert any(p.name == "remote_control" for p in prompts)
    resources = await mcp.list_resources()
    assert any(str(r.uri) == "telegram://sessions" for r in resources)

    # 1. Register session with Desktop workspace path + alias
    res = await mcp.call_tool(
        "telegram_register_session",
        {"project_path": str(proj), "alias": "alpha", "current_task": "Refactoring"},
    )
    txt = _extract_text(res)
    assert "alpha (agy-alpha-01)" in txt
    assert "recommended_wait_chunk_sec: 50" in txt  # Desktop-safe chunk default!

    # 2. Report with dynamic action buttons -> actions stored in SQLite
    rep = await mcp.call_tool(
        "telegram_report",
        {
            "event": "completed",
            "summary": "Tests passing",
            "details": "15/15 green",
            "actions": [{"text": "Deploy", "action": "Run deploy script", "emoji": "🚀"}],
        },
    )
    assert "buttons=1" in _extract_text(rep)
    api.send_messages.assert_awaited()

    # 3. Atomic telegram_ask -> concurrent reply wakes it immediately
    async def simulate_user_reply():
        await asyncio.sleep(0.1)
        store.enqueue_message("agy-alpha-01", "APPROVED", msg_type="approval")

    replier = asyncio.create_task(simulate_user_reply())
    ask_res = await mcp.call_tool(
        "telegram_ask",
        {"question": "Proceed with DB migration?", "kind": "approval", "timeout_seconds": 5},
    )
    await replier
    assert "[TELEGRAM_REPLY]" in _extract_text(ask_res)
    assert "APPROVED" in _extract_text(ask_res)

    # 4. Non-blocking telegram_check_inbox
    store.enqueue_message("agy-alpha-01", "Remember to check edge cases")
    inbox_res = await mcp.call_tool("telegram_check_inbox", {"consume": True})
    assert "Remember to check edge cases" in _extract_text(inbox_res)
    empty_res = await mcp.call_tool("telegram_check_inbox", {"consume": True})
    assert "[INBOX_EMPTY]" in _extract_text(empty_res)

    # 5. telegram_wait exit detection
    store.enqueue_message("agy-alpha-01", "退出")
    wait_res = await mcp.call_tool("telegram_wait", {"mode": "unattended", "timeout_seconds": 5})
    assert "[EXIT_REMOTE_MODE]" in _extract_text(wait_res)

    # 6. send_code, send_file, session_info (with read-only peer count)
    code_res = await mcp.call_tool("telegram_send_code", {"code": "print(1)", "language": "python"})
    assert "Code snippet sent" in _extract_text(code_res)

    file_res = await mcp.call_tool("telegram_send_file", {"file_path": "hello.txt"})
    assert "File sent to Telegram: hello.txt" in _extract_text(file_res)

    store.upsert_session(
        "claude-peer-02", client_type="claude-code", chat_id="777", pid=os.getpid(), status="waiting"
    )
    info_res = await mcp.call_tool(
        "telegram_session_info", {"token_used": 1000, "token_total": 10000}
    )
    parsed_info = json.loads(_extract_text(info_res))
    assert parsed_info["session"]["session_id"] == "agy-alpha-01"
    assert parsed_info["peer_count"] == 1

    await runtime.shutdown()
    assert store.get_session("agy-alpha-01").status == "offline"


async def test_wait_chunk_timeout_message(tmp_path: Path):
    settings = Settings(
        bot_token="123:test",
        chat_id="777",
        allowed_chat_ids=("777",),
        session_id="desk-01",
        client_hint="claude-desktop",
        local_poll_min=0.05,
        local_poll_max=0.05,
    )
    store = StateStore(tmp_path / "state.db")
    api = TelegramClient("123:test", store=store)
    api.send_message = AsyncMock(return_value=1)
    api.send_messages = AsyncMock(return_value=[2])
    _mcp, runtime = create_mcp_server(settings, store, api)

    sess = await runtime.ensure_session(None, announce=False)
    msg, elapsed, interrupted = await runtime.wait_for_reply(sess, None, timeout_seconds=0.15)
    assert msg is None
    assert not interrupted
    assert elapsed >= 0.1
    assert store.get_session("desk-01").status == "waiting"

    await runtime.shutdown()


async def test_real_stdio_mcp_handshake_and_client_detection(tmp_path: Path):
    """Spawn the real CLI over stdio and verify MCP 2.x handshake + pure 8-tool surface."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from mcp.types import Implementation

    env = dict(os.environ)
    env["TELEGRAM_MCP_HOME"] = str(tmp_path)
    env["TELEGRAM_BOT_TOKEN"] = ""
    env["TELEGRAM_CHAT_ID"] = ""
    env.pop("TELEGRAM_CLIENT", None)

    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "telegram_mcp_server", "serve", "--no-bot"],
        env=env,
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(
            read,
            write,
            client_info=Implementation(name="Antigravity Desktop App", version="2.0.0"),
        ) as session:
            init = await session.initialize()
            assert init.server_info.name == "telegram"
            assert init.server_info.version == "2.0.0"
            assert init.instructions

            tools = await session.list_tools()
            names = {t.name for t in tools.tools}
            assert len(names) == 8
            assert "telegram_report" in names
            assert "telegram_ask" in names
            assert "telegram_wait" in names
            assert "telegram_manage_sessions" not in names

            prompts = await session.list_prompts()
            prompt_names = {p.name for p in prompts.prompts}
            assert {"tgbot", "remote_control"}.issubset(prompt_names)

            resources = await session.list_resources()
            assert any(str(r.uri) == "telegram://sessions" for r in resources.resources)

            res = await session.read_resource("telegram://sessions")
            assert json.loads(res.contents[0].text) == []
