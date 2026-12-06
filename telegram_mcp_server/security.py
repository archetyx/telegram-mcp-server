"""Security guardrails: token redaction, private user-ID validation, and secret-file protection."""

from __future__ import annotations

import fnmatch
import logging
import os
import re
import stat
from pathlib import Path
from typing import Iterable

MAX_TELEGRAM_FILE_BYTES = 50 * 1024 * 1024  # 50 MB Telegram Bot API upload limit

# Matches Telegram Bot API URLs/tokens such as `bot123456789:AAbbCCdd_123-xyz` or raw `123456789:AA...`
_BOT_URL_TOKEN_RE = re.compile(r"bot\d{3,}:[A-Za-z0-9_-]{6,}")
_RAW_BOT_TOKEN_RE = re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{20,}\b")
_PROXY_AUTH_RE = re.compile(r"((?:https?|socks5h?)://)([^/\s:@]+:[^/\s@]+)@")

# Directories that must NEVER be browsed or exfiltrated via Telegram
SENSITIVE_DIR_NAMES: frozenset[str] = frozenset(
    {
        ".ssh",
        ".aws",
        ".gnupg",
        ".kube",
        ".azure",
        ".telegram-mcp",
        ".git",
        ".npm",
        ".docker",
        "keychains",
    }
)

SENSITIVE_DIR_SUFFIXES: tuple[tuple[str, ...], ...] = (
    (".config", "gcloud"),
    (".config", "gh"),
    (".config", "hub"),
    (".config", "op"),
)

SAFE_ENV_TEMPLATES: frozenset[str] = frozenset(
    {
        ".env.example",
        ".env.sample",
        ".env.template",
        ".env.dist",
        ".env.defaults",
        ".env.schema",
    }
)

SENSITIVE_EXACT_FILENAMES: frozenset[str] = frozenset(
    {
        ".env",
        ".npmrc",
        ".pypirc",
        ".netrc",
        ".pgpass",
        ".my.cnf",
        ".git-credentials",
        "id_rsa",
        "id_ed25519",
        "id_ecdsa",
        "id_dsa",
        "authorized_keys",
        "known_hosts",
        "credentials",
        "credentials.json",
        "application_default_credentials.json",
        "cookies.sqlite",
        "login data",
        "web data",
        "shadow",
        "gshadow",
        "master.key",
    }
)

SENSITIVE_FILE_GLOBS: tuple[str, ...] = (
    ".env.*",
    "*.env",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.jks",
    "*.keystore",
    "*.kdbx",
    "*.ovpn",
    "id_rsa.*",
    "id_ed25519.*",
    "id_ecdsa.*",
    "id_dsa.*",
    "*service-account*.json",
    "*service_account*.json",
    "*client_secret*.json",
)


def redact_secrets(text: str, extra_secrets: Iterable[str] = ()) -> str:
    """Mask Telegram Bot tokens, proxy credentials, and explicit secrets from logs/errors."""
    if not text:
        return ""
    masked = _BOT_URL_TOKEN_RE.sub("bot***REDACTED***", text)
    masked = _RAW_BOT_TOKEN_RE.sub("***REDACTED_TOKEN***", masked)
    masked = _PROXY_AUTH_RE.sub(r"\1***REDACTED***@", masked)
    for secret in extra_secrets:
        cleaned = (secret or "").strip()
        if cleaned and len(cleaned) >= 6 and cleaned in masked:
            masked = masked.replace(cleaned, "***REDACTED***")
    return masked


def safe_error_message(exc: BaseException, bot_token: str = "") -> str:
    """Format an exception safely without leaking bot tokens or secret URLs."""
    raw = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
    return redact_secrets(raw, extra_secrets=(bot_token,) if bot_token else ())


class SecretRedactingFilter(logging.Filter):
    """Logging filter that scrubs bot tokens from every log record and exception."""

    def __init__(self, extra_secrets: Iterable[str] = ()):
        super().__init__()
        self._extra = tuple(s for s in extra_secrets if s)

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            scrubbed = redact_secrets(rendered, self._extra)
            if scrubbed != rendered:
                record.msg = scrubbed
                record.args = ()
            if record.exc_info and record.exc_info[1] is not None:
                exc_str = str(record.exc_info[1])
                if redact_secrets(exc_str, self._extra) != exc_str:
                    record.exc_text = safe_error_message(record.exc_info[1])
                    record.exc_info = None
        except Exception:
            pass
        return True


def ensure_private_dir(path: Path) -> Path:
    """Create a directory and restrict POSIX permissions to 0700 (owner only)."""
    path.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        try:
            os.chmod(path, stat.S_IRWXU)
        except OSError:
            pass
    return path


def ensure_private_file(path: Path) -> Path:
    """Restrict an existing file's POSIX permissions to 0600 (owner read/write only)."""
    if os.name != "nt" and path.exists():
        try:
            os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass
    return path


