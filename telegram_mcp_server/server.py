"""Next-Gen MCP 2.x Server for Telegram Mobile Bridge (100% Pure Official MCP).

Designed for Antigravity Desktop App / `agy` CLI, Claude Code Desktop App / `claude` CLI,
Claude Desktop, and Codex Desktop App / `codex` CLI over both `stdio` and `streamable-http`.
Strictly bridges rich multi-format outputs, interactive choices, and mobile replies between
the developer's private Telegram and official sessions — zero OAuth proxying, zero CLI wrapping.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import platform
import re
import secrets
import subprocess
import time
from pathlib import Path
from typing import Any, Literal
from urllib.parse import unquote, urlparse

from mcp.server.mcpserver import Context, MCPServer
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from .config import Settings, load_settings
from .security import safe_error_message, validate_outbound_file_path
from .storage import (
    InboxMessage,
    SessionRecord,
    StateStore,
    generate_session_id,
    sanitize_slug,
)
from .telegram_api import (
    TelegramClient,
    build_inline_keyboard_rows,
    build_multiselect_keyboard,
    client_badge,
    escape_html,
    format_question_html,
    format_report_html,
    format_session_header,
)

logger = logging.getLogger(__name__)

EXIT_SENTINEL = "__EXIT_REMOTE_MODE__"

_EXACT_EXIT_PHRASES = frozenset(
    {
        "exit",
        "quit",
        "/exit",
        "/close",
        "stop remote",
        "退出",
        "结束",
        "退出远程",
        "结束远程",
        "结束等待",
        "退出等待",
        "退出无人值守",
        "结束无人值守",
        "不用等了",
        "可以退出了",
    }
)

_NATURAL_EXIT_RE = re.compile(
    r"^(?:好的?|ok|okay|行|可以了?|收到)?[\s,，。!！~]*"
    r"(?:退出(?:远程|等待|无人值守|模式)?|结束(?:远程|等待|无人值守)|不用再?等了?|stop\s+remote)"
    r"[\s吧啦呀了!！。.~]*$",
    re.IGNORECASE,
)

MAX_CLAUDE_DESKTOP_EMPTY_CHUNKS = 3

SERVER_INSTRUCTIONS = """
Telegram MCP Server is a pure, secure mobile I/O bridge between this AI coding session and the
developer's private Telegram app.

Core tools (5 focused primitives):
1. `telegram_register_session` — Bind or update workspace `project_path` and short `alias` (recommended first step in Desktop Apps whose process cwd may be `/` or `$HOME`).
2. `telegram_report` — Unified rich outbound delivery: send Markdown summaries, collapsible long `details`, optional syntax-highlighted `code`, local `files` (screenshots/photo albums, `.md`, `.docx`, `.xlsx`, `.pptx`, `.pdf`), and optional URL link buttons or follow-up `actions`.
3. `telegram_ask` — Unified interactive prompt: send a question, multiple-choice `options` (single-select or `multi_select=True` checkboxes), or `kind="approval"` with optional reference `files` / `urls`, and atomically wait for the user's answer.
4. `telegram_wait` — Wait for the next mobile instruction when explicitly running in continuous remote-control loop mode. Stops cleanly on `[EXIT_REMOTE_MODE]`, `[WAIT_TIMEOUT]`, or `[WAIT_INTERRUPTED]`.
5. `telegram_check_inbox` — Non-blocking check for queued mobile hints/corrections during long multi-step tasks.

