"""Multi-client detector, MCP configurator, and companion Skill installer.

Covers all 6 modern AI coding surfaces:
- Antigravity Desktop App / IDE / `agy` CLI (~/.gemini/config/mcp_config.json & .agents/mcp_config.json)
- Claude Code CLI / Desktop App (~/.claude.json, .mcp.json, ~/.claude/settings.json)
- Claude Desktop Chat App (OS-specific claude_desktop_config.json)
- Codex Desktop App / `codex` CLI (~/.codex/config.toml & .codex/config.toml)
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import toml


@dataclass
class ClientStatus:
    key: str
    name: str
    installed: bool
    config_path: Path
    configured: bool
    detail: str = ""


def detect_server_launch_command() -> tuple[str, list[str]]:
    """Determine best command + args to spawn `telegram-mcp-server`.

    Uses an absolute binary path when found so GUI Desktop Apps (Antigravity,
    Claude Desktop, Codex App on macOS/Windows) don't fail with ENOENT under a
    minimal launchd/GUI PATH.
    """
    exe = shutil.which("telegram-mcp-server")
    if exe:
        return os.path.abspath(exe), []
    local_bin = Path.home() / ".local" / "bin" / (
        "telegram-mcp-server.exe" if os.name == "nt" else "telegram-mcp-server"
    )
    if local_bin.exists():
        return str(local_bin), []
    uvx = shutil.which("uvx")
    if uvx:
        return os.path.abspath(uvx), [
            "--from",
            "git+https://github.com/archetyx/telegram-mcp-server.git",
            "telegram-mcp-server",
        ]
    return sys.executable, ["-m", "telegram_mcp_server"]


# ------------------------------------------------------------------
# Canonical Config Paths
# ------------------------------------------------------------------


def get_antigravity_config_path(scope: str = "user") -> Path:
    """Shared by Antigravity Desktop App, Antigravity IDE, and `agy` CLI."""
    if scope == "project":
        return Path.cwd() / ".agents" / "mcp_config.json"
    return Path.home() / ".gemini" / "config" / "mcp_config.json"


def get_claude_code_config_path(scope: str = "user") -> Path:
    """Shared by Claude Code CLI, Claude Code Desktop App, and IDE extensions."""
    if scope == "project":
        return Path.cwd() / ".mcp.json"
    return Path.home() / ".claude.json"


def get_claude_code_settings_path() -> Path:
    return Path.home() / ".claude" / "settings.json"


def get_claude_desktop_config_path() -> Path:
    """Standalone Claude Desktop chat/cowork app config path."""
    system = platform.system()
    if system == "Darwin":
        return Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    if system == "Windows":
        appdata = os.getenv("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(appdata) / "Claude" / "claude_desktop_config.json"
    return Path.home() / ".config" / "Claude" / "claude_desktop_config.json"


def get_codex_config_path(scope: str = "user") -> Path:
    """Shared by Codex Desktop App, Codex CLI, and Codex IDE extension."""
    if scope == "project":
        return Path.cwd() / ".codex" / "config.toml"
    return Path.home() / ".codex" / "config.toml"


# ------------------------------------------------------------------
# Detection
# ------------------------------------------------------------------


def _json_has_telegram(path: Path) -> bool:
    if not path.exists():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return isinstance(data, dict) and "telegram" in (data.get("mcpServers") or {})
    except Exception:
        return False


def _toml_has_telegram(path: Path) -> bool:
    if not path.exists():
        return False
    try:
        data = toml.load(path)
        return isinstance(data, dict) and "telegram" in (data.get("mcp_servers") or {})
    except Exception:
        return False


def _detect_antigravity_installed() -> tuple[bool, str]:
    found: list[str] = []
    if shutil.which("agy"):
        found.append("agy CLI")
    if (Path.home() / ".gemini" / "config").exists() or (Path.home() / ".gemini" / "antigravity").exists():
        found.append("Antigravity App/Config")
    if platform.system() == "Darwin" and Path("/Applications/Antigravity.app").exists():
        if "Antigravity App" not in found:
            found.append("Antigravity.app")
    return bool(found), ", ".join(found) if found else "not detected"


def _detect_claude_code_installed() -> tuple[bool, str]:
    found: list[str] = []
    if shutil.which("claude"):
        found.append("claude CLI")
    if (Path.home() / ".claude").exists() or (Path.home() / ".claude.json").exists():
        found.append("Claude Code config")
    return bool(found), ", ".join(found) if found else "not detected"


def _detect_claude_desktop_installed() -> tuple[bool, str]:
    cfg_dir = get_claude_desktop_config_path().parent
    mac_app = platform.system() == "Darwin" and Path("/Applications/Claude.app").exists()
    if cfg_dir.exists() or mac_app:
        return True, str(cfg_dir)
    return False, "not detected"


def _detect_codex_installed() -> tuple[bool, str]:
    found: list[str] = []
    if shutil.which("codex"):
        found.append("codex CLI")
    if (Path.home() / ".codex").exists():
        found.append("Codex App/Config")
    return bool(found), ", ".join(found) if found else "not detected"


def detect_all_clients() -> list[ClientStatus]:
    """Return installation & configuration status across all supported AI surfaces."""
    agy_inst, agy_det = _detect_antigravity_installed()
    agy_path = get_antigravity_config_path("user")

    cc_inst, cc_det = _detect_claude_code_installed()
    cc_path = get_claude_code_config_path("user")

    cd_inst, cd_det = _detect_claude_desktop_installed()
    cd_path = get_claude_desktop_config_path()

    cx_inst, cx_det = _detect_codex_installed()
    cx_path = get_codex_config_path("user")

    return [
        ClientStatus(
            key="antigravity",
            name="Antigravity (Desktop App / IDE / agy CLI)",
            installed=agy_inst,
            config_path=agy_path,
            configured=_json_has_telegram(agy_path),
            detail=agy_det,
        ),
        ClientStatus(
            key="claude-code",
            name="Claude Code (CLI / Desktop App / IDE)",
            installed=cc_inst,
            config_path=cc_path,
            configured=_json_has_telegram(cc_path),
            detail=cc_det,
        ),
        ClientStatus(
            key="claude-desktop",
            name="Claude Desktop (Standalone Chat/Cowork App)",
            installed=cd_inst,
            config_path=cd_path,
            configured=_json_has_telegram(cd_path),
            detail=cd_det,
        ),
        ClientStatus(
            key="codex",
            name="Codex (Desktop App / codex CLI / IDE)",
            installed=cx_inst,
            config_path=cx_path,
            configured=_toml_has_telegram(cx_path),
            detail=cx_det,
        ),
    ]


# ------------------------------------------------------------------
# Config Writers (Safe Merge)
# ------------------------------------------------------------------


def _load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_json(path: Path, data: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return path


def _build_env_dict(
    bot_token: str,
    chat_id: str,
    *,
    include_secrets: bool = True,
    client_hint: str | None = None,
) -> dict[str, str]:
    env: dict[str, str] = {}
    if include_secrets:
        if bot_token:
            env["TELEGRAM_BOT_TOKEN"] = bot_token
        if chat_id:
            env["TELEGRAM_CHAT_ID"] = chat_id
    if client_hint:
        env["TELEGRAM_CLIENT"] = client_hint
    return env


def configure_antigravity(
    bot_token: str,
    chat_id: str,
    *,
    scope: str = "user",
    command: str | None = None,
    args: list[str] | None = None,
    include_secrets: bool | None = None,
    config_path: Path | None = None,
) -> Path:
    """Configure Antigravity Desktop App, IDE, and `agy` CLI."""
    cmd, default_args = detect_server_launch_command()
    path = config_path or get_antigravity_config_path(scope)
    secrets_flag = (scope == "user") if include_secrets is None else include_secrets
    data = _load_json(path)
    data.setdefault("mcpServers", {})
    entry: dict[str, Any] = {
        "command": command or cmd,
        "args": args if args is not None else default_args,
    }
    env = _build_env_dict(bot_token, chat_id, include_secrets=secrets_flag)
    if env:
        entry["env"] = env
    data["mcpServers"]["telegram"] = entry
    saved = _save_json(path, data)

    # Also sync legacy ~/.gemini/antigravity/mcp_config.json if it already exists (pre-2.0 / IDE)
    if scope == "user" and config_path is None:
        legacy_path = Path.home() / ".gemini" / "antigravity" / "mcp_config.json"
        if legacy_path.exists():
            legacy_data = _load_json(legacy_path)
            legacy_data.setdefault("mcpServers", {})
            legacy_data["mcpServers"]["telegram"] = entry
            _save_json(legacy_path, legacy_data)

    return saved


def configure_claude_code(
    bot_token: str,
    chat_id: str,
    *,
    scope: str = "user",
    command: str | None = None,
    args: list[str] | None = None,
    include_secrets: bool | None = None,
    config_path: Path | None = None,
    settings_path: Path | None = None,
) -> tuple[Path, Path | None]:
    """Configure Claude Code (CLI + Desktop App) and long MCP timeout settings."""
    cmd, default_args = detect_server_launch_command()
    path = config_path or get_claude_code_config_path(scope)
    secrets_flag = (scope == "user") if include_secrets is None else include_secrets
    data = _load_json(path)
    data.setdefault("mcpServers", {})
    entry: dict[str, Any] = {
        "command": command or cmd,
        "args": args if args is not None else default_args,
    }
    env = _build_env_dict(bot_token, chat_id, include_secrets=secrets_flag)
    if env:
        entry["env"] = env
    data["mcpServers"]["telegram"] = entry
    _save_json(path, data)

    # Update ~/.claude/settings.json timeouts for user scope
    updated_settings: Path | None = None
    if scope == "user":
        sp = settings_path or get_claude_code_settings_path()
        settings = _load_json(sp)
        settings.setdefault("env", {})
        settings["env"]["MCP_TOOL_TIMEOUT"] = "604800000"
        settings["env"]["CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT"] = "3600000"
        updated_settings = _save_json(sp, settings)

    return path, updated_settings


def configure_claude_desktop(
    bot_token: str,
    chat_id: str,
    *,
    command: str | None = None,
    args: list[str] | None = None,
    config_path: Path | None = None,
) -> Path:
    """Configure standalone Claude Desktop app with desktop-safe client hint."""
    cmd, default_args = detect_server_launch_command()
    path = config_path or get_claude_desktop_config_path()
    data = _load_json(path)
    data.setdefault("mcpServers", {})
    data["mcpServers"]["telegram"] = {
        "command": command or cmd,
        "args": args if args is not None else default_args,
        "env": _build_env_dict(
            bot_token, chat_id, include_secrets=True, client_hint="claude-desktop"
        ),
    }
    return _save_json(path, data)


def configure_codex(
    bot_token: str,
    chat_id: str,
    *,
    scope: str = "user",
    command: str | None = None,
    args: list[str] | None = None,
    include_secrets: bool | None = None,
    config_path: Path | None = None,
) -> Path:
    """Configure Codex Desktop App & Codex CLI (~/.codex/config.toml)."""
    cmd, default_args = detect_server_launch_command()
    path = config_path or get_codex_config_path(scope)
    secrets_flag = (scope == "user") if include_secrets is None else include_secrets
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        try:
            data = toml.load(path)
        except Exception:
            data = {}
    else:
        data = {}

    data.setdefault("mcp_servers", {})
    entry: dict[str, Any] = {
        "command": command or cmd,
        "args": args if args is not None else default_args,
        "tool_timeout_sec": 604800,
    }
    env = _build_env_dict(bot_token, chat_id, include_secrets=secrets_flag)
    if env:
        entry["env"] = env
    data["mcp_servers"]["telegram"] = entry

    tmp = path.with_suffix(".toml.tmp")
    tmp.write_text(toml.dumps(data), encoding="utf-8")
    os.replace(tmp, path)
    return path


# ------------------------------------------------------------------
# Companion Agent Skill Installer
# ------------------------------------------------------------------

DEFAULT_SKILL_CONTENT = """---
name: telegram-remote-control
description: Use when the user asks to report progress to Telegram, enter unattended/remote-control mode, ask for mobile approval/decisions, or coordinate tasks from their phone via Telegram MCP Server.
---

