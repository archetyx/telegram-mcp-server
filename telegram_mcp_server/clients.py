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
    """Determine best persistent command + args to spawn `telegram-mcp-server`.

    Uses an absolute binary path when permanently installed (`uv tool install`,
    `pipx`, `pip`), and falls back to `uvx telegram-mcp-server>=2.0.0` when invoked
    from an ephemeral `uvx` cache environment so GUI Desktop Apps never point to
    a temporary cache directory.
    """
    local_bin = (
        Path.home()
        / ".local"
        / "bin"
        / ("telegram-mcp-server.exe" if os.name == "nt" else "telegram-mcp-server")
    )
    if local_bin.exists():
        return str(local_bin), []

    exe = shutil.which("telegram-mcp-server")
    if exe:
        abs_exe = os.path.abspath(exe)
        norm = abs_exe.replace("\\", "/")
        if "archive-v0" not in norm and "/.cache/uv/" not in norm:
            return abs_exe, []

    uvx = shutil.which("uvx")
    if uvx:
        return os.path.abspath(uvx), ["telegram-mcp-server>=2.0.0"]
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
        return (
            Path.home()
            / "Library"
            / "Application Support"
            / "Claude"
            / "claude_desktop_config.json"
        )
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
    if (Path.home() / ".gemini" / "config").exists() or (
        Path.home() / ".gemini" / "antigravity"
    ).exists():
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
            name="Claude Code (claude CLI / IDE)",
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
    include_secrets: bool = False,
    client_hint: str | None = None,
) -> dict[str, str]:
    env: dict[str, str] = {}
    if include_secrets:
        if bot_token:
            env["TELEGRAM_BOT_TOKEN"] = bot_token
        if chat_id:
            env["TELEGRAM_USER_ID"] = chat_id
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
    include_secrets: bool = False,
    config_path: Path | None = None,
) -> Path:
    """Configure Antigravity Desktop App, IDE, and `agy` CLI (zero plaintext secrets by default)."""
    cmd, default_args = detect_server_launch_command()
    path = config_path or get_antigravity_config_path(scope)
    data = _load_json(path)
    data.setdefault("mcpServers", {})
    entry: dict[str, Any] = {
        "command": command or cmd,
        "args": args if args is not None else default_args,
    }
    env = _build_env_dict(bot_token, chat_id, include_secrets=include_secrets)
    if env:
        entry["env"] = env
    data["mcpServers"]["telegram"] = entry
    saved = _save_json(path, data)

    # Also sync legacy ~/.gemini/antigravity/mcp_config.json if it already exists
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
    include_secrets: bool = False,
    config_path: Path | None = None,
    settings_path: Path | None = None,
) -> tuple[Path, Path | None]:
    """Configure Claude Code (CLI + Desktop App) and long MCP timeout settings."""
    cmd, default_args = detect_server_launch_command()
    path = config_path or get_claude_code_config_path(scope)
    data = _load_json(path)
    data.setdefault("mcpServers", {})
    entry: dict[str, Any] = {
        "command": command or cmd,
        "args": args if args is not None else default_args,
    }
    env = _build_env_dict(bot_token, chat_id, include_secrets=include_secrets)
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
    include_secrets: bool = False,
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
            bot_token, chat_id, include_secrets=include_secrets, client_hint="claude-desktop"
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
    include_secrets: bool = False,
    config_path: Path | None = None,
) -> Path:
    """Configure Codex Desktop App & Codex CLI (~/.codex/config.toml)."""
    cmd, default_args = detect_server_launch_command()
    path = config_path or get_codex_config_path(scope)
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
    env = _build_env_dict(bot_token, chat_id, include_secrets=include_secrets)
    if env:
        entry["env"] = env
    data["mcp_servers"]["telegram"] = entry

    tmp = path.with_suffix(".toml.tmp")
    tmp.write_text(toml.dumps(data), encoding="utf-8")
    os.replace(tmp, path)
    return path


# ------------------------------------------------------------------
# Companion `/tgbot` Slash-Command Skill Installer
# ------------------------------------------------------------------

DEFAULT_TGBOT_SKILL = """---
name: tgbot
description: Activate Telegram Mobile Bridge (/tgbot [optional task] or /tgbot once <task>). Delivers Markdown summaries, collapsible details, screenshots/documents, URL buttons, and interactive multiple-choice prompts cleanly without infinite loops.
---

# `/tgbot` — Telegram Mobile I/O Bridge

Act immediately (do NOT explore files or inspect tool schemas first):
1. Immediately call `telegram_register_session(project_path="<current workspace absolute path>")`.
2. If the user prefixed with `once` / `report` (e.g. `/tgbot once <task>`): execute the task, use `telegram_ask` if a decision is needed, send results via `telegram_report(event="completed", summary=..., details=..., files=[...])` (no callback `actions`), and STOP without calling `telegram_wait`.
3. If the user gave a task after `/tgbot`: execute it (using `telegram_ask` for single/multi-select decisions or approvals and `telegram_check_inbox` mid-flight), then report via `telegram_report(event="completed", summary=..., details=..., files=[...], actions=[...])`.
4. If the user typed `/tgbot` with no task: immediately call `telegram_report(event="info", summary="✅ 会话已接入 Telegram 移动交互桥，随时可派发指令", actions=[...])` with 2-3 starter buttons.
5. Call `telegram_wait(mode="unattended")`.
6. Stop immediately and return to normal local chat when `[EXIT_REMOTE_MODE]`, `[WAIT_TIMEOUT]`, or `[WAIT_INTERRUPTED]` is returned.
"""


