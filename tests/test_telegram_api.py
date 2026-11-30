"""Tests for TelegramClient HTML formatting, chunking, fallback, and route recording."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

from telegram_mcp_server.storage import StateStore
from telegram_mcp_server.telegram_api import (
    TelegramClient,
    chunk_plain_text,
    escape_html,
    format_question_html,
    format_report_html,
)


def test_html_escaping_and_chunking():
    raw = "Fixed bug in `my_auth_service.py` where a < b & c > d"
    esc = escape_html(raw)
    assert "&lt;" in esc and "&amp;" in esc and "&gt;" in esc
    assert "my_auth_service.py" in esc

    big = "\n".join(f"line {i}: " + "x" * 80 for i in range(80))
    chunks = chunk_plain_text(big, max_len=1000)
    assert len(chunks) >= 5
    assert all(len(c) <= 1000 for c in chunks)


def test_format_report_and_question_html():
    msgs = format_report_html(
        "agy-app-1234",
        "completed",
        "Updated `auth_handler.py` & passed 12 tests",
        alias="backend",
        client_type="antigravity-app",
        details="Line detail " * 500,
        has_actions=True,
    )
    assert len(msgs) >= 2
    assert "backend" in msgs[0]
    assert "建议按钮" in msgs[-1]

    q_msgs = format_question_html(
        "claude-app-5678",
        "Deploy to staging?",
        kind="approval",
        has_options=True,
    )
    assert len(q_msgs) == 1
    assert "等待审批" in q_msgs[0]


async def test_send_message_records_route_and_falls_back_on_400(tmp_path: Path):
    store = StateStore(tmp_path / "state.db")
    api = TelegramClient("123:fake_token", store=store)

    req = httpx.Request("POST", "https://api.telegram.org/bot123:fake_token/sendMessage")
    resp_400 = httpx.Response(400, json={"ok": False, "description": "Bad Request"}, request=req)
    resp_ok = httpx.Response(200, json={"ok": True, "result": {"message_id": 4242}}, request=req)

    mock_post = AsyncMock(side_effect=[resp_400, resp_ok])
    with patch.object(httpx.AsyncClient, "post", mock_post):
        mid = await api.send_message(
            "9001",
            "<b>Hello</b>",
            parse_mode="HTML",
            session_id="agy-demo-1111",
            question_id="q_abc",
        )

    assert mid == 4242
    assert mock_post.call_count == 2
    # Second call stripped parse_mode
    assert "parse_mode" not in mock_post.call_args_list[1].kwargs["json"]
    # Route recorded in SQLite
    route = store.lookup_message_route(4242, "9001")
    assert route is not None
    assert route.session_id == "agy-demo-1111"
    assert route.question_id == "q_abc"