# Telegram Remote Control Workflow

1. In Desktop Apps (Antigravity App, Claude Desktop, Codex App), call `telegram_register_session(project_path="<workspace path>")` first so the real workspace is attached.
2. Report milestones and completions with `telegram_report(event=..., summary=..., details=..., actions=[...])`.
3. Ask questions, decisions, or approvals atomically with `telegram_ask(question=..., kind=..., options=[...])`.
4. In unattended/remote mode, immediately follow reports with `telegram_wait(mode="unattended")`.
5. If `telegram_wait` or `telegram_ask` returns `[WAIT_CHUNK_TIMEOUT]`, do NOT resend the previous message — simply call `telegram_wait` again cleanly.
6. During long tasks, call `telegram_check_inbox` periodically to catch urgent instructions or stop commands.
7. Exit the remote loop cleanly on `[EXIT_REMOTE_MODE]`.
"""


def _load_bundled_skill() -> str:
    pkg_dir = Path(__file__).resolve().parent
    for candidate in (
        pkg_dir / "data" / "SKILL.md",
        pkg_dir.parent / "skills" / "telegram-remote-control" / "SKILL.md",
    ):
        if candidate.exists():
            try:
                return candidate.read_text(encoding="utf-8")
            except Exception:
                pass
    return DEFAULT_SKILL_CONTENT


def install_companion_skills(
    targets: list[str] | None = None, *, base_home: Path | None = None
) -> list[Path]:
    """Install `telegram-remote-control` SKILL.md into Antigravity, Claude Code, and Codex."""
    home = base_home or Path.home()
    chosen = set(targets or ["antigravity", "claude-code", "codex"])
    skill_text = _load_bundled_skill()
    installed: list[Path] = []

    target_dirs: list[Path] = []
    if "antigravity" in chosen:
        target_dirs.append(home / ".agents" / "skills" / "telegram-remote-control")
        if (home / ".gemini" / "antigravity").exists():
            target_dirs.append(
                home / ".gemini" / "antigravity" / "skills" / "telegram-remote-control"
            )
    if "claude-code" in chosen:
        target_dirs.append(home / ".claude" / "skills" / "telegram-remote-control")
    if "codex" in chosen:
        target_dirs.append(home / ".codex" / "skills" / "telegram-remote-control")

    for directory in target_dirs:
        directory.mkdir(parents=True, exist_ok=True)
        dest = directory / "SKILL.md"
        dest.write_text(skill_text, encoding="utf-8")
        installed.append(dest)
    return installed


def format_quick_add_commands(bot_token: str = "<BOT_TOKEN>", chat_id: str = "<CHAT_ID>") -> str:
    """Return up-to-date 2026 CLI registration snippets for Antigravity, Claude Code, and Codex."""
    cmd, args = detect_server_launch_command()
    launch_str = " ".join([cmd, *args])
    return (
        "# Antigravity CLI & Desktop App (writes ~/.gemini/config/mcp_config.json):\n"
        f"agy mcp add telegram {launch_str}\n\n"
        "# Claude Code CLI & Desktop App:\n"
        f"claude mcp add --transport stdio telegram "
        f"--env TELEGRAM_BOT_TOKEN={bot_token} --env TELEGRAM_CHAT_ID={chat_id} "
        f"-- {launch_str}\n\n"
        "# Codex CLI & Desktop App:\n"
        f"codex mcp add telegram "
        f"--env TELEGRAM_BOT_TOKEN={bot_token} --env TELEGRAM_CHAT_ID={chat_id} "
        f"-- {launch_str}"
    )
