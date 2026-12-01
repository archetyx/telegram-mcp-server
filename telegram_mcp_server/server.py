"""Next-Gen MCP 2.x Server for Telegram Remote Control (100% Pure Official MCP).

Designed for Antigravity Desktop App / `agy` CLI, Claude Code Desktop App / `claude` CLI,
Claude Desktop, and Codex Desktop App / `codex` CLI over both `stdio` and `streamable-http`.
Strictly connects the human user on Telegram to sessions the user launches in official clients —
no third-party CLI wrapping, no OAuth proxying, no cross-agent orchestration.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import platform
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
from .storage import (
    InboxMessage,
    SessionRecord,
    StateStore,
    generate_session_id,
    sanitize_slug,
)
from .telegram_api import (
    TelegramClient,
    client_badge,
    escape_html,
    format_question_html,
    format_report_html,
    format_session_header,
)

logger = logging.getLogger(__name__)

EXIT_KEYWORDS = {"exit", "quit", "退出", "结束", "stop remote", "退出无人值守"}

SERVER_INSTRUCTIONS = """
Telegram MCP Server bridges this AI coding session with the user's Telegram mobile app
for structured reporting, interactive questions/approvals, and human-to-agent instruction delivery.

Core workflow for Remote Control / Unattended Mode:
1. Call `telegram_register_session` with the real absolute `project_path` first (especially in Desktop Apps whose process cwd may be `/` or `$HOME`).
2. While executing long tasks, periodically call `telegram_check_inbox` to catch urgent user course-corrections or stop requests without blocking.
3. When you need a decision, clarification, or approval before risky operations, call `telegram_ask` (atomic send + wait with clickable options).
4. After completing a milestone or task, call `telegram_report` with a concise structured `summary` and 2-4 helpful next-step `actions` buttons.
5. In Remote Control / Unattended Mode, immediately follow `telegram_report` with `telegram_wait(mode="unattended")` to receive the next instruction.
6. If `telegram_wait` or `telegram_ask` returns `[WAIT_CHUNK_TIMEOUT]`, DO NOT re-send the previous report/question — simply call `telegram_wait` again to continue waiting cleanly across Desktop App timeout boundaries.
7. Exit the remote loop cleanly when `telegram_wait` returns `[EXIT_REMOTE_MODE]` or `[WAIT_INTERRUPTED]`.
""".strip()


class ActionButton(BaseModel):
    """Clickable suggestion button attached to a Telegram report."""

    text: str = Field(..., description="Short button label shown in Telegram")
    action: str = Field(..., description="Concrete instruction delivered if clicked")
    emoji: str = Field(default="", description="Optional leading emoji")


class QuestionOption(BaseModel):
    """Clickable choice button attached to a `telegram_ask` prompt."""

    text: str = Field(..., description="Short option label shown on button")
    value: str = Field(..., description="Answer value returned when user clicks this button")
    emoji: str = Field(default="", description="Optional leading emoji")


def _detect_parent_process_name() -> str:
    """Inspect up to 3 ancestor processes on Linux/macOS to identify GUI Desktop Apps vs CLIs."""
    parts: list[str] = []
    pid = os.getppid()
    seen: set[int] = set()

    for _ in range(3):
        if not pid or pid <= 1 or pid in seen:
            break
        seen.add(pid)

        # Linux /proc fast path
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

        # macOS / BSD POSIX `ps` fallback (also works in minimal environments without /proc)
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
    parent = (
        parent_process.lower() if parent_process is not None else _detect_parent_process_name()
    )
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
        if "cli" in combined or "agy" in raw:
            return "antigravity-cli"
        # Plain "antigravity" MCP client name without "cli" is Antigravity Desktop App / IDE
        if "antigravity" in raw:
            return "antigravity-app"
        return "antigravity-cli"

    if "codex" in combined or os.getenv("CODEX_SANDBOX") or os.getenv("CODEX_THREAD_ID"):
        if any(k in combined for k in ("app", "desktop", "chatgpt", ".app/", "electron")) or mac_root_gui:
            return "codex-app"
        return "codex-cli"

    if "claude" in combined or os.getenv("CLAUDECODE") or os.getenv("CLAUDE_CODE_ENTRYPOINT"):
        if "desktop" in combined or "claude-ai" in raw or "/claude.app/" in combined:
            return "claude-desktop"
        if "app" in combined or mac_root_gui:
            return "claude-code-app"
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
        "claude-code-app": "claude-app",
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


class ServerRuntime:
    """Tracks per-connection MCP sessions, heartbeats, and Telegram API calls."""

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
        self._heartbeat_task: asyncio.Task[None] | None = None

    def _conn_key(self, ctx: Context | None) -> str:
        """Return a stable connection key across tool calls.

        NOTE: In `mcp>=2.0`, `ctx.session` is instantiated per request, so `id(ctx.session)`
        changes on EVERY tool call. We key by HTTP `mcp-session-id` header first, then
        deterministic `"stdio"` in stdio mode, then the underlying persistent `_connection`.
        """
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
        """Lazily register or reuse/update the session bound to this MCP connection."""
        conn_key = self._conn_key(ctx)
        normalized_path = (
            str(Path(project_path).expanduser().resolve()) if project_path.strip() else ""
        )

        # 1. Resolve an existing session to reuse (preventing duplicate sessions across calls!)
        sess: SessionRecord | None = None
        if session_id.strip():
            sess = self.store.resolve_session(session_id.strip())

        if sess is None and explicit_name.strip():
            slug = sanitize_slug(explicit_name, fallback="session", max_len=40)
            candidate = self.store.get_session(slug)
            if candidate and (
                candidate.session_id in self._owned_sessions or candidate.pid == os.getpid()
            ):
                sess = candidate

        if sess is None and normalized_path and not _is_generic_path(normalized_path):
            path_sid = self._path_sessions.get(normalized_path)
            if path_sid:
                sess = self.store.get_session(path_sid)

        if sess is None:
            existing_sid = self._conn_sessions.get(conn_key)
            if existing_sid:
                candidate = self.store.get_session(existing_sid)
                if candidate:
                    # If an explicit register targets a DIFFERENT real project on a shared
                    # stdio process (e.g., two concurrent tabs in Antigravity App), keep them
                    # isolated as distinct sessions instead of overwriting the first workspace.
                    is_different_workspace = (
                        explicit_register
                        and bool(normalized_path)
                        and not _is_generic_path(normalized_path)
                        and bool(candidate.project_path)
                        and not _is_generic_path(candidate.project_path)
                        and candidate.project_path != normalized_path
                    )
                    if not is_different_workspace:
                        sess = candidate

        if sess is not None:
            updates: dict[str, Any] = {"pid": os.getpid(), "heartbeat_at": time.time()}
            if normalized_path:
                updates["project_path"] = normalized_path
            if current_task:
                updates["current_task"] = current_task[:200]
            if sess.status == "offline":
                updates["status"] = "running"
            sess = self.store.update_session(sess.session_id, **updates) or sess
            if alias.strip():
                self.store.set_alias(sess.session_id, alias.strip())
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
        client_type = detect_client_type(
            self.settings, mcp_client_name, parent_process=parent_proc
        )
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
            and not explicit_name.strip()
            and not self.settings.session_id
        ):
            reusable = self.store.find_reusable_session_by_path(
                resolved_path, client_type=client_type, current_pid=os.getpid()
            )
            if reusable is not None:
                updates = {
                    "pid": os.getpid(),
                    "status": "running",
                    "heartbeat_at": time.time(),
                    "chat_id": self.settings.primary_chat_id or reusable.chat_id,
                }
                if current_task:
                    updates["current_task"] = current_task[:200]
                if meta:
                    updates["metadata"] = meta
                resumed = self.store.update_session(reusable.session_id, **updates) or reusable
                if alias.strip():
                    self.store.set_alias(resumed.session_id, alias.strip())
                    resumed = self.store.get_session(resumed.session_id) or resumed
                self._conn_sessions[conn_key] = resumed.session_id
                self._owned_sessions.add(resumed.session_id)
                self._path_sessions[resolved_path] = resumed.session_id
                self._ensure_heartbeat_running()
                return resumed

        # 3. Create a genuinely new session
        if explicit_name.strip():
            new_sid = sanitize_slug(explicit_name, fallback="session", max_len=40)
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
            status="running",
            current_task=current_task[:200] if current_task else "",
            alias=alias.strip() or None,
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
                logger.warning("Failed to send session registration notice: %s", exc)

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

    async def wait_for_reply(
        self,
        session: SessionRecord,
        ctx: Context | None,
        *,
        timeout_seconds: float,
        question_id: str | None = None,
        status_note: str = "",
    ) -> tuple[InboxMessage | None, float, bool]:
        """Poll local SQLite inbox with fast wakeup & MCP progress keepalives."""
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
                msg = self.store.pop_inbox(session.session_id, question_id=question_id)
                if msg is not None:
                    self.store.update_session(
                        session.session_id, status="running", heartbeat_at=time.time()
                    )
                    return msg, time.time() - start, False

                now = time.time()
                elapsed = now - start
                if elapsed >= timeout_seconds:
                    self.store.heartbeat(session.session_id, pid=os.getpid(), status="waiting")
                    return None, elapsed, False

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
            self.store.update_session(
                session.session_id, status="running", heartbeat_at=time.time()
            )
            return None, time.time() - start, True


def _format_received_message(msg: InboxMessage, mode: str, *, session_id: str = "") -> str:
    """Format an inbound Telegram message clearly for the LLM."""
    text = msg.content.strip()
    att_block = ""
    if msg.attachments:
        lines = [
            f"- {a.get('type', 'file')}: {a.get('path')}"
            for a in msg.attachments
            if a.get("path")
        ]
        if lines:
            att_block = "\n\nAttachments saved locally:\n" + "\n".join(lines)

    if mode == "unattended" and text.lower() in EXIT_KEYWORDS:
        return (
            f"[EXIT_REMOTE_MODE]\n"
            f"User requested to exit remote-control / unattended mode: {text}\n"
            f"Acknowledge briefly and return to normal local interaction."
        )

    if mode == "unattended":
        sid_arg = f", session_id='{session_id}'" if session_id else ""
        return (
            f"[TELEGRAM_INSTRUCTION]\n"
            f"{text}{att_block}\n\n"
            f"Execute this instruction. When done (or if you need a decision), "
            f"report via `telegram_report` (or ask via `telegram_ask`) and call "
            f"`telegram_wait(mode='unattended'{sid_arg})` to continue the loop."
        )

    return f"[TELEGRAM_REPLY]\n{text}{att_block}"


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
    tg_api = api or TelegramClient(cfg.bot_token, store=st)
    runtime = ServerRuntime(cfg, st, tg_api, transport_mode=transport_mode)

    mcp = MCPServer(
        name="telegram",
        title="Telegram Remote Control MCP Server",
        description=(
            "100% pure MCP mobile remote control bridge for Antigravity App/CLI, "
            "Claude Code App/CLI, Claude Desktop, and Codex App/CLI via Telegram."
        ),
        instructions=SERVER_INSTRUCTIONS,
        version="2.0.0",
    )

    # ------------------------------------------------------------------
    # Tool 1: telegram_register_session
    # ------------------------------------------------------------------
    @mcp.tool(
        name="telegram_register_session",
        title="Register or Update Session",
        description=(
            "Register or update this session's identity, friendly alias, and actual workspace directory "
            "(strongly recommended when running inside Desktop Apps like Antigravity App or Claude Desktop "
            "whose process cwd may be `/` or `$HOME`). Idempotent: calling again for the same workspace "
            "updates the session in place without creating duplicates."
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
    # Tool 2: telegram_report
    # ------------------------------------------------------------------
    @mcp.tool(
        name="telegram_report",
        title="Send Structured Report to Telegram",
        description=(
            "Send a structured task report (completed / progress / error / info) to the user's Telegram, "
            "optionally with 1-6 clickable next-step action buttons. Automatically chunks long details and "
            "records message routing so the user can swipe-reply directly to this session."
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
        action_list = (actions or [])[:6]

        keyboard: list[list[dict[str, str]]] = []
        for btn in action_list:
            action_id = secrets.token_hex(6)
            label = f"{btn.emoji} {btn.text}".strip() if btn.emoji else btn.text
            st.create_action(
                action_id=action_id,
                session_id=sess.session_id,
                label=label,
                command=btn.action,
                action_type="action",
                ttl_seconds=cfg.action_ttl_seconds,
            )
            keyboard.append([{"text": label[:60], "callback_data": f"act:{action_id}"}])

        reply_markup = {"inline_keyboard": keyboard} if keyboard else None
        messages = format_report_html(
            sess.session_id,
            event,
            summary,
            alias=sess.alias,
            client_type=sess.client_type,
            details=details,
            has_actions=bool(action_list),
        )

        st.update_session(sess.session_id, last_summary=summary[:300])
        st.enqueue_message(sess.session_id, summary, direction="outbound")

        try:
            await tg_api.send_messages(
                sess.chat_id,
                messages,
                parse_mode="HTML",
                reply_markup=reply_markup,
                disable_notification=silent,
                session_id=sess.session_id,
            )
        except Exception as exc:
            return f"Failed to send Telegram report: {exc}"

        return (
            f"Report sent to Telegram (session={sess.display_name}, "
            f"event={event}, buttons={len(action_list)})."
        )

    # ------------------------------------------------------------------
    # Tool 3: telegram_ask (Atomic Question / Approval + Wait)
    # ------------------------------------------------------------------
    @mcp.tool(
        name="telegram_ask",
        title="Ask User & Wait for Answer",
        description=(
            "Atomically send a question, decision prompt, or approval request (with optional clickable buttons) "
            "to Telegram AND wait for the user's answer in a single tool call. Emits MCP progress heartbeats "
            "while waiting and returns `[WAIT_CHUNK_TIMEOUT]` safely on short Desktop App windows so you can "
            "continue waiting via `telegram_wait` without re-sending the question."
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
        kind: Literal["question", "approval", "decision"] = "question",
        details: str = "",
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
        question_id = f"q_{secrets.token_hex(5)}"
        opt_list = (options or [])[:6]

        if kind == "approval" and not opt_list:
            opt_list = [
                QuestionOption(text="批准执行", value="APPROVED", emoji="✅"),
                QuestionOption(text="拒绝/取消", value="REJECTED", emoji="❌"),
            ]

        keyboard: list[list[dict[str, str]]] = []
        for opt in opt_list:
            action_id = secrets.token_hex(6)
            label = f"{opt.emoji} {opt.text}".strip() if opt.emoji else opt.text
            st.create_action(
                action_id=action_id,
                session_id=sess.session_id,
                question_id=question_id,
                label=label,
                command=opt.value,
                action_type="approval" if kind == "approval" else "choice",
                ttl_seconds=cfg.action_ttl_seconds,
            )
            keyboard.append([{"text": label[:60], "callback_data": f"act:{action_id}"}])

        reply_markup = {"inline_keyboard": keyboard} if keyboard else None
        messages = format_question_html(
            sess.session_id,
            question,
            alias=sess.alias,
            client_type=sess.client_type,
            kind=kind,
            details=details,
            has_options=bool(opt_list),
        )

        st.update_session(sess.session_id, last_summary=f"[{kind}] {question[:240]}")
        st.enqueue_message(sess.session_id, question, direction="outbound")

        try:
            await tg_api.send_messages(
                sess.chat_id,
                messages,
                parse_mode="HTML",
                reply_markup=reply_markup,
                session_id=sess.session_id,
                question_id=question_id,
            )
        except Exception as exc:
            return f"Failed to send question to Telegram: {exc}"

        wait_sec = (
            max(5, min(int(timeout_seconds), cfg.max_wait))
            if timeout_seconds is not None
            else cfg.get_default_wait_seconds(sess.client_type)
        )
        reply, elapsed, interrupted = await runtime.wait_for_reply(
            sess,
            ctx,
            timeout_seconds=wait_sec,
            question_id=question_id,
            status_note=f"等待回答: {question[:100]}",
        )
        if interrupted:
            return f"[WAIT_INTERRUPTED]\nWaiting for answer was interrupted locally after {int(elapsed)}s."
        if reply is None:
            return (
                f"[WAIT_CHUNK_TIMEOUT]\n"
                f"No answer received within {int(elapsed)}s (question_id={question_id}).\n"
                f"The question is still visible on the user's phone. Call "
                f"`telegram_wait(mode='reply', session_id='{sess.session_id}', timeout_seconds={wait_sec})` "
                f"to keep waiting WITHOUT re-sending the question."
            )
        return _format_received_message(reply, mode="reply", session_id=sess.session_id)

    # ------------------------------------------------------------------
    # Tool 4: telegram_wait
    # ------------------------------------------------------------------
    @mcp.tool(
        name="telegram_wait",
        title="Wait for Telegram Instruction or Reply",
        description=(
            "Wait for the user's next instruction (in unattended remote-control mode) or reply from Telegram "
            "(defaults to 24h persistent wait on Antigravity/Claude Code/Codex with 15s MCP progress keepalives, "
            "or 50s chunked wait on Claude Desktop). Drains any already-queued message immediately and wakes up "
            "within 0.5s of user input."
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
                await tg_api.send_message(
                    sess.chat_id,
                    body,
                    parse_mode="HTML",
                    disable_notification=True,
                    session_id=sess.session_id,
                )
            except Exception as exc:
                logger.warning("Failed to send waiting notice: %s", exc)

        wait_sec = (
            max(5, min(int(timeout_seconds), cfg.max_wait))
            if timeout_seconds is not None
            else cfg.get_default_wait_seconds(sess.client_type)
        )
        reply, elapsed, interrupted = await runtime.wait_for_reply(
            sess,
            ctx,
            timeout_seconds=wait_sec,
            status_note=status_note or ("无人值守待命中" if mode == "unattended" else "等待回复"),
        )
        if interrupted:
            return (
                f"[WAIT_INTERRUPTED]\n"
                f"Wait interrupted locally after {int(elapsed)}s. Exited remote wait loop."
            )
        if reply is None:
            return (
                f"[WAIT_CHUNK_TIMEOUT]\n"
                f"No Telegram message received within {_format_duration(elapsed)}.\n"
                f"To keep remote-control mode active seamlessly, immediately call "
                f"`telegram_wait(mode='{mode}', session_id='{sess.session_id}', timeout_seconds={wait_sec})` "
                f"without sending duplicate notifications."
            )
        return _format_received_message(reply, mode=mode, session_id=sess.session_id)

    # ------------------------------------------------------------------
    # Tool 5: telegram_check_inbox
    # ------------------------------------------------------------------
    @mcp.tool(
        name="telegram_check_inbox",
        title="Check Telegram Inbox (Non-Blocking)",
        description=(
            "Immediately check if the user has sent any queued instructions, hints, or stop commands "
            "from Telegram without blocking. Ideal to call between steps during long autonomous tasks."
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
        items: list[InboxMessage] = []
        if consume:
            for _ in range(max_items):
                msg = st.pop_inbox(sess.session_id)
                if msg is None:
                    break
                items.append(msg)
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
    # Tool 6: telegram_send_code
    # ------------------------------------------------------------------
    @mcp.tool(
        name="telegram_send_code",
        title="Send Code Snippet or Diff",
        description=(
            "Send a syntax-highlighted code snippet or git diff to Telegram. "
            "Automatically uploads as a downloadable file if the snippet exceeds Telegram's message limit."
        ),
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
            return f"Failed to send code snippet: {exc}"

    # ------------------------------------------------------------------
    # Tool 7: telegram_send_file
    # ------------------------------------------------------------------
    @mcp.tool(
        name="telegram_send_file",
        title="Send File or Image to Telegram",
        description=(
            "Send a local file, screenshot, chart, or report to Telegram. Images are automatically sent as "
            "inline photos (unless `as_document=true`); other files are sent as downloadable attachments. "
            "Relative paths are resolved against the session's `project_path`."
        ),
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
        raw = Path(file_path).expanduser()
        target = raw if raw.is_absolute() else (Path(sess.project_path or os.getcwd()) / raw)
        target = target.resolve()

        if not target.exists():
            return f"Error: file does not exist: {target}"
        if not target.is_file():
            return f"Error: path is not a regular file: {target}"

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
            return f"Failed to send file: {exc}"

    # ------------------------------------------------------------------
    # Tool 8: telegram_session_info (Read-only context & peer overview)
    # ------------------------------------------------------------------
    @mcp.tool(
        name="telegram_session_info",
        title="Report Session Context & Status",
        description=(
            "Inspect and optionally send current session metadata, token usage, uptime, host environment, "
            "and a read-only list of other active MCP sessions to Telegram."
        ),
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
        elif token_used > 0:
            lines.append(f"💾 Token 已用: {token_used:,}")

        peers = [
            s for s in st.list_sessions(include_offline=False) if s.session_id != sess.session_id
        ]
        if include_peers and peers:
            lines.append(f"\n🔗 <b>其他在线会话 ({len(peers)})</b>:")
            for p in peers[:8]:
                lines.append(
                    f"• <code>{escape_html(p.short_name)}</code> [{client_badge(p.client_type)}] — {p.status}"
                )

        html_msg = "\n".join(lines)
        if send_to_telegram:
            try:
                await tg_api.send_message(
                    sess.chat_id, html_msg, parse_mode="HTML", session_id=sess.session_id
                )
            except Exception as exc:
                return f"Failed to send session info to Telegram: {exc}"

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

    # ------------------------------------------------------------------
    # Optional Legacy v0.2 Compatibility Aliases (opt-in via env)
    # ------------------------------------------------------------------
    if cfg.enable_legacy_tools:

        @mcp.tool(
            name="telegram_notify_with_actions",
            description="[Legacy alias] Forwarded to `telegram_report`.",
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
            description="[Legacy alias] Forwarded to `telegram_wait(mode='unattended')`.",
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
        title="Start Telegram Remote Control (/tgbot)",
        description="Connect this session to Telegram remote control (use `once <task>` for non-blocking report-only mode).",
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
                "Telegram One-Shot Report Mode (Non-Blocking):\n"
                "1. Immediately call `telegram_register_session(project_path='<workspace absolute path>')`.\n"
                f"2. Execute this task: {cleaned or 'Summarize current project status and git diff'}.\n"
                "3. Send the result via `telegram_report(event='completed', summary=..., details=..., actions=[...])`.\n"
                "4. STOP and return to normal local chat — DO NOT call `telegram_wait`."
            )

        if cleaned:
            return (
                "Enter Telegram Remote Control Mode immediately (do NOT spend turns inspecting MCP schemas first):\n"
                "1. Call `telegram_register_session(project_path='<workspace absolute path>', current_task=...)`.\n"
                f"2. Execute this task: {cleaned}\n"
                "   - Use `telegram_ask` whenever you need user approval or a decision.\n"
                "   - Call `telegram_check_inbox` occasionally during long work.\n"
                "3. Report completion via `telegram_report(event='completed', summary=..., details=..., actions=[...])` with 2-4 next-step buttons.\n"
                "4. Immediately call `telegram_wait(mode='unattended')` (reusing the same `session_id`) for the next mobile instruction.\n"
                "5. On `[WAIT_CHUNK_TIMEOUT]`, call `telegram_wait(mode='unattended')` again silently without re-reporting.\n"
                "6. Exit cleanly on `[EXIT_REMOTE_MODE]` or `[WAIT_INTERRUPTED]`."
            )

        return (
            "Enter Telegram Remote Control Mode IMMEDIATELY (do NOT explore workspace files or read tool schemas first):\n"
            "1. Call `telegram_register_session(project_path='<workspace absolute path>')`.\n"
            "2. Immediately call `telegram_report(event='info', summary='✅ 会话已接入 Telegram 远程控制，随时可发指令', "
            "actions=[{'emoji':'🔍','text':'概览项目结构','action':'简要介绍当前项目的目录结构与核心模块'}, "
            "{'emoji':'📊','text':'查看 Git 状态','action':'查看当前 git status 和最近提交记录'}, "
            "{'emoji':'🧪','text':'检查并运行测试','action':'检查项目测试配置并运行测试'}])`.\n"
            "3. Immediately call `telegram_wait(mode='unattended')` (reusing the same `session_id`) to wait for mobile instructions.\n"
            "4. When `[TELEGRAM_INSTRUCTION]` arrives, execute it, report via `telegram_report`, then call `telegram_wait(mode='unattended')` again.\n"
            "5. On `[WAIT_CHUNK_TIMEOUT]`, silently call `telegram_wait(mode='unattended')` again without re-sending any report.\n"
            "6. Exit cleanly on `[EXIT_REMOTE_MODE]` or `[WAIT_INTERRUPTED]`."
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