def validate_private_user_id(value: str | int | None) -> tuple[bool, str]:
    """Validate that a Telegram User/Chat ID is a positive personal integer (NOT a group/channel).

    In Telegram:
    - Personal User IDs & 1-on-1 private chat IDs are strictly positive integers (> 0).
    - Group chats (-123456) and Supergroups/Channels (-1001234567890) are negative integers.
    - Public channels/usernames start with '@'.
    """
    raw = str(value or "").strip()
    if not raw:
        return False, "Telegram User ID 不能为空（必须填写你个人的正整数 User ID）。"
    if raw.startswith("@"):
        return (
            False,
            f"禁止使用公开用户名/频道 '{raw}'：必须绑定你个人的数字 User ID（正整数）。",
        )
    if raw.startswith("-"):
        return (
            False,
            f"检测到群组/频道负数 ID '{raw}'！为防止代码与 Bot Token 在群聊泄露，仅允许 1对1 个人私聊（正整数 User ID）。",
        )
    if not raw.isdigit():
        return False, f"无效的 Telegram User ID '{raw}'：必须为纯数字正整数（例如 123456789）。"
    if int(raw) <= 0:
        return False, f"无效的 Telegram User ID '{raw}'：必须大于 0。"
    return True, raw


def _check_single_path_sensitivity(path: Path) -> tuple[bool, str]:
    parts_lower = [p.lower() for p in path.parts]

    # Check sensitive directory names anywhere in path
    for seg in parts_lower[:-1]:
        if seg in SENSITIVE_DIR_NAMES:
            return True, f"安全护栏拦截：禁止读取或外发机密目录 '{seg}' 下的文件"

    # Check multi-segment directory suffixes (e.g. ~/.config/gcloud, ~/.config/gh)
    for suffix in SENSITIVE_DIR_SUFFIXES:
        n = len(suffix)
        for idx in range(0, max(0, len(parts_lower) - n)):
            if tuple(parts_lower[idx : idx + n]) == suffix:
                joined = "/".join(suffix)
                return True, f"安全护栏拦截：禁止读取或外发凭据目录 '{joined}' 下的文件"

    name_lower = path.name.lower()
    if name_lower in SAFE_ENV_TEMPLATES:
        return False, ""

    if name_lower in SENSITIVE_EXACT_FILENAMES:
        return True, f"安全护栏拦截：禁止外发敏感凭据/密钥文件 '{path.name}'"

    for pattern in SENSITIVE_FILE_GLOBS:
        if fnmatch.fnmatch(name_lower, pattern):
            return True, f"安全护栏拦截：禁止外发匹配机密规则 ({pattern}) 的文件 '{path.name}'"

    # Guard system password files explicitly
    posix_str = path.as_posix().lower()
    if posix_str in {"/etc/passwd", "/etc/shadow", "/etc/sudoers"}:
        return True, f"安全护栏拦截：禁止访问系统敏感文件 '{path}'"

    return False, ""


def is_sensitive_path(path: str | Path) -> tuple[bool, str]:
    """Return (True, reason) if `path` (raw or symlink-resolved) targets credentials or keys."""
    raw = Path(path).expanduser()
    blocked, reason = _check_single_path_sensitivity(raw)
    if blocked:
        return True, reason
    try:
        resolved = raw.resolve()
        blocked_res, reason_res = _check_single_path_sensitivity(resolved)
        if blocked_res:
            return True, reason_res
    except Exception:
        pass
    return False, ""


def format_file_size(num_bytes: int) -> str:
    """Format byte count as human-readable size (e.g. 4.2 KB, 1.8 MB)."""
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.1f} MB"


def validate_outbound_file_path(
    file_path: str | Path,
    *,
    workspace_path: str = "",
    require_within_workspace: bool = False,
    max_bytes: int = MAX_TELEGRAM_FILE_BYTES,
) -> tuple[Path | None, str]:
    """Validate a local file before sending it to Telegram.

    - Blocks all super-secret paths (`~/.ssh`, `~/.aws`, `~/.telegram-mcp`, `.env*`, `*.pem`, `*.key`, etc.)
      including symlink escapes.
    - When `require_within_workspace=True` (mobile `/file` command), strictly confines access inside `workspace_path`.
    - Enforces Telegram's 50MB Bot API upload ceiling upfront with a clear message.
    """
    raw_str = str(file_path or "").strip()
    if not raw_str:
        return None, "文件路径不能为空。"

    raw = Path(raw_str).expanduser()
    if not raw.is_absolute():
        base = Path(workspace_path).expanduser() if workspace_path else Path.cwd()
        candidate = base / raw
    else:
        candidate = raw

    # Check sensitivity BEFORE and AFTER resolving symlinks
    blocked_raw, reason_raw = _check_single_path_sensitivity(candidate)
    if blocked_raw:
        return None, reason_raw

    try:
        resolved = candidate.resolve()
    except Exception as exc:
        return None, f"无法解析文件路径: {exc}"

    if require_within_workspace:
        if not workspace_path:
            return None, "当前会话未绑定工作目录，禁止远程读取文件。"
        try:
            ws_root = Path(workspace_path).expanduser().resolve()
            if resolved != ws_root and not resolved.is_relative_to(ws_root):
                return None, "安全限制：禁止访问项目工作目录之外的文件。"
        except Exception:
            return None, "安全限制：无法验证工作目录边界。"

    blocked_res, reason_res = _check_single_path_sensitivity(resolved)
    if blocked_res:
        return None, reason_res

    if not resolved.exists():
        return None, f"文件不存在: {resolved}"
    if not resolved.is_file():
        return None, f"路径不是普通文件: {resolved}"

    try:
        size = resolved.stat().st_size
    except OSError as exc:
        return None, f"无法读取文件信息: {exc}"

    if max_bytes > 0 and size > max_bytes:
        return (
            None,
            f"文件过大 ({format_file_size(size)})，超出 Telegram Bot API 50 MB 传输上限。",
        )

    return resolved, ""
