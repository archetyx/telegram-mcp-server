"""Tests for multi-client configurators, zero-secret client configs, skill installer, and CLI."""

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
    format_quick_add_commands,
    install_companion_skills,
)
from telegram_mcp_server.config import Settings, load_settings, save_file_config


def test_configure_all_four_client_surfaces_omit_secrets_by_default(tmp_path: Path):
    # Antigravity (user scope preserves existing servers and omits plaintext secrets by default!)
    agy_cfg = tmp_path / "antigravity_mcp.json"
    agy_cfg.write_text(json.dumps({"mcpServers": {"other": {"command": "foo"}}}), encoding="utf-8")
    configure_antigravity(
        "tok:1",
        "12345",
        scope="user",
        command="telegram-mcp-server",
        args=[],
        config_path=agy_cfg,
    )
    data = json.loads(agy_cfg.read_text(encoding="utf-8"))
    assert "other" in data["mcpServers"]
    assert data["mcpServers"]["telegram"]["command"] == "telegram-mcp-server"
    assert "env" not in data["mcpServers"]["telegram"]

    # Explicit include_secrets=True still supported if explicitly requested
    agy_explicit = tmp_path / "agy_explicit.json"
    configure_antigravity(
        "tok:1",
        "12345",
        include_secrets=True,
        command="telegram-mcp-server",
        args=[],
        config_path=agy_explicit,
    )
    exp_data = json.loads(agy_explicit.read_text(encoding="utf-8"))
    assert exp_data["mcpServers"]["telegram"]["env"]["TELEGRAM_BOT_TOKEN"] == "tok:1"
    assert exp_data["mcpServers"]["telegram"]["env"]["TELEGRAM_USER_ID"] == "12345"

    # Claude Code (config + settings timeout, zero plaintext token)
    cc_cfg = tmp_path / "claude.json"
    cc_settings = tmp_path / "settings.json"
    configure_claude_code(
        "tok:1",
        "12345",
        scope="user",
        command="telegram-mcp-server",
        args=[],
        config_path=cc_cfg,
        settings_path=cc_settings,
    )
    cc_json = json.loads(cc_cfg.read_text(encoding="utf-8"))
    assert cc_json["mcpServers"]["telegram"]["command"] == "telegram-mcp-server"
    assert "env" not in cc_json["mcpServers"]["telegram"]
    s_data = json.loads(cc_settings.read_text(encoding="utf-8"))
    assert s_data["env"]["MCP_TOOL_TIMEOUT"] == "604800000"
    assert s_data["env"]["CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT"] == "3600000"

    # Claude Desktop includes ONLY non-secret client hint
    cd_cfg = tmp_path / "claude_desktop_config.json"
    configure_claude_desktop(
        "tok:1", "12345", command="telegram-mcp-server", args=[], config_path=cd_cfg
    )
    cd_data = json.loads(cd_cfg.read_text(encoding="utf-8"))
    assert cd_data["mcpServers"]["telegram"]["env"] == {"TELEGRAM_CLIENT": "claude-desktop"}

    # Codex TOML with 7-day tool_timeout_sec and zero plaintext token
    cx_cfg = tmp_path / "config.toml"
    configure_codex(
        "tok:1",
        "12345",
        scope="user",
        command="telegram-mcp-server",
        args=[],
        config_path=cx_cfg,
    )
    cx_data = toml.load(cx_cfg)
    assert cx_data["mcp_servers"]["telegram"]["tool_timeout_sec"] == 604800
    assert "env" not in cx_data["mcp_servers"]["telegram"]

    # Quick-add CLI commands never expose TELEGRAM_BOT_TOKEN in shell history
    quick_cmds = format_quick_add_commands()
    assert "TELEGRAM_BOT_TOKEN" not in quick_cmds