def _load_bundled_skill() -> str:
    pkg_dir = Path(__file__).resolve().parent
    for candidate in (
        pkg_dir / "data" / "tgbot_SKILL.md",
        pkg_dir.parent / "skills" / "tgbot" / "SKILL.md",
    ):
        if candidate.exists():
            try:
                return candidate.read_text(encoding="utf-8")
            except Exception:
                pass
    return DEFAULT_TGBOT_SKILL


def _build_slash_prompt_file(skill_text: str) -> str:
    """Create a top-level slash-command markdown wrapper supporting `$ARGUMENTS`."""
    body = skill_text
    if body.startswith("---"):
        parts = body.split("---", 2)
        if len(parts) == 3:
            body = parts[2].lstrip()
    return (
        "---\n"
        "description: Enter Telegram Mobile Bridge Mode (/tgbot [optional task])\n"
        "---\n\n"
        f"{body}\n\n"
        "User task argument (if any): $ARGUMENTS\n"
    )


def install_companion_skills(
    targets: list[str] | None = None, *, base_home: Path | None = None
) -> list[Path]:
    """Install `/tgbot` slash-command skill into Antigravity, Claude Code, and Codex."""
    home = base_home or Path.home()
    chosen = set(targets or ["antigravity", "claude-code", "codex"])
    skill_text = _load_bundled_skill()
    prompt_text = _build_slash_prompt_file(skill_text)
    installed: list[Path] = []

    skill_dirs: list[Path] = []
    extra_files: list[tuple[Path, str]] = []

    if "antigravity" in chosen:
        skill_dirs.append(home / ".gemini" / "config" / "skills" / "tgbot")
        skill_dirs.append(home / ".agents" / "skills" / "tgbot")
        if (home / ".gemini" / "antigravity").exists():
            skill_dirs.append(home / ".gemini" / "antigravity" / "skills" / "tgbot")
        if (home / ".gemini" / "antigravity" / "global_workflows").exists():
            extra_files.append(
                (home / ".gemini" / "antigravity" / "global_workflows" / "tgbot.md", prompt_text)
            )
    if "claude-code" in chosen:
        skill_dirs.append(home / ".claude" / "skills" / "tgbot")
        extra_files.append((home / ".claude" / "commands" / "tgbot.md", prompt_text))
    if "codex" in chosen:
        skill_dirs.append(home / ".codex" / "skills" / "tgbot")
        extra_files.append((home / ".codex" / "prompts" / "tgbot.md", prompt_text))

    for directory in skill_dirs:
        directory.mkdir(parents=True, exist_ok=True)
        dest = directory / "SKILL.md"
        dest.write_text(skill_text, encoding="utf-8")
        installed.append(dest)

    for dest, content in extra_files:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")
        installed.append(dest)

    return installed


def format_quick_add_commands() -> str:
    """Return secure CLI registration snippets (credentials stay in 0600 ~/.telegram-mcp/config.json)."""
    cmd, args = detect_server_launch_command()
    launch_str = " ".join([cmd, *args])
    return (
        "# First bind your private Bot Token & User ID securely (0600 ~/.telegram-mcp/config.json):\n"
        "telegram-mcp-server setup\n\n"
        "# Antigravity Desktop App / IDE / agy CLI (writes ~/.gemini/config/mcp_config.json):\n"
        f"agy mcp add telegram {launch_str}\n\n"
        "# Claude Code CLI:\n"
        f"claude mcp add --transport stdio telegram -- {launch_str}\n\n"
        "# Codex CLI / App:\n"
        f"codex mcp add telegram -- {launch_str}"
    )


def uninstall_client_configs_and_skills(*, base_home: Path | None = None) -> list[Path]:
    """Safely remove `telegram` MCP entries and `/tgbot` skills across all client configs."""
    home = base_home or Path.home()
    cleaned: list[Path] = []

    json_paths = [
        home / ".gemini" / "config" / "mcp_config.json",
        home / ".gemini" / "antigravity" / "mcp_config.json",
        home / ".claude.json",
        (
            get_claude_desktop_config_path()
            if base_home is None
            else (home / ".config" / "Claude" / "claude_desktop_config.json")
        ),
    ]
    for jpath in json_paths:
        if not jpath.exists():
            continue
        data = _load_json(jpath)
        servers = data.get("mcpServers")
        if isinstance(servers, dict) and "telegram" in servers:
            servers.pop("telegram", None)
            _save_json(jpath, data)
            cleaned.append(jpath)

    codex_toml = home / ".codex" / "config.toml"
    if codex_toml.exists():
        try:
            tdata = toml.load(codex_toml)
            mservers = tdata.get("mcp_servers")
            if isinstance(mservers, dict) and "telegram" in mservers:
                mservers.pop("telegram", None)
                tmp = codex_toml.with_suffix(".toml.tmp")
                tmp.write_text(toml.dumps(tdata), encoding="utf-8")
                os.replace(tmp, codex_toml)
                cleaned.append(codex_toml)
        except Exception:
            pass

    skill_dirs = [
        home / ".gemini" / "config" / "skills" / "tgbot",
        home / ".agents" / "skills" / "tgbot",
        home / ".gemini" / "antigravity" / "skills" / "tgbot",
        home / ".claude" / "skills" / "tgbot",
        home / ".codex" / "skills" / "tgbot",
    ]
    for sdir in skill_dirs:
        if sdir.exists():
            shutil.rmtree(sdir, ignore_errors=True)
            cleaned.append(sdir)

    extra_files = [
        home / ".gemini" / "antigravity" / "global_workflows" / "tgbot.md",
        home / ".claude" / "commands" / "tgbot.md",
        home / ".codex" / "prompts" / "tgbot.md",
    ]
    for fpath in extra_files:
        if fpath.exists():
            fpath.unlink(missing_ok=True)
            cleaned.append(fpath)

    return cleaned
