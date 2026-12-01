"""Tests for multi-client configurators, skill installer, and CLI entry points."""

from __future__ import annotations

import json
from pathlib import Path

import toml

from telegram_mcp_server.cli import build_parser, main
from telegram_mcp_server.clients import (
    configure_antigravity,
    configure_claude_code,
    configure_claude_desktop,
    configure_codex,
    install_companion_skills,
)
from telegram_mcp_server.config import load_settings, save_file_config


def test_configure_all_four_client_surfaces(tmp_path: Path):
    # Antigravity (user scope preserves existing servers)
    agy_cfg = tmp_path / "antigravity_mcp.json"
    agy_cfg.write_text(json.dumps({"mcpServers": {"other": {"command": "foo"}}}), encoding="utf-8")
    configure_antigravity("tok:1", "chat1", scope="user", command="uvx", args=["telegram-mcp-server"], config_path=agy_cfg)
    data = json.loads(agy_cfg.read_text(encoding="utf-8"))
    assert "other" in data["mcpServers"]
    assert data["mcpServers"]["telegram"]["command"] == "uvx"
    assert data["mcpServers"]["telegram"]["env"]["TELEGRAM_BOT_TOKEN"] == "tok:1"

    # Antigravity project scope omits secrets (relies on ~/.telegram-mcp/config.json)
    agy_proj = tmp_path / "proj_mcp.json"
    configure_antigravity("tok:1", "chat1", scope="project", command="uvx", args=["telegram-mcp-server"], config_path=agy_proj)
    proj_data = json.loads(agy_proj.read_text(encoding="utf-8"))
    assert "env" not in proj_data["mcpServers"]["telegram"]

    # Claude Code (config + settings timeout)
    cc_cfg = tmp_path / "claude.json"
    cc_settings = tmp_path / "settings.json"
    configure_claude_code("tok:1", "chat1", scope="user", command="uvx", args=["telegram-mcp-server"], config_path=cc_cfg, settings_path=cc_settings)
    assert json.loads(cc_cfg.read_text(encoding="utf-8"))["mcpServers"]["telegram"]["command"] == "uvx"
    s_data = json.loads(cc_settings.read_text(encoding="utf-8"))
    assert s_data["env"]["MCP_TOOL_TIMEOUT"] == "604800000"
    assert s_data["env"]["CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT"] == "3600000"

    # Claude Desktop includes desktop client hint
    cd_cfg = tmp_path / "claude_desktop_config.json"
    configure_claude_desktop("tok:1", "chat1", command="uvx", args=["telegram-mcp-server"], config_path=cd_cfg)
    cd_data = json.loads(cd_cfg.read_text(encoding="utf-8"))
    assert cd_data["mcpServers"]["telegram"]["env"]["TELEGRAM_CLIENT"] == "claude-desktop"

    # Codex TOML with 7-day tool_timeout_sec
    cx_cfg = tmp_path / "config.toml"
    configure_codex("tok:1", "chat1", scope="user", command="uvx", args=["telegram-mcp-server"], config_path=cx_cfg)
    cx_data = toml.load(cx_cfg)
    assert cx_data["mcp_servers"]["telegram"]["tool_timeout_sec"] == 604800
    assert cx_data["mcp_servers"]["telegram"]["env"]["TELEGRAM_CHAT_ID"] == "chat1"


def test_companion_skill_installer_and_shared_config(tmp_path: Path, monkeypatch):
    installed = install_companion_skills(["antigravity", "claude-code", "codex"], base_home=tmp_path)
    assert (tmp_path / ".gemini" / "config" / "skills" / "tgbot" / "SKILL.md").exists()
    assert (tmp_path / ".agents" / "skills" / "tgbot" / "SKILL.md").exists()
    assert (tmp_path / ".claude" / "skills" / "tgbot" / "SKILL.md").exists()
    assert (tmp_path / ".claude" / "commands" / "tgbot.md").exists()
    assert (tmp_path / ".codex" / "skills" / "tgbot" / "SKILL.md").exists()
    assert (tmp_path / ".codex" / "prompts" / "tgbot.md").exists()
    for p in installed:
        assert p.exists()
        content = p.read_text(encoding="utf-8")
        assert "telegram_ask" in content and "telegram_wait" in content

    # Shared config precedence: env overrides config.json
    cfg_path = tmp_path / "config.json"
    save_file_config({"bot_token": "file:tok", "chat_id": "111"}, cfg_path)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    s1 = load_settings(cfg_path)
    assert s1.bot_token == "file:tok" and s1.primary_chat_id == "111"

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "env:tok")
    s2 = load_settings(cfg_path)
    assert s2.bot_token == "env:tok" and s2.primary_chat_id == "111"


def test_cli_parser_and_version(capsys):
    parser = build_parser()
    ns = parser.parse_args(["daemon", "start", "--http", "--port", "9000"])
    assert ns.command == "daemon" and ns.action == "start" and ns.http is True and ns.port == 9000

    main(["--version"])
    out = capsys.readouterr().out
    assert "2.0.0" in out