def test_companion_skill_installer_and_shared_config(tmp_path: Path, monkeypatch):
    installed = install_companion_skills(
        ["antigravity", "claude-code", "codex"], base_home=tmp_path
    )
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

    # Shared config precedence: env overrides config.json; user_id binds private chat_id
    cfg_path = tmp_path / "config.json"
    save_file_config({"bot_token": "file:tok", "user_id": "111111"}, cfg_path)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_USER_ID", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    s1 = load_settings(cfg_path)
    assert s1.bot_token == "file:tok"
    assert s1.primary_user_id == "111111"
    assert s1.primary_chat_id == "111111"

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "env:tok")
    s2 = load_settings(cfg_path)
    assert s2.bot_token == "env:tok" and s2.primary_chat_id == "111111"


def test_cli_parser_uninstall_and_version(tmp_path: Path, capsys):
    from telegram_mcp_server import __version__
    from telegram_mcp_server.clients import uninstall_client_configs_and_skills

    parser = build_parser()
    ns = parser.parse_args(["daemon", "start", "--http", "--port", "9000"])
    assert ns.command == "daemon" and ns.action == "start" and ns.http is True and ns.port == 9000

    ns_un = parser.parse_args(["uninstall", "--purge"])
    assert ns_un.command == "uninstall" and ns_un.purge is True

    # Setup fake home with Antigravity + Codex configs (containing another MCP server) + skills
    agy_path = tmp_path / ".gemini" / "config" / "mcp_config.json"
    agy_path.parent.mkdir(parents=True)
    agy_path.write_text(
        json.dumps({"mcpServers": {"github": {"command": "gh"}, "telegram": {"command": "tg"}}}),
        encoding="utf-8",
    )
    install_companion_skills(["antigravity", "claude-code", "codex"], base_home=tmp_path)

    cleaned = uninstall_client_configs_and_skills(base_home=tmp_path)
    assert agy_path in cleaned
    remaining = json.loads(agy_path.read_text(encoding="utf-8"))
    assert "github" in remaining["mcpServers"]
    assert "telegram" not in remaining["mcpServers"]
    assert not (tmp_path / ".gemini" / "config" / "skills" / "tgbot").exists()

    main(["--version"])
    out = capsys.readouterr().out
    assert __version__ in out


def test_proxy_url_config_and_client_wiring(tmp_path: Path, monkeypatch):
    from telegram_mcp_server.bot import TelegramBotHub
    from telegram_mcp_server.storage import StateStore
    from telegram_mcp_server.telegram_api import TelegramClient

    cfg_path = tmp_path / "config.json"
    save_file_config(
        {
            "bot_token": "123456:ABCDEF_valid_token_format_12345",
            "user_id": "10001",
            "proxy_url": "http://127.0.0.1:7890",
        },
        cfg_path,
    )
    monkeypatch.delenv("TELEGRAM_PROXY", raising=False)
    s_file = load_settings(cfg_path)
    assert s_file.proxy_url == "http://127.0.0.1:7890"

    monkeypatch.setenv("TELEGRAM_PROXY", "http://127.0.0.1:8888")
    s_env = load_settings(cfg_path)
    assert s_env.proxy_url == "http://127.0.0.1:8888"

    tg_client = TelegramClient(s_file.bot_token, proxy_url=s_file.proxy_url)
    assert tg_client.proxy_url == "http://127.0.0.1:7890"
    http_client = tg_client._get_client()
    assert not http_client.is_closed

    socks_client = TelegramClient(s_file.bot_token, proxy_url="socks5://127.0.0.1:1080")
    assert not socks_client._get_client().is_closed

    store = StateStore(db_path=tmp_path / "state.db")
    hub = TelegramBotHub(s_file, store=store)
    app = hub.build_application()
    assert app is not None

    s_socks = Settings(
        bot_token=s_file.bot_token, user_id="10001", proxy_url="socks5://127.0.0.1:1080"
    )
    assert TelegramBotHub(s_socks, store=store).build_application() is not None
