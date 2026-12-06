"""Unified configuration management for Telegram MCP Server v2.

Precedence (highest to lowest):
1. Environment variables (TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, etc.)
2. Shared local config file (~/.telegram-mcp/config.json)
3. Built-in defaults
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any


def get_home_dir() -> Path:
    """Return the Telegram MCP Server state directory (~/.telegram-mcp)."""
    override = os.getenv("TELEGRAM_MCP_HOME")
    if override:
        return Path(override).expanduser().resolve()
    return Path.home() / ".telegram-mcp"


def get_config_file() -> Path:
    """Return path to shared config file (~/.telegram-mcp/config.json)."""
    return get_home_dir() / "config.json"


def get_db_path() -> Path:
    """Return path to SQLite WAL state database."""
    override = os.getenv("TELEGRAM_MCP_DB_PATH")
    if override:
        return Path(override).expanduser().resolve()
    return get_home_dir() / "state.db"


def get_lock_path() -> Path:
    """Return path to leader-election lock file."""
    return get_home_dir() / "bot.lock"


def get_daemon_pid_path() -> Path:
    """Return path to standalone daemon PID file."""
    return get_home_dir() / "daemon.pid"


def get_log_dir() -> Path:
    """Return directory for server and daemon logs."""
    return get_home_dir() / "logs"


def get_uploads_dir() -> Path:
    """Return directory for files/photos downloaded from Telegram."""
    return get_home_dir() / "uploads"


def load_file_config(config_path: Path | None = None) -> dict[str, Any]:
    """Load JSON config file if present."""
    path = config_path or get_config_file()
    if not path.exists():
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_file_config(data: dict[str, Any], config_path: Path | None = None) -> Path:
    """Persist shared config file with restrictive permissions (0700 dir / 0600 file on POSIX)."""
    from .security import ensure_private_dir, ensure_private_file

    path = config_path or get_config_file()
    ensure_private_dir(path.parent)
    tmp_path = path.with_suffix(".json.tmp")
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
    ensure_private_file(tmp_path)
    os.replace(tmp_path, path)
    ensure_private_file(path)
    return path


def _parse_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _parse_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _parse_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _parse_id_tuple(*sources: Any) -> tuple[str, ...]:
    ids: list[str] = []
    for src in sources:
        if src is None:
            continue
        if isinstance(src, (list, tuple, set)):
            items = [str(x) for x in src]
        else:
            items = str(src).split(",")
        for item in items:
            cleaned = item.strip()
            if cleaned and cleaned not in ids:
                ids.append(cleaned)
    return tuple(ids)


@dataclass(frozen=True)
class Settings:
    """Resolved runtime settings."""

    bot_token: str = ""
    chat_id: str = ""
    user_id: str = ""
    proxy_url: str = ""
    allowed_chat_ids: tuple[str, ...] = ()
    allowed_user_ids: tuple[str, ...] = ()
    session_id: str | None = None
    client_hint: str | None = None
    max_wait: int = 604800  # 7 days upper cap
    default_cli_wait: int = 86400  # 24 hours persistent wait on CLI
    default_app_wait: int = (
        86400  # 24 hours persistent wait on coding Desktop Apps (with 15s MCP progress keepalives)
    )
    default_desktop_wait: int = 50  # Safe under 60s hard Claude Desktop MCP timeout
    wait_timeout_override: int | None = None
    local_poll_min: float = 0.5
    local_poll_max: float = 3.0
    progress_interval: float = 15.0
    heartbeat_interval: float = 15.0
    stale_session_seconds: int = 90
    action_ttl_seconds: int = 86400  # 24 hours
    enable_legacy_tools: bool = False

    @property
    def primary_user_id(self) -> str:
        if self.user_id:
            return self.user_id
        if self.allowed_user_ids:
            return self.allowed_user_ids[0]
        if self.chat_id and self.chat_id.isdigit() and int(self.chat_id) > 0:
            return self.chat_id
        for cid in self.allowed_chat_ids:
            if cid.isdigit() and int(cid) > 0:
                return cid
        return ""

    @property
    def primary_chat_id(self) -> str:
        if self.chat_id:
            return self.chat_id
        if self.user_id:
            return self.user_id
        if self.allowed_chat_ids:
            return self.allowed_chat_ids[0]
        return self.allowed_user_ids[0] if self.allowed_user_ids else ""

    @property
    def effective_allowed_user_ids(self) -> tuple[str, ...]:
        combined = _parse_id_tuple(self.user_id, self.allowed_user_ids)
        if combined:
            return tuple(uid for uid in combined if uid.isdigit() and int(uid) > 0)
        # Backward-compatible fallback ONLY for positive personal private chat IDs
        fallback = _parse_id_tuple(self.chat_id, self.allowed_chat_ids)
        return tuple(uid for uid in fallback if uid.isdigit() and int(uid) > 0)

    @property
    def effective_allowed_chat_ids(self) -> tuple[str, ...]:
        combined = _parse_id_tuple(
            self.chat_id, self.user_id, self.allowed_chat_ids, self.allowed_user_ids
        )
        return tuple(cid for cid in combined if cid.isdigit() and int(cid) > 0)

    def is_chat_authorized(
        self,
        chat_id: int | str | None,
        user_id: int | str | None = None,
        *,
        chat_type: str | None = None,
    ) -> bool:
        """Strictly authorize ONLY 1-on-1 private chats from whitelisted personal user IDs."""
        if chat_type is not None and str(chat_type).lower() != "private":
            return False

        allowed_chats = self.effective_allowed_chat_ids
        allowed_users = self.effective_allowed_user_ids
        if not allowed_chats or not allowed_users:
            return False
        if chat_id is None or user_id is None:
            return False

        cid_str = str(chat_id).strip()
        uid_str = str(user_id).strip()
        if not (cid_str.isdigit() and int(cid_str) > 0):
            return False
        if not (uid_str.isdigit() and int(uid_str) > 0):
            return False

        return (cid_str in allowed_chats) and (uid_str in allowed_users)

    def validate(self) -> None:
        from .security import validate_private_user_id

        if not self.bot_token:
            raise ValueError(
                "TELEGRAM_BOT_TOKEN is not configured. "
                "Run `telegram-mcp-server setup` or set TELEGRAM_BOT_TOKEN."
            )
        target_id = self.primary_chat_id
        if not target_id:
            raise ValueError(
                "TELEGRAM_USER_ID / TELEGRAM_CHAT_ID is not configured. "
                "Run `telegram-mcp-server setup` to bind your personal Telegram User ID."
            )
        ok_chat, reason_chat = validate_private_user_id(target_id)
        if not ok_chat:
            raise ValueError(reason_chat)

        if self.user_id:
            ok_user, reason_user = validate_private_user_id(self.user_id)
            if not ok_user:
                raise ValueError(reason_user)

    def get_default_wait_seconds(self, client_type: str | bool = False) -> int:
        if self.wait_timeout_override is not None:
            return max(5, min(self.wait_timeout_override, self.max_wait))
        if isinstance(client_type, bool):
            return self.default_desktop_wait if client_type else self.default_cli_wait
        ct = (client_type or "").lower()
        if ct == "claude-desktop":
            return self.default_desktop_wait
        if any(tag in ct for tag in ("app", "desktop", "ide")):
            return self.default_app_wait
        return self.default_cli_wait


def load_settings(config_path: Path | None = None) -> Settings:
    """Build Settings from environment variables and shared config file."""
    file_cfg = load_file_config(config_path)

    bot_token = (os.getenv("TELEGRAM_BOT_TOKEN") or file_cfg.get("bot_token") or "").strip()
    user_id = str(os.getenv("TELEGRAM_USER_ID") or file_cfg.get("user_id") or "").strip()
    chat_id = str(os.getenv("TELEGRAM_CHAT_ID") or file_cfg.get("chat_id") or "").strip()
    proxy_url = str(os.getenv("TELEGRAM_PROXY") or file_cfg.get("proxy_url") or "").strip()

    allowed_chat_env = os.getenv("TELEGRAM_ALLOWED_CHAT_IDS")
    allowed_user_env = os.getenv("TELEGRAM_ALLOWED_USER_IDS")

    allowed_users = _parse_id_tuple(
        user_id,
        allowed_user_env if allowed_user_env is not None else file_cfg.get("allowed_user_ids"),
    )
    allowed_chats = _parse_id_tuple(
        chat_id,
        user_id,
        allowed_chat_env if allowed_chat_env is not None else file_cfg.get("allowed_chat_ids"),
        allowed_users,
    )

    if not user_id and allowed_users:
        user_id = allowed_users[0]
    if not chat_id:
        chat_id = user_id or (allowed_chats[0] if allowed_chats else "")

    wait_override_raw = os.getenv("TELEGRAM_WAIT_TIMEOUT") or file_cfg.get("wait_timeout")
    wait_override = (
        _parse_int(wait_override_raw, 0) if wait_override_raw not in (None, "") else None
    )
    if wait_override is not None and wait_override <= 0:
        wait_override = None

    return Settings(
        bot_token=bot_token,
        chat_id=chat_id,
        user_id=user_id,
        proxy_url=proxy_url,
        allowed_chat_ids=allowed_chats,
        allowed_user_ids=allowed_users,
        session_id=(os.getenv("TELEGRAM_SESSION") or "").strip() or None,
        client_hint=(os.getenv("TELEGRAM_CLIENT") or "").strip() or None,
        max_wait=_parse_int(os.getenv("TELEGRAM_MAX_WAIT") or file_cfg.get("max_wait"), 604800),
        default_cli_wait=_parse_int(
            os.getenv("TELEGRAM_CLI_WAIT") or file_cfg.get("cli_wait"), 86400
        ),
        default_app_wait=_parse_int(
            os.getenv("TELEGRAM_APP_WAIT") or file_cfg.get("app_wait"), 86400
        ),
        default_desktop_wait=_parse_int(
            os.getenv("TELEGRAM_DESKTOP_WAIT") or file_cfg.get("desktop_wait"), 50
        ),
        wait_timeout_override=wait_override,
        local_poll_min=_parse_float(
            os.getenv("TELEGRAM_LOCAL_POLL_MIN") or file_cfg.get("local_poll_min"), 0.5
        ),
        local_poll_max=_parse_float(
            os.getenv("TELEGRAM_LOCAL_POLL_MAX") or file_cfg.get("local_poll_max"), 3.0
        ),
        progress_interval=_parse_float(
            os.getenv("TELEGRAM_PROGRESS_INTERVAL") or file_cfg.get("progress_interval"), 15.0
        ),
        heartbeat_interval=_parse_float(
            os.getenv("TELEGRAM_HEARTBEAT_INTERVAL") or file_cfg.get("heartbeat_interval"), 15.0
        ),
        stale_session_seconds=_parse_int(
            os.getenv("TELEGRAM_STALE_SECONDS") or file_cfg.get("stale_session_seconds"), 90
        ),
        action_ttl_seconds=_parse_int(
            os.getenv("TELEGRAM_ACTION_TTL") or file_cfg.get("action_ttl_seconds"), 86400
        ),
        enable_legacy_tools=_parse_bool(
            os.getenv("TELEGRAM_LEGACY_TOOLS") or file_cfg.get("enable_legacy_tools"), False
        ),
    )
