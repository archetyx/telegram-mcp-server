"""Comprehensive tests for security guardrails: token redaction, private User ID auth, and secret-file blocking."""

from __future__ import annotations

import logging
import os
from pathlib import Path

import pytest

from telegram_mcp_server.config import Settings
from telegram_mcp_server.security import (
    SecretRedactingFilter,
    is_sensitive_path,
    redact_secrets,
    safe_error_message,
    validate_outbound_file_path,
    validate_private_user_id,
)


def test_token_redaction_in_strings_exceptions_and_logs():
    secret_tok = "987654321:AAbbCCddEEffGGhh112233_xyz-99"
    url_msg = f"Client error '400 Bad Request' for url 'https://api.telegram.org/bot{secret_tok}/sendMessage'"
    scrubbed = redact_secrets(url_msg)
    assert secret_tok not in scrubbed
    assert "bot***REDACTED***" in scrubbed

    err = RuntimeError(url_msg)
    safe_msg = safe_error_message(err, secret_tok)
    assert secret_tok not in safe_msg

    # Verify logging filter scrubs tokens from formatted records
    filt = SecretRedactingFilter(extra_secrets=(secret_tok,))
    record = logging.LogRecord(
        name="httpx",
        level=logging.INFO,
        pathname=__file__,
        lineno=10,
        msg="HTTP Request: POST https://api.telegram.org/bot%s/getUpdates",
        args=(secret_tok,),
        exc_info=None,
    )
    assert filt.filter(record) is True
    assert secret_tok not in record.getMessage()

    # Verify HTTP and SOCKS proxy credentials are scrubbed while preserving scheme and host:port
    proxy_msg = "Failed via http://alice:s3cretPass!@127.0.0.1:7890 and socks5h://bob:topsecret@10.0.0.2:1080"
    scrubbed_proxy = redact_secrets(proxy_msg)
    assert "s3cretPass!" not in scrubbed_proxy
    assert "topsecret" not in scrubbed_proxy
    assert "http://***REDACTED***@127.0.0.1:7890" in scrubbed_proxy
    assert "socks5h://***REDACTED***@10.0.0.2:1080" in scrubbed_proxy


def test_validate_private_user_id_rejects_groups_channels_and_empty():
    ok, uid = validate_private_user_id("7021932416")
    assert ok and uid == "7021932416"

    # Negative group & supergroup IDs must be strictly rejected!
    ok_grp, err_grp = validate_private_user_id("-100192837465")
    assert not ok_grp and "群组" in err_grp

    ok_grp2, _ = validate_private_user_id("-456789")
    assert not ok_grp2

    # Public @channel usernames and empty strings rejected
    ok_chan, _ = validate_private_user_id("@public_channel")
    assert not ok_chan

    ok_empty, _ = validate_private_user_id("")
    assert not ok_empty


def test_settings_enforces_private_chat_and_matching_user_id():
    s = Settings(bot_token="123:tok", user_id="1001", chat_id="1001")
    s.validate()

    # Exact private owner allowed
    assert s.is_chat_authorized(1001, 1001, chat_type="private") is True
    assert s.is_chat_authorized(1001, 1001) is True

    # Group / supergroup / channel ALWAYS rejected even if user_id is owner!
    assert s.is_chat_authorized(-100999, 1001, chat_type="supergroup") is False
    assert s.is_chat_authorized(1001, 1001, chat_type="group") is False
    assert s.is_chat_authorized(1001, 1001, chat_type="channel") is False

    # Stranger user_id rejected
    assert s.is_chat_authorized(9999, 9999, chat_type="private") is False
    assert s.is_chat_authorized(1001, 9999, chat_type="private") is False

    # Misconfigured negative group chat_id raises ValueError on validate()
    bad_group_cfg = Settings(bot_token="123:tok", chat_id="-100123456789")
    with pytest.raises(ValueError, match="群组"):
        bad_group_cfg.validate()


def test_secret_file_guardrail_blocks_credentials_and_allows_rich_deliverables(tmp_path: Path):
    ws = tmp_path / "workspace"
    ws.mkdir()

    # Allowed deliverables: screenshots, Markdown, Word, Excel, PPT, PDF, .env.example, brain artifacts
    for rel in (
        "ui_screenshot.png",
        "walkthrough.md",
        "report.xlsx",
        "deck.pptx",
        "spec.docx",
        "architecture.pdf",
        ".env.example",
    ):
        f = ws / rel
        f.write_bytes(b"safe deliverable content")
        resolved, err = validate_outbound_file_path(str(f), workspace_path=str(ws))
        assert err == "" and resolved == f.resolve()

    brain_dir = tmp_path / ".gemini" / "antigravity" / "brain" / "conv-1"
    brain_dir.mkdir(parents=True)
    plan_md = brain_dir / "implementation_plan.md"
    plan_md.write_text("# Plan", encoding="utf-8")
    resolved_plan, err_plan = validate_outbound_file_path(str(plan_md), workspace_path=str(ws))
    assert err_plan == "" and resolved_plan == plan_md.resolve()

    # Super-secret paths MUST be blocked!
    blocked_targets = [
        ws / ".env",
        ws / ".env.production",
        ws / "server.key",
        ws / "cert.pem",
        ws / "id_rsa",
        ws / "gcp-service-account.json",
        tmp_path / ".ssh" / "id_ed25519",
        tmp_path / ".aws" / "credentials",
        tmp_path / ".telegram-mcp" / "config.json",
        ws / ".git" / "config",
    ]
    for secret_path in blocked_targets:
        secret_path.parent.mkdir(parents=True, exist_ok=True)
        secret_path.write_text("SUPER_SECRET", encoding="utf-8")
        assert is_sensitive_path(secret_path)[0] is True
        res, err = validate_outbound_file_path(str(secret_path), workspace_path=str(ws))
        assert res is None and "拦截" in err

    # Symlink inside workspace pointing to a secret file MUST be blocked!
    if os.name != "nt":
        sneaky_link = ws / "harmless_readme.txt"
        sneaky_link.symlink_to(tmp_path / ".ssh" / "id_ed25519")
        res_link, err_link = validate_outbound_file_path(str(sneaky_link), workspace_path=str(ws))
        assert res_link is None and "拦截" in err_link

    # Oversized file (> max_bytes) rejected cleanly
    huge = ws / "big.bin"
    huge.write_bytes(b"x" * 2048)
    res_big, err_big = validate_outbound_file_path(
        str(huge), workspace_path=str(ws), max_bytes=1024
    )
    assert res_big is None and "过大" in err_big
