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


def test_detect_client_type_and_wait_chunks():
    base = Settings()
    # Explicit names (with non-root cwd and empty parent so host OS doesn't interfere)
    assert detect_client_type(base, "Antigravity Desktop", parent_process="", cwd="/proj") == "antigravity-app"
    assert detect_client_type(base, "antigravity", parent_process="", cwd="/proj") == "antigravity-app"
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
        detect_client_type(base, "agy", parent_process="", cwd="/", system="Darwin")
        == "antigravity-app"
    )
    assert detect_client_type(base, "agy-cli", parent_process="", cwd="/proj", system="Linux") == "antigravity-cli"
    assert detect_client_type(base, "claude-ai", parent_process="", cwd="/proj") == "claude-desktop"
    assert detect_client_type(base, "claude-code", parent_process="", cwd="/proj") == "claude-code"
    assert detect_client_type(base, "codex-cli", parent_process="", cwd="/proj") == "codex-cli"
    assert detect_client_type(base, "Codex Desktop App", parent_process="", cwd="/proj") == "codex-app"
    assert detect_client_type(Settings(client_hint="antigravity-app"), "unknown") == "antigravity-app"

    # Wait defaults by client surface (24h persistent wait on Coding Apps & CLIs, 50s on Claude Desktop)
    assert base.get_default_wait_seconds("antigravity-app") == 86400
    assert base.get_default_wait_seconds("codex-app") == 86400
    assert base.get_default_wait_seconds("claude-desktop") == 50
    assert base.get_default_wait_seconds("antigravity-cli") == 86400
    assert base.get_default_wait_seconds("claude-code") == 86400

    # Human-readable progress duration formatting
    from telegram_mcp_server.server import _format_duration

    assert _format_duration(0) == "0s"
    assert _format_duration(45) == "45s"
    assert _format_duration(180) == "3m"
    assert _format_duration(195) == "3m 15s"
    assert _format_duration(3600) == "1h"
    assert _format_duration(3900) == "1h 05m"
    assert _format_duration(86400) == "24h"
    assert _format_duration(604800) == "7d"


async def test_mcp_server_tools_prompts_and_resources(tmp_path: Path):
    proj = tmp_path / "proj-alpha"
    proj.mkdir()
    proj2 = tmp_path / "proj-beta"
    proj2.mkdir()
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

    mcp, runtime = create_mcp_server(settings, store, api, transport_mode="stdio")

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
    # Every tool must explicitly declare destructive_hint=False
    for t in tools:
        assert t.annotations is not None
        assert t.annotations.destructive_hint is False

    prompts = await mcp.list_prompts()
    assert [p.name for p in prompts] == ["tgbot"]

    # Check non-blocking `/tgbot once <task>` prompt
    once_prompt = await mcp.get_prompt("tgbot", {"task": "once check git status"})
    assert "DO NOT call `telegram_wait`" in once_prompt.messages[0].content.text

    resources = await mcp.list_resources()
    assert any(str(r.uri) == "telegram://sessions" for r in resources)

    # 1. Register session with Desktop workspace path + alias
    res = await mcp.call_tool(
        "telegram_register_session",
        {"project_path": str(proj), "alias": "alpha", "current_task": "Refactoring"},
    )
    txt = _extract_text(res)
    assert "alpha (agy-alpha-01)" in txt
    assert "- session_id: agy-alpha-01" in txt
    assert "recommended_wait_chunk_sec: 86400" in txt  # 24h persistent wait on Antigravity App!
    assert api.send_message.await_count == 1  # Single silent registration notice

    # Calling register_session again for the SAME workspace updates in place (no duplicate notice!)
    await mcp.call_tool("telegram_register_session", {"project_path": str(proj), "current_task": "Updated"})
    assert len(store.list_sessions(include_offline=True)) == 1
    assert api.send_message.await_count == 1

    # 2. Report with dynamic action buttons -> actions stored in SQLite (no extra registration notice!)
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
    assert api.send_message.await_count == 1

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

    # 7. Explicit registration of a SECOND distinct workspace on shared stdio creates an isolated session
    res2 = await mcp.call_tool("telegram_register_session", {"project_path": str(proj2)})
    assert "proj-beta" in _extract_text(res2)
    assert len(runtime._owned_sessions) == 2

    # Passing project_path of proj1 routes back to agy-alpha-01 without creating a 3rd session!
    res1_again = await mcp.call_tool("telegram_register_session", {"project_path": str(proj)})
    assert "agy-alpha-01" in _extract_text(res1_again)
    assert len(runtime._owned_sessions) == 2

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


async def test_real_stdio_mcp_single_session_across_multiple_tool_calls(tmp_path: Path):
    """End-to-end stdio regression test for mcp>=2.0 per-request ctx.session churn.

    Verifies that sequential tool calls over ONE real stdio connection (register ->
    session_info -> check_inbox -> wait) stay bound to ONE single session with
    `client_type='antigravity-app'`, 24h persistent wait default (`86400`), and
    preserved `project_path`, AND that restarting a new stdio server for the same
    workspace resumes that exact same session ID without creating duplicates.
    """
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from mcp.types import Implementation

    proj = tmp_path / "my-workspace"
    proj.mkdir()

    env = dict(os.environ)
    env["TELEGRAM_MCP_HOME"] = str(tmp_path)
    env["TELEGRAM_BOT_TOKEN"] = "123456:fake-token-for-local-test"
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
            assert init.server_info.version == "2.0.0"

            tools = await session.list_tools()
            names = {t.name for t in tools.tools}
            assert len(names) == 8
            assert "telegram_manage_sessions" not in names

            prompts = await session.list_prompts()
            assert [p.name for p in prompts.prompts] == ["tgbot"]

            # Call 1: register workspace
            r1 = await session.call_tool(
                "telegram_register_session",
                {"project_path": str(proj), "alias": "myws"},
            )
            t1 = _extract_text(r1)
            assert "client_type: antigravity-app" in t1
            assert "recommended_wait_chunk_sec: 86400" in t1

            # Call 2: telegram_session_info (no project_path passed!)
            r2 = await session.call_tool("telegram_session_info", {"send_to_telegram": False})
            info = json.loads(_extract_text(r2))
            sid = info["session"]["session_id"]
            assert info["session"]["client_type"] == "antigravity-app"
            assert info["session"]["project_path"] == str(proj.resolve())
            assert info["peer_count"] == 0

            # Call 3: telegram_check_inbox (must stay on same session!)
            r3 = await session.call_tool("telegram_check_inbox", {"consume": True})
            assert "[INBOX_EMPTY]" in _extract_text(r3)
            assert sid in _extract_text(r3)

            # Call 4: verify ONLY ONE session exists in SQLite state store!
            res = await session.read_resource("telegram://sessions")
            all_sessions = json.loads(res.contents[0].text)
            assert len(all_sessions) == 1
            assert all_sessions[0]["session_id"] == sid

            # Call 5: enqueue reply via shared StateStore -> telegram_wait wakes up with pinned session_id!
            store = StateStore(tmp_path / "state.db")
            store.enqueue_message(sid, "查看项目结构")
            r5 = await session.call_tool(
                "telegram_wait", {"mode": "unattended", "timeout_seconds": 5}
            )
            t5 = _extract_text(r5)
            assert "[TELEGRAM_INSTRUCTION]" in t5
            assert "查看项目结构" in t5
            assert f"session_id='{sid}'" in t5

            assert len(store.list_sessions(include_offline=True)) == 1

    # Simulate client reconnect / restart: a BRAND NEW stdio process for the same workspace
    # MUST resume the exact same `sid` instead of minting a duplicate!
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
