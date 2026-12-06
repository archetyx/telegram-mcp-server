"""Tests for TelegramClient Markdown->HTML conversion, expandable details, media albums, retries, and redaction."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from telegram_mcp_server.storage import StateStore
from telegram_mcp_server.telegram_api import (
    TelegramClient,
    build_inline_keyboard_rows,
    chunk_plain_text,
    escape_html,
    format_question_html,
    format_report_html,
    markdown_to_telegram_html,
)


def test_markdown_to_telegram_html_and_safety():
    raw = (
        "### Build Summary\n"
        "**Passed** in `src/auth.py` where a < b & c > d.\n"
        "Preview: [Staging App](https://staging.example.com/app?a=1&b=2)\n"
        "```python\n"
        "if x < 10:\n"
        "    print('ok')\n"
        "```"
    )
    rendered = markdown_to_telegram_html(raw)
    assert "<b>Build Summary</b>" in rendered
    assert "<b>Passed</b>" in rendered
    assert "<code>src/auth.py</code>" in rendered
    assert "a &lt; b &amp; c &gt; d" in rendered
    assert '<a href="https://staging.example.com/app?a=1&amp;b=2">Staging App</a>' in rendered
    assert '<pre><code class="language-python">if x &lt; 10:' in rendered

    big = "\n".join(f"line {i}: " + "x" * 80 for i in range(80))
    chunks = chunk_plain_text(big, max_len=1000)
    assert len(chunks) >= 5 and all(len(c) <= 1000 for c in chunks)
    assert "&lt;" in escape_html("<tag>")


def test_expandable_details_and_smart_button_grid():
    # Medium details (>280 chars) fit in ONE message using <blockquote expandable>!
    msgs = format_report_html(
        "agy-app-1234",
        "completed",
        "Updated `auth_handler.py` & passed **12 tests**",
        alias="backend",
        client_type="antigravity-app",
        details="Detailed step log line\n" * 20,
        has_actions=True,
    )
    assert len(msgs) == 1
    assert "<blockquote expandable>" in msgs[0]
    assert "<code>auth_handler.py</code>" in msgs[0]
    assert "<b>12 tests</b>" in msgs[0]

    q_msgs = format_question_html(
        "claude-app-5678",
        "Select target modules:",
        kind="decision",
        has_options=True,
        multi_select=True,
        option_descriptions=["**Auth** — OAuth2 & JWT", "**Billing** — Stripe webhooks"],
    )
    assert len(q_msgs) == 1
    assert "可多选" in q_msgs[0]
    assert "<b>1.</b> <b>Auth</b>" in q_msgs[0]

    # Compact buttons pair 2-per-row; wide button gets its own row
    rows = build_inline_keyboard_rows(
        [
            {"text": "✅ 批准执行", "callback_data": "a1"},
            {"text": "❌ 拒绝/取消", "callback_data": "a2"},
            {"text": "🔍 查看完整的数据库迁移 SQL 差异与回滚方案", "callback_data": "a3"},
        ]
    )
    assert len(rows) == 2
    assert len(rows[0]) == 2
    assert len(rows[1]) == 1


async def test_send_message_retries_transient_errors_and_redacts_token_on_failure(tmp_path: Path):
    secret_tok = "123456789:SECRET_TOKEN_XYZ_987654"
    store = StateStore(tmp_path / "state.db")
    api = TelegramClient(secret_tok, store=store)

    req = httpx.Request("POST", f"https://api.telegram.org/bot{secret_tok}/sendMessage")
    resp_400 = httpx.Response(400, json={"ok": False, "description": "Bad HTML"}, request=req)
    resp_ok = httpx.Response(200, json={"ok": True, "result": {"message_id": 4242}}, request=req)

    # 1st attempt: transient ConnectError -> 2nd attempt: 400 HTML -> fallback plain text -> 200 OK!
    mock_post = AsyncMock(
        side_effect=[httpx.ConnectError("TLS blip", request=req), resp_400, resp_ok]
    )
    with patch.object(httpx.AsyncClient, "post", mock_post):
        mid = await api.send_message(
            "9001",
            "<b>Hello</b>",
            parse_mode="HTML",
            session_id="agy-demo-1111",
            question_id="q_abc",
        )

    assert mid == 4242
    assert mock_post.call_count == 3
    route = store.lookup_message_route(4242, "9001")
    assert (
        route is not None and route.session_id == "agy-demo-1111" and route.question_id == "q_abc"
    )

    # Persistent network failure MUST NOT leak `secret_tok` in exception text!
    fail_post = AsyncMock(
        side_effect=httpx.ConnectError(
            f"Failed to connect to https://api.telegram.org/bot{secret_tok}/sendMessage",
            request=req,
        )
    )
    with patch.object(httpx.AsyncClient, "post", fail_post):
        with pytest.raises(RuntimeError) as exc_info:
            await api.send_message("9001", "hi")
        assert secret_tok not in str(exc_info.value)
        assert "bot***REDACTED***" in str(exc_info.value)

    await api.aclose()


async def test_send_files_bundle_groups_images_and_sends_office_docs(tmp_path: Path):
    store = StateStore(tmp_path / "state.db")
    api = TelegramClient("123:fake_token", store=store)

    img1 = tmp_path / "before.png"
    img2 = tmp_path / "after.png"
    xlsx = tmp_path / "metrics.xlsx"
    img1.write_bytes(b"\x89PNG\r\n\x1a\n1")
    img2.write_bytes(b"\x89PNG\r\n\x1a\n2")
    xlsx.write_bytes(b"PK\x03\x04excel")

    req_album = httpx.Request("POST", "https://api.telegram.org/bot123:fake_token/sendMediaGroup")
    resp_album = httpx.Response(
        200,
        json={"ok": True, "result": [{"message_id": 101}, {"message_id": 102}]},
        request=req_album,
    )
    req_doc = httpx.Request("POST", "https://api.telegram.org/bot123:fake_token/sendDocument")
    resp_doc = httpx.Response(
        200, json={"ok": True, "result": {"message_id": 103}}, request=req_doc
    )

    mock_post = AsyncMock(side_effect=[resp_album, resp_doc])
    with patch.object(httpx.AsyncClient, "post", mock_post):
        ids = await api.send_files_bundle(
            "9001",
            [img1, img2, xlsx],
            session_label="agy-ui",
            session_id="agy-ui-01",
            question_id="q_ui",
        )

    assert ids == [101, 102, 103]
    # Every photo in album AND the Excel doc recorded swipe-reply routes!
    for mid in (101, 102, 103):
        r = store.lookup_message_route(mid, "9001")
        assert r is not None and r.session_id == "agy-ui-01" and r.question_id == "q_ui"

    await api.aclose()