Important anti-loop rules:
- Only attach `actions` callback buttons on `telegram_report` when you are immediately calling `telegram_wait` afterwards; for one-shot reports where you stop locally, omit callback `actions` (URL link buttons are always fine).
- Never re-send duplicate questions or loop indefinitely on `[WAIT_TIMEOUT]`.
""".strip()


def is_exit_intent(text: str, msg_type: str = "text") -> bool:
    """Detect intentional remote-mode exit without false-positiving on coding tasks mentioning 'exit'."""
    raw = (text or "").strip()
    if not raw:
        return False
    if raw == EXIT_SENTINEL:
        return True
    if msg_type == "system" and raw.lower() in {"exit", EXIT_SENTINEL.lower()}:
        return True
    stripped = raw.strip(" \t\r\n.,!?;:。，！？；：~").lower()
    if stripped in _EXACT_EXIT_PHRASES:
        return True
    if len(raw) <= 24 and _NATURAL_EXIT_RE.match(raw):
        return True
    return False


class ActionButton(BaseModel):
    """Clickable button attached to a Telegram report (either a callback instruction or a web URL)."""

    text: str = Field(..., description="Short button label shown on mobile Telegram")
    action: str = Field(
        default="",
        description="Instruction delivered back to AI if clicked (leave empty when `url` is set)",
    )
    url: str = Field(
        default="",
        description="Optional https:// URL opened directly in Telegram mobile browser when tapped",
    )
    emoji: str = Field(default="", description="Optional leading emoji")


class LinkButton(BaseModel):
    """Clickable URL link button attached alongside a question or report."""

    text: str = Field(..., description="Short button label (e.g. '打开预览页面', '查看 PR')")
    url: str = Field(..., description="https:// or http:// URL opened on mobile")
    emoji: str = Field(default="🌐", description="Optional leading emoji")


class QuestionOption(BaseModel):
    """Clickable choice button attached to a `telegram_ask` prompt."""

    text: str = Field(
        ..., description="Option label (compact text on button; full text shown in body if long)"
    )
    value: str = Field(..., description="Answer value returned when user selects this option")
    emoji: str = Field(default="", description="Optional leading emoji")
    description: str = Field(
        default="",
        description="Optional fuller explanation rendered in the numbered question body on mobile",
    )


def _detect_parent_process_name() -> str:
    """Inspect up to 3 ancestor processes on Linux/macOS to identify GUI Desktop Apps vs CLIs."""
    parts: list[str] = []
    pid = os.getppid()
    seen: set[int] = set()

    for _ in range(3):
        if not pid or pid <= 1 or pid in seen:
            break
        seen.add(pid)

        proc_dir = Path(f"/proc/{pid}")
        if proc_dir.exists():
            try:
                cmdline = (
                    (proc_dir / "cmdline")
                    .read_bytes()
                    .replace(b"\x00", b" ")
                    .decode("utf-8", errors="ignore")
                    .strip()
                )
                comm = (proc_dir / "comm").read_text(encoding="utf-8", errors="ignore").strip()
                if cmdline:
                    parts.append(cmdline)
                elif comm:
                    parts.append(comm)
                stat_text = (proc_dir / "stat").read_text(encoding="utf-8", errors="ignore")
                rparen = stat_text.rfind(")")
                if rparen != -1:
                    fields = stat_text[rparen + 2 :].split()
                    pid = int(fields[1]) if len(fields) > 1 else 0
                else:
                    pid = 0
                continue
            except Exception:
                break

        if os.name != "nt":
            try:
                res = subprocess.run(
                    ["ps", "-o", "ppid=,args=", "-p", str(pid)],
                    capture_output=True,
                    text=True,
                    timeout=0.5,
                    check=False,
                )
                line = (res.stdout or "").strip()
                if not line:
                    break
                tokens = line.split(None, 1)
                if len(tokens) == 2:
                    next_pid_str, args_str = tokens
                    parts.append(args_str.strip())
                    pid = int(next_pid_str) if next_pid_str.isdigit() else 0
                else:
                    break
            except Exception:
                break
        else:
            break

    return " ".join(parts).lower()[:600]


def _default_cwd() -> str:
    try:
        return str(Path.cwd().resolve())
    except Exception:
        return ""


def _is_generic_path(path: str) -> bool:
    """Return True if path is unset or a generic Desktop App launch cwd (`/` or `$HOME`)."""
    cleaned = (path or "").strip()
    if not cleaned:
        return True
    try:
        p = Path(cleaned).expanduser().resolve()
        if p == Path(p.anchor):
            return True
        if p == Path.home().resolve():
            return True
    except Exception:
        return cleaned in {"/", "~"}
    return False


def detect_client_type(
    settings: Settings,
    client_name_from_mcp: str = "",
    *,
    parent_process: str | None = None,
    cwd: str | None = None,
    system: str | None = None,
) -> str:
    """Identify the connecting AI surface (Antigravity / Claude Code / Codex, App vs CLI)."""
    if settings.client_hint:
        return settings.client_hint.lower()

    raw = (client_name_from_mcp or "").lower().strip()
    parent = parent_process.lower() if parent_process is not None else _detect_parent_process_name()
    combined = f"{raw} {parent}".strip()
    sys_name = system if system is not None else platform.system()
    resolved_cwd = cwd if cwd is not None else _default_cwd()
    mac_root_gui = sys_name == "Darwin" and resolved_cwd == "/"

    gui_markers = (
        "app",
        "desktop",
        "electron",
        "ide",
        ".app/",
        "language_server",
        "helper",
        "jetski",
    )

    if (
        "antigravity" in combined
        or "agy" in combined
        or "jetski" in combined
        or os.getenv("ANTIGRAVITY_SESSION")
    ):
        if any(k in combined for k in gui_markers) or mac_root_gui:
            return "antigravity-app"
        if re.search(r"(?:^|[\s/_.-])cli(?:$|[\s/_.-])", combined) or "agy" in raw:
            return "antigravity-cli"
        if "antigravity" in raw:
            return "antigravity-app"
        return "antigravity-cli"

    if "codex" in combined or os.getenv("CODEX_SANDBOX") or os.getenv("CODEX_THREAD_ID"):
        if (
            any(k in combined for k in ("app", "desktop", "chatgpt", ".app/", "electron"))
            or mac_root_gui
        ):
            return "codex-app"
        return "codex-cli"

    if "claude" in combined or os.getenv("CLAUDECODE") or os.getenv("CLAUDE_CODE_ENTRYPOINT"):
        if (
            "desktop" in combined
            or "claude-ai" in raw
            or "/claude.app/" in combined
            or (mac_root_gui and "code" not in combined and not os.getenv("CLAUDECODE"))
        ):
            return "claude-desktop"
        return "claude-code"

    if raw:
        return sanitize_slug(raw, fallback="mcp-client", max_len=20)
    return "mcp-client"


def _client_prefix(client_type: str) -> str:
    mapping = {
        "antigravity-app": "agy-app",
        "antigravity-ide": "agy-ide",
        "antigravity-cli": "agy",
        "claude-desktop": "claude-app",
        "claude-code": "claude",
        "codex-app": "codex-app",
        "codex-cli": "codex",
    }
    return mapping.get(client_type, sanitize_slug(client_type, fallback="mcp", max_len=10))


def _uri_to_local_path(uri: str) -> str | None:
    try:
        parsed = urlparse(uri)
        if parsed.scheme != "file":
            return None
        path_str = unquote(parsed.path)
        if (
            os.name == "nt"
            and path_str.startswith("/")
            and len(path_str) > 2
            and path_str[2] == ":"
        ):
            path_str = path_str[1:]
        p = Path(path_str).expanduser().resolve()
        if p.exists() and p.is_dir():
            return str(p)
    except Exception:
        return None
    return None


def _local_poll_interval(elapsed: float, min_sec: float, max_sec: float) -> float:
    """Fast local SQLite poll interval (zero Telegram API cost)."""
    if elapsed < 30:
        return min_sec
    if elapsed < 180:
        return min(max_sec, max(min_sec, 1.0))
    if elapsed < 600:
        return min(max_sec, max(min_sec, 2.0))
    return max_sec


def _format_duration(seconds: float) -> str:
    """Format seconds into compact human-readable duration (e.g., 15s, 3m 20s, 24h)."""
    total = max(0, int(seconds))
    if total < 60:
        return f"{total}s"
    if total < 3600:
        mins, secs = divmod(total, 60)
        return f"{mins}m {secs}s" if secs else f"{mins}m"
    hours, rem = divmod(total, 3600)
    mins = rem // 60
    if hours >= 24 and hours % 24 == 0 and mins == 0:
        days = hours // 24
        return f"{days}d" if days > 1 else "24h"
    return f"{hours}h {mins:02d}m" if mins else f"{hours}h"


def _resolve_and_validate_files(
    raw_files: list[str] | None, workspace_path: str
) -> tuple[list[Path], str]:
    """Validate all requested outbound files against secret-exfiltration guardrails."""
    if not raw_files:
        return [], ""
    validated: list[Path] = []
    for item in raw_files[:10]:
        resolved, err = validate_outbound_file_path(
            item,
            workspace_path=workspace_path,
            require_within_workspace=False,
        )
        if err or resolved is None:
            return [], err or f"Invalid file: {item}"
        validated.append(resolved)
    return validated, ""


class ServerRuntime:
    """Tracks per-connection MCP sessions, heartbeats, anti-loop counters, and Telegram API calls."""

    def __init__(
        self,
        settings: Settings,
        store: StateStore,
        api: TelegramClient,
        *,
        transport_mode: str = "stdio",
    ):
        self.settings = settings
        self.store = store
        self.api = api
        self.transport_mode = transport_mode
        self._conn_sessions: dict[str, str] = {}
        self._path_sessions: dict[str, str] = {}
        self._owned_sessions: set[str] = set()
        self._empty_wait_streaks: dict[str, int] = {}
        self._heartbeat_task: asyncio.Task[None] | None = None

    def _conn_key(self, ctx: Context | None) -> str:
        """Return a stable connection key across tool calls."""
        if ctx is not None:
            try:
                rc = getattr(ctx, "request_context", None)
                req = getattr(rc, "request", None) if rc is not None else None
                headers = getattr(req, "headers", None) if req is not None else None
                if headers is not None:
                    mcp_sid = headers.get("mcp-session-id") or headers.get("Mcp-Session-Id")
                    if mcp_sid:
                        return f"http-{mcp_sid}"
            except Exception:
                pass

        if self.transport_mode == "stdio":
            return "stdio"

        if ctx is not None:
            try:
                mcp_sess = ctx.session
                underlying = getattr(mcp_sess, "_connection", None)
                if underlying is not None:
                    return f"conn-{id(underlying)}"
            except Exception:
                pass
        return "default"

    async def _inspect_mcp_context(self, ctx: Context | None) -> tuple[str, str]:
        """Extract client name and first root workspace path from MCP session."""
        client_name = ""
        root_path = ""
        if ctx is None:
            return client_name, root_path
        try:
            mcp_sess = ctx.session
            params = getattr(mcp_sess, "client_params", None)
            client_info = getattr(params, "client_info", None) or getattr(
                params, "clientInfo", None
            )
            if client_info is not None:
                client_name = str(getattr(client_info, "name", "") or "")
            caps = getattr(mcp_sess, "client_capabilities", None)
            if caps and getattr(caps, "roots", None) is not None:
                try:
                    roots_res = await asyncio.wait_for(mcp_sess.list_roots(), timeout=2.0)
                    for root in getattr(roots_res, "roots", []) or []:
                        local = _uri_to_local_path(str(root.uri))
                        if local:
                            root_path = local
                            break
                except Exception:
                    pass
        except Exception:
            pass
        return client_name, root_path

    async def ensure_session(
        self,
        ctx: Context | None,
        *,
        session_id: str = "",
        explicit_name: str = "",
        project_path: str = "",
        current_task: str = "",
        alias: str = "",
        announce: bool = True,
        explicit_register: bool = False,
    ) -> SessionRecord:
        """Lazily register or reuse/update the session bound to this MCP connection.

        Supports multi-tab isolation on shared stdio: if a second tab registers with a distinct
        `session_name`, a distinct `alias`, or while another session on the same path is actively
        blocked in `waiting` state, an isolated session is created instead of clobbering the peer tab.
        """
        conn_key = self._conn_key(ctx)
        normalized_path = (
            str(Path(project_path).expanduser().resolve()) if project_path.strip() else ""
        )
        wanted_slug = (
            sanitize_slug(explicit_name, fallback="session", max_len=40)
            if explicit_name.strip()
            else ""
        )
        wanted_alias = alias.strip()

        def _conflicts_with_peer_tab(cand: SessionRecord) -> bool:
            if not explicit_register:
                return False
            if wanted_slug and cand.session_id != wanted_slug:
                return True
            if wanted_alias and cand.alias and cand.alias != wanted_alias:
                return True
            # If the existing session on this shared stdio process is currently blocked inside
            # `wait_for_reply` (`status == 'waiting'`) and no explicit `session_id` was passed,
            # a second concurrent tab is registering -> keep them isolated!
            if not session_id.strip() and cand.status == "waiting":
                return True
            return False

        # 1. Resolve an existing session to reuse
        sess: SessionRecord | None = None
        if session_id.strip():
            sess = self.store.resolve_session(session_id.strip())

        if sess is None and wanted_slug:
            candidate = self.store.get_session(wanted_slug)
            if candidate and (
                candidate.session_id in self._owned_sessions or candidate.pid == os.getpid()
            ):
                sess = candidate

        if sess is None and normalized_path and not _is_generic_path(normalized_path):
            path_sid = self._path_sessions.get(normalized_path)
            if path_sid:
                candidate = self.store.get_session(path_sid)
                if candidate and not _conflicts_with_peer_tab(candidate):
                    sess = candidate

        if sess is None and not wanted_slug:
            existing_sid = self._conn_sessions.get(conn_key)
            if existing_sid:
                candidate = self.store.get_session(existing_sid)
                if candidate:
                    is_different_workspace = (
                        explicit_register
                        and bool(normalized_path)
                        and not _is_generic_path(normalized_path)
                        and bool(candidate.project_path)
                        and not _is_generic_path(candidate.project_path)
                        and candidate.project_path != normalized_path
                    )
                    if not is_different_workspace and not _conflicts_with_peer_tab(candidate):
                        sess = candidate

        if sess is not None:
            updates: dict[str, Any] = {"pid": os.getpid(), "heartbeat_at": time.time()}
            if normalized_path:
                updates["project_path"] = normalized_path
            if current_task:
                updates["current_task"] = current_task[:200]
            if sess.status == "offline":
                updates["status"] = "idle"
            sess = self.store.update_session(sess.session_id, **updates) or sess
            if wanted_alias:
                self.store.set_alias(sess.session_id, wanted_alias)
                sess = self.store.get_session(sess.session_id) or sess

            self._conn_sessions[conn_key] = sess.session_id
            self._owned_sessions.add(sess.session_id)
            if sess.project_path and not _is_generic_path(sess.project_path):
                self._path_sessions[sess.project_path] = sess.session_id
            self._ensure_heartbeat_running()
            return sess

        # 2. Check SQLite for a resumable session on this exact workspace (survives reconnects/restarts!)
        self.store.refresh_liveness(self.settings.stale_session_seconds)
        mcp_client_name, root_path = await self._inspect_mcp_context(ctx)
        parent_proc = _detect_parent_process_name()
        client_type = detect_client_type(self.settings, mcp_client_name, parent_process=parent_proc)
        if normalized_path:
            resolved_path = normalized_path
        elif root_path:
            resolved_path = root_path
        else:
            resolved_path = _default_cwd()

        meta: dict[str, Any] = {}
        if mcp_client_name:
            meta["mcp_client_name"] = mcp_client_name
        if parent_proc:
            meta["parent_process"] = parent_proc[:200]

        if (
            resolved_path
            and not _is_generic_path(resolved_path)
            and not wanted_slug
            and not self.settings.session_id
        ):
            reusable = self.store.find_reusable_session_by_path(
                resolved_path, client_type=client_type, current_pid=os.getpid()
            )
            if reusable is not None and not _conflicts_with_peer_tab(reusable):
                updates = {
                    "pid": os.getpid(),
                    "status": "idle",
                    "heartbeat_at": time.time(),
                    "chat_id": self.settings.primary_chat_id or reusable.chat_id,
                }
                if current_task:
                    updates["current_task"] = current_task[:200]
                if meta:
                    updates["metadata"] = meta
                resumed = self.store.update_session(reusable.session_id, **updates) or reusable
                if wanted_alias:
                    self.store.set_alias(resumed.session_id, wanted_alias)
                    resumed = self.store.get_session(resumed.session_id) or resumed
                self._conn_sessions[conn_key] = resumed.session_id
                self._owned_sessions.add(resumed.session_id)
                self._path_sessions[resolved_path] = resumed.session_id
                self._ensure_heartbeat_running()
                return resumed

        # 3. Create a genuinely new session
        if wanted_slug:
            new_sid = wanted_slug
            if self.store.get_session(new_sid) is not None:
                new_sid = f"{wanted_slug[:34]}-{secrets.token_hex(2)}"
        elif self.settings.session_id and self.settings.session_id not in self._owned_sessions:
            new_sid = self.settings.session_id
        else:
            new_sid = generate_session_id(_client_prefix(client_type), resolved_path)

        session = self.store.upsert_session(
            new_sid,
            client_type=client_type,
            project_path=resolved_path,
            chat_id=self.settings.primary_chat_id,
            pid=os.getpid(),
            status="idle",
            current_task=current_task[:200] if current_task else "",
            alias=wanted_alias or None,
            metadata=meta or None,
        )
        self._conn_sessions[conn_key] = session.session_id
        self._owned_sessions.add(session.session_id)
        if session.project_path and not _is_generic_path(session.project_path):
            self._path_sessions[session.project_path] = session.session_id
        self._ensure_heartbeat_running()

        if announce and self.settings.bot_token and self.settings.primary_chat_id:
            try:
                header = format_session_header(
                    session.session_id,
                    alias=session.alias,
                    client_type=session.client_type,
                    event_icon="🟢",
                    title="新会话已接入",
                )
                msg = (
                    f"{header}\n"
                    f"🤖 客户端: {client_badge(session.client_type)}\n"
                    f"📁 目录: <code>{escape_html(session.project_path or '(未指定)')}</code>\n"
                    f"💡 发送 <code>/use {escape_html(session.short_name)}</code> 锁定此会话，或直接左滑回复本消息"
                )
                await self.api.send_message(
                    session.chat_id,
                    msg,
                    parse_mode="HTML",
                    disable_notification=True,
                    session_id=session.session_id,
                )
            except Exception as exc:
                logger.warning(
                    "Failed to send session registration notice: %s",
                    safe_error_message(exc, self.settings.bot_token),
                )

        return session

    def _ensure_heartbeat_running(self) -> None:
        if self._heartbeat_task is None or self._heartbeat_task.done():
            try:
                loop = asyncio.get_running_loop()
                self._heartbeat_task = loop.create_task(self._heartbeat_loop())
            except RuntimeError:
                pass

    async def _heartbeat_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(self.settings.heartbeat_interval)
                for sid in list(self._owned_sessions):
                    try:
                        self.store.heartbeat(sid, pid=os.getpid())
                    except Exception:
                        pass
        except asyncio.CancelledError:
            raise

    async def shutdown(self) -> None:
        if self._heartbeat_task and not self._heartbeat_task.done():
            self._heartbeat_task.cancel()
            try:
                await self._heartbeat_task
            except asyncio.CancelledError:
                pass
        for sid in list(self._owned_sessions):
            try:
                self.store.mark_offline(sid)
            except Exception:
                pass
        self._conn_sessions.clear()
        self._path_sessions.clear()
        self._owned_sessions.clear()
        self._empty_wait_streaks.clear()
        await self.api.aclose()

    async def wait_for_reply(
        self,
        session: SessionRecord,
        ctx: Context | None,
        *,
        timeout_seconds: float,
        question_id: str | None = None,
        min_created_at: float | None = None,
        batch_drain: bool = False,
        status_note: str = "",
    ) -> tuple[list[InboxMessage], float, bool]:
        """Poll local SQLite inbox with causal filtering, micro-batch draining, & MCP progress keepalives."""
        update_fields: dict[str, Any] = {"status": "waiting", "heartbeat_at": time.time()}
        if status_note:
            update_fields["current_task"] = status_note[:200]
        self.store.update_session(session.session_id, **update_fields)

        start = time.time()
        last_progress = start
        last_heartbeat = start
        total_label = _format_duration(timeout_seconds)

        if ctx is not None:
            try:
                await ctx.report_progress(
                    progress=0.0,
                    total=float(timeout_seconds),
                    message=f"Waiting for Telegram reply (0s / {total_label})...",
                )
            except Exception:
                pass

        try:
            while True:
                msg = self.store.pop_inbox(
                    session.session_id,
                    question_id=question_id,
                    min_created_at=min_created_at,
                )
                if msg is not None:
                    collected = [msg]
                    if (
                        batch_drain
                        and not question_id
                        and not is_exit_intent(msg.content, msg.msg_type)
                    ):
                        # Brief coalesce window so burst sends (e.g. text + 2 screenshots) arrive together
                        await asyncio.sleep(
                            min(0.25, max(0.05, self.settings.local_poll_min * 0.5))
                        )
                        extra = self.store.pop_inbox_batch(
                            session.session_id,
                            max_items=8,
                            min_created_at=min_created_at,
                        )
                        if extra:
                            collected.extend(extra)

                    self._empty_wait_streaks[session.session_id] = 0
                    self.store.update_session(
                        session.session_id, status="running", heartbeat_at=time.time()
                    )
                    return collected, time.time() - start, False

                now = time.time()
                elapsed = now - start
                if elapsed >= timeout_seconds:
                    self.store.heartbeat(session.session_id, pid=os.getpid(), status="waiting")
                    return [], elapsed, False

                if now - last_heartbeat >= self.settings.heartbeat_interval:
                    self.store.heartbeat(session.session_id, pid=os.getpid(), status="waiting")
                    last_heartbeat = now

                if ctx is not None and (now - last_progress >= self.settings.progress_interval):
                    try:
                        await ctx.report_progress(
                            progress=round(elapsed, 1),
                            total=float(timeout_seconds),
                            message=f"Waiting for Telegram reply ({_format_duration(elapsed)} / {total_label})...",
                        )
                    except Exception:
                        pass
                    last_progress = now

                interval = _local_poll_interval(
                    elapsed, self.settings.local_poll_min, self.settings.local_poll_max
                )
                remaining = max(0.05, timeout_seconds - elapsed)
                await asyncio.sleep(min(interval, remaining))
        except (KeyboardInterrupt, asyncio.CancelledError):
            self.store.update_session(session.session_id, status="idle", heartbeat_at=time.time())
            return [], time.time() - start, True


def _format_received_messages(
    messages: list[InboxMessage], mode: str, *, session_id: str = ""
) -> str:
    """Format one or more burst-coalesced inbound Telegram messages cleanly for the LLM."""
    for m in messages:
        if mode == "unattended" and is_exit_intent(m.content, m.msg_type):
            return (
                "[EXIT_REMOTE_MODE]\n"
                f"User ended remote-control waiting ({m.content.strip()}).\n"
                "Stop calling `telegram_wait` and finish this turn cleanly."
            )

    text_parts: list[str] = []
    all_attachments: list[dict[str, Any]] = []
    for m in messages:
        cleaned = m.content.strip()
        if cleaned:
            text_parts.append(cleaned)
        if m.attachments:
            all_attachments.extend(m.attachments)

    combined_text = "\n\n".join(text_parts)
    att_block = ""
    if all_attachments:
        lines = [
            f"- {a.get('type', 'file')}: {a.get('path')}" for a in all_attachments if a.get("path")
        ]
        if lines:
            att_block = (
                "\n\nAttachments saved locally (inspect with file/image tools if relevant):\n"
                + "\n".join(lines)
            )

    if mode == "unattended":
        sid_arg = f", session_id='{session_id}'" if session_id else ""
        return (
            f"[TELEGRAM_INSTRUCTION]\n"
            f"{combined_text}{att_block}\n\n"
            f"Carry out the user's instruction above. Use `telegram_ask` if you need a decision, "
            f"report results via `telegram_report`, and if remote-control mode is still desired, "
            f"call `telegram_wait(mode='unattended'{sid_arg})`."
        )

    return f"[TELEGRAM_REPLY]\n{combined_text}{att_block}"


def create_mcp_server(
    settings: Settings | None = None,
    store: StateStore | None = None,
    api: TelegramClient | None = None,
    *,
    transport_mode: str = "stdio",
) -> tuple[MCPServer, ServerRuntime]:
    """Create and configure the pure Telegram MCP v2 server and its runtime state."""
    cfg = settings or load_settings()
    st = store or StateStore()
    tg_api = api or TelegramClient(cfg.bot_token, store=st, proxy_url=cfg.proxy_url)
    runtime = ServerRuntime(cfg, st, tg_api, transport_mode=transport_mode)

    from importlib.metadata import PackageNotFoundError, version as pkg_version

    try:
        srv_ver = pkg_version("telegram-mcp-server")
    except PackageNotFoundError:
        srv_ver = "2.0.2"

    mcp = MCPServer(
        name="telegram",
        title="Telegram Mobile I/O Bridge MCP Server",
        description=(
            "Secure, 100% pure MCP mobile interaction bridge for Antigravity App/IDE/CLI, "
            "Claude Desktop, Claude Code CLI, and Codex via private Telegram."
        ),
        instructions=SERVER_INSTRUCTIONS,
        version=srv_ver,
    )

    # ------------------------------------------------------------------
    # Tool 1: telegram_register_session
    # ------------------------------------------------------------------
    @mcp.tool(
        name="telegram_register_session",
        title="Register or Update Session",
        description=(
            "Bind or update this session's workspace `project_path` and short `alias` "
            "(recommended in Desktop Apps like Antigravity App whose cwd may be `/` or `$HOME`). "
            "Idempotent for the same tab; pass a distinct `alias` or `session_name` when running "
            "multiple concurrent tabs on the same repository."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
        structured_output=False,
    )
    async def telegram_register_session(
        project_path: str = "",
        session_name: str = "",
        alias: str = "",
        current_task: str = "",
        session_id: str = "",
        ctx: Context | None = None,
    ) -> str:
        try:
            cfg.validate()
        except ValueError as exc:
            return f"Configuration error: {exc}"

        sess = await runtime.ensure_session(
            ctx,
            session_id=session_id,
            explicit_name=session_name,
            project_path=project_path,
            current_task=current_task,
            alias=alias,
            announce=True,
            explicit_register=True,
        )
        pending = st.peek_inbox(sess.session_id, limit=5)
        lines = [
            f"Session registered: {sess.display_name}",
            f"- session_id: {sess.session_id}",
            f"- client_type: {sess.client_type}",
            f"- project_path: {sess.project_path or '(unset)'}",
            f"- recommended_wait_chunk_sec: {cfg.get_default_wait_seconds(sess.client_type)}",
            f"- pending_inbox_messages: {len(pending)}",
        ]
        if pending:
            lines.append("Queued messages preview:")
            for m in pending:
                lines.append(f"  - [{m.msg_type}] {m.content[:140]}")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Tool 2: telegram_report (Unified Rich Outbound Summary + Code + Files + URLs)
    # ------------------------------------------------------------------
    @mcp.tool(
        name="telegram_report",
        title="Send Rich Report / Deliverables to Telegram",
        description=(
            "Send a structured summary (Markdown supported: **bold**, `code`, [links](https://...)), "
            "optional collapsible `details`, optional syntax-highlighted `code` snippet/diff, "
            "optional `files` (screenshots/albums, .md, .docx, .xlsx, .pptx, .pdf — protected by secret guardrails), "
            "and optional `actions` (URL link buttons or follow-up action buttons, only attach callback actions "
            "if you will call `telegram_wait` next)."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=True,
        ),
        structured_output=False,
    )
    async def telegram_report(
        event: Literal["completed", "progress", "error", "info"],
        summary: str,
        details: str = "",
        code: str = "",
        code_language: str = "",
        files: list[str] | None = None,
        actions: list[ActionButton] | None = None,
        project_path: str = "",
        session_id: str = "",
        silent: bool = False,
        ctx: Context | None = None,
    ) -> str:
        try:
            cfg.validate()
        except ValueError as exc:
            return f"Configuration error: {exc}"

        sess = await runtime.ensure_session(
            ctx,
            session_id=session_id,
            project_path=project_path,
            current_task=summary[:140],
            announce=False,
        )

        validated_files, file_err = _resolve_and_validate_files(files, sess.project_path)
        if file_err:
            return f"Blocked or invalid file attachment: {file_err}"

        action_list = (actions or [])[:6]
        raw_buttons: list[dict[str, str]] = []
        has_callback_actions = False

        for btn in action_list:
            label = f"{btn.emoji} {btn.text}".strip() if btn.emoji else btn.text
            url_clean = (btn.url or "").strip()
            if url_clean and url_clean.startswith(("https://", "http://")):
                raw_buttons.append({"text": label[:60], "url": url_clean})
            elif btn.action.strip():
                has_callback_actions = True
                action_id = secrets.token_hex(6)
                st.create_action(
                    action_id=action_id,
                    session_id=sess.session_id,
                    label=label,
                    command=btn.action.strip(),
                    action_type="action",
                    ttl_seconds=cfg.action_ttl_seconds,
                )
                raw_buttons.append({"text": label[:60], "callback_data": f"act:{action_id}"})

        keyboard_rows = build_inline_keyboard_rows(raw_buttons)
        reply_markup = {"inline_keyboard": keyboard_rows} if keyboard_rows else None

        messages = format_report_html(
            sess.session_id,
            event,
            summary,
            alias=sess.alias,
            client_type=sess.client_type,
            details=details,
            has_actions=has_callback_actions,
        )

        next_status = "waiting" if sess.status == "waiting" else "idle"
        st.update_session(sess.session_id, last_summary=summary[:300], status=next_status)
        st.enqueue_message(sess.session_id, summary, direction="outbound")

        try:
            if validated_files:
                await tg_api.send_files_bundle(
                    sess.chat_id,
                    validated_files,
                    session_label=sess.short_name,
                    session_id=sess.session_id,
                    disable_notification=silent,
                )
            if code.strip():
                await tg_api.send_code(
                    sess.chat_id,
                    code,
                    language=code_language,
                    caption="附带代码片段",
                    session_id=sess.session_id,
                    alias=sess.alias,
                    client_type=sess.client_type,
                    disable_notification=silent,
                )
            await tg_api.send_messages(
                sess.chat_id,
                messages,
                parse_mode="HTML",
                reply_markup=reply_markup,
                disable_notification=silent,
                session_id=sess.session_id,
            )
        except Exception as exc:
            return f"Failed to send Telegram report: {safe_error_message(exc, cfg.bot_token)}"

        return (
            f"Report sent to Telegram (session={sess.display_name}, "
            f"event={event}, files={len(validated_files)}, buttons={len(raw_buttons)})."
        )

    # ------------------------------------------------------------------
    # Tool 3: telegram_ask (Atomic Question / Multi-Choice / Multi-Select / Approval)
    # ------------------------------------------------------------------
    @mcp.tool(
        name="telegram_ask",
        title="Ask User & Wait for Choice or Reply",
        description=(
            "Atomically send a question, single-choice or `multi_select=True` multiple-choice prompt, "
            "or `kind='approval'` request (with optional reference `files`, `urls`, and collapsible `details`) "
            "to Telegram AND wait for the user's answer. Strictly binds answers to this `question_id` so "
            "stale earlier messages never corrupt the answer."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=True,
        ),
        structured_output=False,
    )
    async def telegram_ask(
        question: str,
        options: list[QuestionOption] | None = None,
        multi_select: bool = False,
        kind: Literal["question", "approval", "decision"] = "question",
        details: str = "",
        files: list[str] | None = None,
        urls: list[LinkButton] | None = None,
        timeout_seconds: int | None = None,
        project_path: str = "",
        session_id: str = "",
        ctx: Context | None = None,
    ) -> str:
        try:
            cfg.validate()
        except ValueError as exc:
            return f"Configuration error: {exc}"

        sess = await runtime.ensure_session(
            ctx,
            session_id=session_id,
            project_path=project_path,
            current_task=f"[{kind}] {question[:120]}",
            announce=False,
        )

        validated_files, file_err = _resolve_and_validate_files(files, sess.project_path)
        if file_err:
            return f"Blocked or invalid file attachment: {file_err}"

        question_id = f"q_{secrets.token_hex(5)}"
        asked_at = time.time()
        opt_list = (options or [])[:8]

        if kind == "approval" and not opt_list:
            opt_list = [
                QuestionOption(text="批准执行", value="APPROVED", emoji="✅"),
                QuestionOption(text="拒绝/取消", value="REJECTED", emoji="❌"),
            ]

        url_buttons: list[dict[str, str]] = []
        for u in (urls or [])[:4]:
            u_clean = (u.url or "").strip()
            if u_clean.startswith(("https://", "http://")):
                u_label = f"{u.emoji} {u.text}".strip() if u.emoji else u.text
                url_buttons.append({"text": u_label[:60], "url": u_clean})

        # Render full option descriptions in message body whenever any option is long or has description
        needs_body_list = any(len(o.text) > 18 or bool(o.description.strip()) for o in opt_list)
        option_descriptions: list[str] | None = None
        if needs_body_list:
            option_descriptions = []
            for o in opt_list:
                lead = f"{o.emoji} {o.text}".strip() if o.emoji else o.text
                if o.description.strip():
                    option_descriptions.append(f"**{lead}** — {o.description.strip()}")
                else:
                    option_descriptions.append(lead)

        reply_markup: dict[str, Any] | None = None
        if multi_select and opt_list:
            poll_opts = []
            for idx, opt in enumerate(opt_list, 1):
                short_text = opt.text if len(opt.text) <= 22 else f"{idx}. {opt.text[:20]}…"
                label = f"{opt.emoji} {short_text}".strip() if opt.emoji else short_text
                poll_opts.append({"label": label, "value": opt.value, "text": opt.text})
            st.create_poll(
                question_id=question_id,
                session_id=sess.session_id,
                options=poll_opts,
                extra_buttons=url_buttons,
                ttl_seconds=cfg.action_ttl_seconds,
            )
            reply_markup = build_multiselect_keyboard(
                question_id, poll_opts, [], extra_url_buttons=url_buttons
            )
        else:
            choice_btns: list[dict[str, str]] = []
            for idx, opt in enumerate(opt_list, 1):
                action_id = secrets.token_hex(6)
                full_label = f"{opt.emoji} {opt.text}".strip() if opt.emoji else opt.text
                btn_label = (
                    f"{idx}. {full_label[:24]}…"
                    if needs_body_list and len(full_label) > 26
                    else full_label
                )
                st.create_action(
                    action_id=action_id,
                    session_id=sess.session_id,
                    question_id=question_id,
                    label=full_label,
                    command=opt.value,
                    action_type="approval" if kind == "approval" else "choice",
                    ttl_seconds=cfg.action_ttl_seconds,
                )
                choice_btns.append({"text": btn_label[:60], "callback_data": f"act:{action_id}"})

            rows = build_inline_keyboard_rows(choice_btns)
            if url_buttons:
                rows.extend(build_inline_keyboard_rows(url_buttons))
            if rows:
                reply_markup = {"inline_keyboard": rows}

        messages = format_question_html(
            sess.session_id,
            question,
            alias=sess.alias,
            client_type=sess.client_type,
            kind=kind,
            details=details,
            has_options=bool(opt_list),
            multi_select=bool(multi_select and opt_list),
            option_descriptions=option_descriptions,
        )

        st.update_session(sess.session_id, last_summary=f"[{kind}] {question[:240]}")
        st.enqueue_message(sess.session_id, question, direction="outbound")

        try:
            if validated_files:
                await tg_api.send_files_bundle(
                    sess.chat_id,
                    validated_files,
                    session_label=sess.short_name,
                    session_id=sess.session_id,
                    question_id=question_id,
                )
            await tg_api.send_messages(
                sess.chat_id,
                messages,
                parse_mode="HTML",
                reply_markup=reply_markup,
                session_id=sess.session_id,
                question_id=question_id,
            )
        except Exception as exc:
            return f"Failed to send question to Telegram: {safe_error_message(exc, cfg.bot_token)}"

        wait_sec = (
            max(5, min(int(timeout_seconds), cfg.max_wait))
            if timeout_seconds is not None
            else cfg.get_default_wait_seconds(sess.client_type)
        )
        replies, elapsed, interrupted = await runtime.wait_for_reply(
            sess,
            ctx,
            timeout_seconds=wait_sec,
            question_id=question_id,
            min_created_at=asked_at - 0.05,
            batch_drain=False,
            status_note=f"等待回答: {question[:100]}",
        )
        if interrupted:
            return f"[WAIT_INTERRUPTED]\nWaiting for answer was interrupted locally after {int(elapsed)}s."
        if not replies:
            if sess.client_type == "claude-desktop" and wait_sec <= 60:
                return (
                    f"[WAIT_CHUNK_TIMEOUT]\n"
                    f"No answer yet within {int(elapsed)}s (question_id={question_id}).\n"
                    f"Call `telegram_wait(mode='reply', session_id='{sess.session_id}', "
                    f"question_id='{question_id}', timeout_seconds={wait_sec})` once to keep waiting "
                    f"WITHOUT re-sending the question."
                )
            st.update_session(sess.session_id, status="idle")
            return (
                f"[WAIT_TIMEOUT]\n"
                f"No answer received within {_format_duration(elapsed)} (question_id={question_id}).\n"
                f"Pause cleanly without re-sending duplicate questions."
            )
        st.update_session(sess.session_id, status="idle")
        return _format_received_messages(replies, mode="reply", session_id=sess.session_id)

    # ------------------------------------------------------------------
    # Tool 4: telegram_wait (Deterministic Wait with Anti-Spin Breaker)
    # ------------------------------------------------------------------
    @mcp.tool(
        name="telegram_wait",
        title="Wait for Telegram Instruction or Reply",
        description=(
            "Wait for the user's next instruction or reply from Telegram (0.5s local wakeup, "
            "micro-batch coalescing for multi-photo sends, and built-in anti-loop circuit breaker)."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=False,
        ),
        structured_output=False,
    )
    async def telegram_wait(
        mode: Literal["unattended", "reply"] = "unattended",
        status_note: str = "",
        timeout_seconds: int | None = None,
        notify_waiting: bool = False,
        question_id: str = "",
        project_path: str = "",
        session_id: str = "",
        ctx: Context | None = None,
    ) -> str:
        try:
            cfg.validate()
        except ValueError as exc:
            return f"Configuration error: {exc}"

        sess = await runtime.ensure_session(
            ctx,
            session_id=session_id,
            project_path=project_path,
            current_task=status_note[:140],
            announce=not notify_waiting,
        )

        if notify_waiting:
            try:
                header = format_session_header(
                    sess.session_id,
                    alias=sess.alias,
                    client_type=sess.client_type,
                    event_icon="⏸️",
                    title="等待指令",
                )
                body = f"{header}\n{escape_html(status_note or '会话已就绪，请发送下一步指令。')}"
                exit_kb = {
                    "inline_keyboard": [
                        [
                            {
                                "text": "⏹️ 结束远程等待",
                                "callback_data": f"exit:{sess.session_id}",
                            }
                        ]
                    ]
                }
                await tg_api.send_message(
                    sess.chat_id,
                    body,
                    parse_mode="HTML",
                    reply_markup=exit_kb,
                    disable_notification=True,
                    session_id=sess.session_id,
                )
            except Exception as exc:
                logger.warning(
                    "Failed to send waiting notice: %s",
                    safe_error_message(exc, cfg.bot_token),
                )

        wait_sec = (
            max(5, min(int(timeout_seconds), cfg.max_wait))
            if timeout_seconds is not None
            else cfg.get_default_wait_seconds(sess.client_type)
        )
        replies, elapsed, interrupted = await runtime.wait_for_reply(
            sess,
            ctx,
            timeout_seconds=wait_sec,
            question_id=question_id.strip() or None,
            batch_drain=(mode == "unattended" and not question_id.strip()),
            status_note=status_note or ("远程待命中" if mode == "unattended" else "等待回复"),
        )
        if interrupted:
            return (
                f"[WAIT_INTERRUPTED]\n"
                f"Wait interrupted locally after {int(elapsed)}s. Exited remote wait loop."
            )
        if not replies:
            streak = runtime._empty_wait_streaks.get(sess.session_id, 0) + 1
            runtime._empty_wait_streaks[sess.session_id] = streak

            if (
                sess.client_type == "claude-desktop"
                and wait_sec <= 60
                and streak <= MAX_CLAUDE_DESKTOP_EMPTY_CHUNKS
            ):
                qid_arg = f", question_id='{question_id.strip()}'" if question_id.strip() else ""
                return (
                    f"[WAIT_CHUNK_TIMEOUT]\n"
                    f"No Telegram message received within {_format_duration(elapsed)} "
                    f"(chunk {streak}/{MAX_CLAUDE_DESKTOP_EMPTY_CHUNKS}).\n"
                    f"Call `telegram_wait(mode='{mode}', session_id='{sess.session_id}'{qid_arg}, "
                    f"timeout_seconds={wait_sec})` without sending duplicate notifications."
                )

            runtime._empty_wait_streaks[sess.session_id] = 0
            st.update_session(sess.session_id, status="idle")
            return (
                f"[WAIT_TIMEOUT]\n"
                f"No Telegram message received within {_format_duration(elapsed)}.\n"
                f"Session marked idle — stop calling `telegram_wait` and finish cleanly."
            )

        st.update_session(sess.session_id, status="idle")
        return _format_received_messages(replies, mode=mode, session_id=sess.session_id)

    # ------------------------------------------------------------------
    # Tool 5: telegram_check_inbox (Non-Blocking Mid-Task Poll)
    # ------------------------------------------------------------------
    @mcp.tool(
        name="telegram_check_inbox",
        title="Check Telegram Inbox (Non-Blocking)",
        description=(
            "Immediately check if the user has sent any queued instructions, screenshots, files, "
            "or stop commands from Telegram without blocking."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            open_world_hint=False,
        ),
        structured_output=False,
    )
    async def telegram_check_inbox(
        consume: bool = True,
        limit: int = 5,
        session_id: str = "",
        ctx: Context | None = None,
    ) -> str:
        try:
            cfg.validate()
        except ValueError as exc:
            return f"Configuration error: {exc}"

        sess = await runtime.ensure_session(ctx, session_id=session_id, announce=False)
        max_items = max(1, min(limit, 20))
        if consume:
            items = st.pop_inbox_batch(sess.session_id, max_items=max_items)
        else:
            items = st.peek_inbox(sess.session_id, limit=max_items)

        if not items:
            return f"[INBOX_EMPTY] No pending Telegram messages for session {sess.display_name}."

        lines = [f"[INBOX_MESSAGES count={len(items)} consumed={consume}]"]
        for idx, m in enumerate(items, 1):
            lines.append(f"{idx}. ({m.msg_type}) {m.content}")
            for att in m.attachments:
                if att.get("path"):
                    lines.append(f"   attachment: {att['path']}")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Deprecated Single-Purpose & v0.2 Compatibility Tools (opt-in via TELEGRAM_LEGACY_TOOLS=1)
    # ------------------------------------------------------------------
    if cfg.enable_legacy_tools:

        @mcp.tool(
            name="telegram_send_code",
            title="[Deprecated] Send Code Snippet",
            description="[Deprecated: prefer `telegram_report(code=...)`] Send a syntax-highlighted code snippet.",
            annotations=ToolAnnotations(
                read_only_hint=False,
                destructive_hint=False,
                idempotent_hint=False,
                open_world_hint=True,
            ),
            structured_output=False,
        )
        async def telegram_send_code(
            code: str,
            language: str = "",
            caption: str = "",
            session_id: str = "",
            ctx: Context | None = None,
        ) -> str:
            try:
                cfg.validate()
            except ValueError as exc:
                return f"Configuration error: {exc}"
            if not code.strip():
                return "Error: code must not be empty."
            sess = await runtime.ensure_session(ctx, session_id=session_id, announce=False)
            try:
                await tg_api.send_code(
                    sess.chat_id,
                    code,
                    language=language,
                    caption=caption,
                    session_id=sess.session_id,
                    alias=sess.alias,
                    client_type=sess.client_type,
                )
                return f"Code snippet sent to Telegram (session={sess.display_name}, language={language or 'plain'})."
            except Exception as exc:
                return f"Failed to send code snippet: {safe_error_message(exc, cfg.bot_token)}"

        @mcp.tool(
            name="telegram_send_file",
            title="[Deprecated] Send File or Image",
            description="[Deprecated: prefer `telegram_report(files=[...])`] Send a validated local file or image.",
            annotations=ToolAnnotations(
                read_only_hint=False,
                destructive_hint=False,
                idempotent_hint=False,
                open_world_hint=True,
            ),
            structured_output=False,
        )
        async def telegram_send_file(
            file_path: str,
            caption: str = "",
            as_document: bool = False,
            session_id: str = "",
            ctx: Context | None = None,
        ) -> str:
            try:
                cfg.validate()
            except ValueError as exc:
                return f"Configuration error: {exc}"

            sess = await runtime.ensure_session(ctx, session_id=session_id, announce=False)
            target, err = validate_outbound_file_path(
                file_path, workspace_path=sess.project_path, require_within_workspace=False
            )
            if err or target is None:
                return f"Error: {err}"

            label = caption or target.name
            full_caption = f"📎 [{sess.short_name}] {label}"
            try:
                await tg_api.send_file(
                    sess.chat_id,
                    target,
                    caption=full_caption,
                    as_document=as_document,
                    session_id=sess.session_id,
                )
                return f"File sent to Telegram: {target.name} (session={sess.display_name})."
            except Exception as exc:
                return f"Failed to send file: {safe_error_message(exc, cfg.bot_token)}"

        @mcp.tool(
            name="telegram_session_info",
            title="[Deprecated] Report Session Context",
            description="[Deprecated] Inspect and optionally send current session metadata.",
            annotations=ToolAnnotations(
                read_only_hint=True,
                destructive_hint=False,
                idempotent_hint=True,
                open_world_hint=False,
            ),
            structured_output=False,
        )
        async def telegram_session_info(
            token_used: int = 0,
            token_total: int = 0,
            send_to_telegram: bool = True,
            include_peers: bool = True,
            session_id: str = "",
            ctx: Context | None = None,
        ) -> str:
            try:
                cfg.validate()
            except ValueError as exc:
                return f"Configuration error: {exc}"

            sess = await runtime.ensure_session(ctx, session_id=session_id, announce=False)
            st.refresh_liveness(cfg.stale_session_seconds)
            uptime_s = max(0, int(time.time() - sess.created_at))
            pending = st.count_pending(sess.session_id)

            lines = [
                f"📊 <b>会话上下文</b> — <code>{escape_html(sess.display_name)}</code>",
                "━━━━━━━━━━━━━━━━",
                f"🤖 客户端: {client_badge(sess.client_type)}",
                f"📁 目录: <code>{escape_html(sess.project_path or '(未设置)')}</code>",
                f"⏱️ 状态: {escape_html(sess.status)} · 运行 {uptime_s}s · 队列 {pending}",
                f"🖥️ 环境: {escape_html(platform.system())} {escape_html(platform.release())} · Python {platform.python_version()}",
            ]
            if token_used > 0 and token_total > 0:
                pct = (token_used / token_total) * 100.0
                lines.append(f"💾 Token: {token_used:,} / {token_total:,} ({pct:.1f}%)")

            peers = [
                s
                for s in st.list_sessions(include_offline=False)
                if s.session_id != sess.session_id
            ]
            if include_peers and peers:
                lines.append(f"\n🔗 <b>其他在线会话 ({len(peers)})</b>:")
                for p in peers[:8]:
                    lines.append(
                        f"• <code>{escape_html(p.short_name)}</code> [{client_badge(p.client_type)}] — {p.status}"
                    )

            if send_to_telegram:
                try:
                    await tg_api.send_message(
                        sess.chat_id,
                        "\n".join(lines),
                        parse_mode="HTML",
                        session_id=sess.session_id,
                    )
                except Exception as exc:
                    return f"Failed to send session info: {safe_error_message(exc, cfg.bot_token)}"

            return json.dumps(
                {
                    "session": sess.to_dict(),
                    "pending_inbox": pending,
                    "peer_count": len(peers),
                    "sent_to_telegram": send_to_telegram,
                },
                ensure_ascii=False,
                indent=2,
            )

        @mcp.tool(
            name="telegram_notify_with_actions",
            description="[Legacy v0.2 alias] Forwarded to `telegram_report`.",
            annotations=ToolAnnotations(destructive_hint=False, open_world_hint=True),
            structured_output=False,
        )
        async def legacy_notify_with_actions(
            event: Literal["completed", "error", "question", "progress"] = "completed",
            summary: str = "",
            details: str = "",
            actions: list[ActionButton] | None = None,
            ctx: Context | None = None,
        ) -> str:
            mapped_event: Literal["completed", "progress", "error", "info"] = (
                "info" if event == "question" else event
            )
            return await telegram_report(
                event=mapped_event, summary=summary, details=details, actions=actions, ctx=ctx
            )

        @mcp.tool(
            name="telegram_unattended_mode",
            description="[Legacy v0.2 alias] Forwarded to `telegram_wait(mode='unattended')`.",
            annotations=ToolAnnotations(destructive_hint=False, open_world_hint=False),
            structured_output=False,
        )
        async def legacy_unattended_mode(
            current_status: str = "",
            max_wait: int | None = None,
            ctx: Context | None = None,
        ) -> str:
            return await telegram_wait(
                mode="unattended", status_note=current_status, timeout_seconds=max_wait, ctx=ctx
            )

    # ------------------------------------------------------------------
    # MCP Prompt (`/tgbot`) & Resource
    # ------------------------------------------------------------------
    @mcp.prompt(
        name="tgbot",
        title="Telegram Mobile Bridge (/tgbot)",
        description="Connect this session to Telegram (supports one-shot task mode `once <task>` or continuous remote mode).",
    )
    def prompt_tgbot(task: str = "") -> str:
        cleaned = task.strip()
        one_shot = False
        for prefix in ("once ", "report ", "notify "):
            if cleaned.lower().startswith(prefix):
                cleaned = cleaned[len(prefix) :].strip()
                one_shot = True
                break

        if one_shot:
            return (
                "Telegram Non-Blocking Task & Summary Mode:\n"
                "1. Immediately call `telegram_register_session(project_path='<workspace absolute path>')`.\n"
                f"2. Execute this task: {cleaned or 'Summarize current project status and git diff'}.\n"
                "   - If you need a decision or approval mid-flight, call `telegram_ask(question=..., options=[...])`.\n"
                "3. Send the final result via `telegram_report(event='completed', summary=..., details=..., files=[...])` "
                "(only attach URL buttons if relevant; do NOT attach callback `actions` since you will not wait).\n"
                "4. STOP and return to normal desktop chat — DO NOT call `telegram_wait`."
            )

        if cleaned:
            return (
                "Enter Telegram Remote Bridge Mode immediately (do NOT spend turns inspecting MCP schemas first):\n"
                "1. Call `telegram_register_session(project_path='<workspace absolute path>', current_task=...)`.\n"
                f"2. Execute this task: {cleaned}\n"
                "   - Use `telegram_ask` (single-choice, `multi_select=True`, or `kind='approval'`) whenever you need user input.\n"
                "   - Call `telegram_check_inbox` occasionally during long tasks.\n"
                "3. Report completion via `telegram_report(event='completed', summary=..., details=..., files=[...], actions=[...])`.\n"
                "4. Call `telegram_wait(mode='unattended')` (reusing the same `session_id`) for the next mobile instruction.\n"
                "5. Stop cleanly when `[EXIT_REMOTE_MODE]`, `[WAIT_TIMEOUT]`, or `[WAIT_INTERRUPTED]` is returned."
            )

        return (
            "Enter Telegram Remote Bridge Mode IMMEDIATELY (do NOT explore workspace files or read tool schemas first):\n"
            "1. Call `telegram_register_session(project_path='<workspace absolute path>')`.\n"
            "2. Immediately call `telegram_report(event='info', summary='✅ 会话已接入 Telegram 移动控制桥，随时可发指令', "
            "actions=[{'emoji':'🔍','text':'概览项目结构','action':'简要介绍当前项目的目录结构与核心模块'}, "
            "{'emoji':'📊','text':'查看 Git 状态','action':'查看当前 git status 和最近提交记录'}, "
            "{'emoji':'🧪','text':'检查并运行测试','action':'检查项目测试配置并运行测试'}])`.\n"
            "3. Immediately call `telegram_wait(mode='unattended')` (reusing the same `session_id`).\n"
            "4. When `[TELEGRAM_INSTRUCTION]` arrives, execute it, report via `telegram_report`, then call `telegram_wait(mode='unattended')` again.\n"
            "5. Stop cleanly when `[EXIT_REMOTE_MODE]`, `[WAIT_TIMEOUT]`, or `[WAIT_INTERRUPTED]` is returned."
        )

    @mcp.resource(
        "telegram://sessions",
        name="active_sessions",
        title="Active Telegram MCP Sessions",
        description="Live read-only JSON list of all sessions registered in the shared Telegram MCP state store.",
        mime_type="application/json",
    )
    def resource_sessions() -> str:
        st.refresh_liveness(cfg.stale_session_seconds)
        return json.dumps(
            [s.to_dict() for s in st.list_sessions(include_offline=True)],
            ensure_ascii=False,
            indent=2,
        )

    return mcp, runtime
