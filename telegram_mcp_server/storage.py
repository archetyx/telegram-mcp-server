"""SQLite WAL shared state store for multi-process Telegram MCP Server v2."""

from __future__ import annotations

import json
import os
import re
import secrets
import socket
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from .config import get_db_path

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    alias TEXT UNIQUE,
    client_type TEXT NOT NULL DEFAULT 'mcp-client',
    project_path TEXT NOT NULL DEFAULT '',
    chat_id TEXT NOT NULL DEFAULT '',
    pid INTEGER,
    hostname TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'running',
    current_task TEXT NOT NULL DEFAULT '',
    last_summary TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    last_active REAL NOT NULL,
    heartbeat_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sessions_status ON sessions(status);
CREATE INDEX IF NOT EXISTS idx_sessions_alias ON sessions(alias);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    direction TEXT NOT NULL DEFAULT 'inbound',
    content TEXT NOT NULL,
    msg_type TEXT NOT NULL DEFAULT 'text',
    attachments_json TEXT,
    reply_to_question_id TEXT,
    consumed INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    consumed_at REAL
);

CREATE INDEX IF NOT EXISTS idx_messages_session_pending
    ON messages(session_id, direction, consumed, id);

CREATE TABLE IF NOT EXISTS actions (
    action_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    question_id TEXT,
    label TEXT NOT NULL,
    command TEXT NOT NULL,
    action_type TEXT NOT NULL DEFAULT 'command',
    expires_at REAL NOT NULL,
    executed INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_actions_expires ON actions(expires_at);

CREATE TABLE IF NOT EXISTS message_routes (
    telegram_message_id INTEGER NOT NULL,
    chat_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    question_id TEXT,
    created_at REAL NOT NULL,
    PRIMARY KEY (telegram_message_id, chat_id)
);

CREATE INDEX IF NOT EXISTS idx_routes_created ON message_routes(created_at);

CREATE TABLE IF NOT EXISTS user_state (
    user_id TEXT PRIMARY KEY,
    active_session_id TEXT,
    pending_message_json TEXT,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS question_polls (
    question_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    options_json TEXT NOT NULL,
    selected_json TEXT NOT NULL DEFAULT '[]',
    extra_buttons_json TEXT NOT NULL DEFAULT '[]',
    expires_at REAL NOT NULL,
    submitted INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
"""


def sanitize_slug(value: str, fallback: str = "session", max_len: int = 18) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", value.strip()).strip("-_").lower()
    if not cleaned:
        cleaned = fallback
    return cleaned[:max_len]


def generate_session_id(prefix: str, workspace_path: str) -> str:
    proj = Path(workspace_path).name if workspace_path else "workspace"
    slug = sanitize_slug(proj, fallback="ws", max_len=14)
    rand = secrets.token_hex(2)
    return f"{sanitize_slug(prefix, fallback='mcp', max_len=10)}-{slug}-{rand}"


def _pid_is_alive(pid: int | None) -> bool:
    """Check if an OS process ID is currently alive on this machine."""
    if not pid or pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, int(pid))
            if handle:
                kernel32.CloseHandle(handle)
                return True
            return False
        except Exception:
            return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


@dataclass
class SessionRecord:
    session_id: str
    alias: str | None = None
    client_type: str = "mcp-client"
    project_path: str = ""
    chat_id: str = ""
    pid: int | None = None
    hostname: str = ""
    status: str = "running"  # running | waiting | idle | offline | error
    current_task: str = ""
    last_summary: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    last_active: float = field(default_factory=time.time)
    heartbeat_at: float = field(default_factory=time.time)

    @property
    def display_name(self) -> str:
        if self.alias:
            return f"{self.alias} ({self.session_id})"
        return self.session_id

    @property
    def short_name(self) -> str:
        return self.alias or self.session_id

    @property
    def is_desktop_client(self) -> bool:
        lowered = self.client_type.lower()
        return any(tag in lowered for tag in ("app", "desktop", "ide"))

    @property
    def is_live(self) -> bool:
        return self.status != "offline"

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "alias": self.alias,
            "client_type": self.client_type,
            "project_path": self.project_path,
            "chat_id": self.chat_id,
            "pid": self.pid,
            "hostname": self.hostname,
            "status": self.status,
            "current_task": self.current_task,
            "last_summary": self.last_summary,
            "metadata": self.metadata,
            "created_at": self.created_at,
            "last_active": self.last_active,
            "heartbeat_at": self.heartbeat_at,
        }


@dataclass
class InboxMessage:
    id: int
    session_id: str
    direction: str
    content: str
    msg_type: str = "text"
    attachments: list[dict[str, Any]] = field(default_factory=list)
    reply_to_question_id: str | None = None
    consumed: bool = False
    created_at: float = 0.0
    consumed_at: float | None = None


@dataclass
class ActionRecord:
    action_id: str
    session_id: str
    question_id: str | None
    label: str
    command: str
    action_type: str
    expires_at: float
    executed: bool
    created_at: float


@dataclass
class MessageRoute:
    telegram_message_id: int
    chat_id: str
    session_id: str
    question_id: str | None
    created_at: float


class StateStore:
    """Thread- and multi-process-safe SQLite WAL state repository."""

    def __init__(self, db_path: Path | str | None = None):
        from .security import ensure_private_dir, ensure_private_file

        self.db_path = Path(db_path) if db_path else get_db_path()
        ensure_private_dir(self.db_path.parent)
        self.hostname = socket.gethostname()
        self._init_schema()
        ensure_private_file(self.db_path)

    @contextmanager
    def _connect(self, immediate: bool = False) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=10.0,
            isolation_level=None,
        )
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA busy_timeout=5000;")
            if immediate:
                conn.execute("BEGIN IMMEDIATE;")
            else:
                conn.execute("BEGIN;")
            yield conn
            if conn.in_transaction:
                conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                try:
                    conn.execute("ROLLBACK;")
                except sqlite3.Error:
                    pass
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA busy_timeout=5000;")
            conn.executescript(SCHEMA_SQL)
        finally:
            conn.close()

    @staticmethod
    def _row_to_session(row: sqlite3.Row) -> SessionRecord:
        try:
            metadata = json.loads(row["metadata_json"] or "{}")
        except Exception:
            metadata = {}
        return SessionRecord(
            session_id=row["session_id"],
            alias=row["alias"],
            client_type=row["client_type"],
            project_path=row["project_path"],
            chat_id=row["chat_id"],
            pid=row["pid"],
            hostname=row["hostname"],
            status=row["status"],
            current_task=row["current_task"],
            last_summary=row["last_summary"],
            metadata=metadata if isinstance(metadata, dict) else {},
            created_at=row["created_at"],
            last_active=row["last_active"],
            heartbeat_at=row["heartbeat_at"],
        )

    @staticmethod
    def _row_to_message(row: sqlite3.Row) -> InboxMessage:
        try:
            attachments = json.loads(row["attachments_json"] or "[]")
        except Exception:
            attachments = []
        return InboxMessage(
            id=row["id"],
            session_id=row["session_id"],
            direction=row["direction"],
            content=row["content"],
            msg_type=row["msg_type"],
            attachments=attachments if isinstance(attachments, list) else [],
            reply_to_question_id=row["reply_to_question_id"],
            consumed=bool(row["consumed"]),
            created_at=row["created_at"],
            consumed_at=row["consumed_at"],
        )

    # ------------------------------------------------------------------
    # Sessions
    # ------------------------------------------------------------------

    def upsert_session(
        self,
        session_id: str,
        *,
        client_type: str = "mcp-client",
        project_path: str = "",
        chat_id: str = "",
        pid: int | None = None,
        status: str = "running",
        current_task: str = "",
        last_summary: str = "",
        alias: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> SessionRecord:
        now = time.time()
        with self._connect(immediate=True) as conn:
            existing = conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
            if existing:
                try:
                    merged_meta = json.loads(existing["metadata_json"] or "{}")
                except Exception:
                    merged_meta = {}
                if metadata:
                    merged_meta.update(metadata)
                conn.execute(
                    """
                    UPDATE sessions SET
                        alias = COALESCE(?, alias),
                        client_type = ?,
                        project_path = CASE WHEN ? != '' THEN ? ELSE project_path END,
                        chat_id = CASE WHEN ? != '' THEN ? ELSE chat_id END,
                        pid = COALESCE(?, pid),
                        hostname = ?,
                        status = ?,
                        current_task = CASE WHEN ? != '' THEN ? ELSE current_task END,
                        last_summary = CASE WHEN ? != '' THEN ? ELSE last_summary END,
                        metadata_json = ?,
                        last_active = ?,
                        heartbeat_at = ?
                    WHERE session_id = ?
                    """,
                    (
                        alias,
                        client_type or existing["client_type"],
                        project_path,
                        project_path,
                        chat_id,
                        chat_id,
                        pid,
                        self.hostname,
                        status,
                        current_task,
                        current_task,
                        last_summary,
                        last_summary,
                        json.dumps(merged_meta, ensure_ascii=False),
                        now,
                        now,
                        session_id,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO sessions (
                        session_id, alias, client_type, project_path, chat_id,
                        pid, hostname, status, current_task, last_summary,
                        metadata_json, created_at, last_active, heartbeat_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_id,
                        alias,
                        client_type,
                        project_path,
                        chat_id,
                        pid,
                        self.hostname,
                        status,
                        current_task,
                        last_summary,
                        json.dumps(metadata or {}, ensure_ascii=False),
                        now,
                        now,
                        now,
                    ),
                )
            row = conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()

        return self._row_to_session(row)

    def get_session(self, session_id: str) -> SessionRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
            return self._row_to_session(row) if row else None

    def resolve_session(self, query: str) -> SessionRecord | None:
        """Resolve session by exact ID, exact alias, or unique prefix/suffix match."""
        q = query.strip()
        if not q:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM sessions WHERE session_id = ? OR alias = ?",
                (q, q),
            ).fetchone()
            if row:
                return self._row_to_session(row)

            all_rows = conn.execute(
                "SELECT * FROM sessions ORDER BY (status != 'offline') DESC, last_active DESC"
            ).fetchall()
            q_low = q.lower()
            exact_ci = [
                r
                for r in all_rows
                if r["session_id"].lower() == q_low or (r["alias"] and r["alias"].lower() == q_low)
            ]
            if len(exact_ci) == 1:
                return self._row_to_session(exact_ci[0])

            prefix_matches = [
                r
                for r in all_rows
                if r["session_id"].lower().startswith(q_low)
                or (r["alias"] and r["alias"].lower().startswith(q_low))
            ]
            if len(prefix_matches) == 1:
                return self._row_to_session(prefix_matches[0])

            suffix_matches = [r for r in all_rows if r["session_id"].lower().endswith(q_low)]
            if len(suffix_matches) == 1:
                return self._row_to_session(suffix_matches[0])

            return None

    def list_sessions(self, include_offline: bool = False) -> list[SessionRecord]:
        with self._connect() as conn:
            if include_offline:
                rows = conn.execute("""
                    SELECT * FROM sessions
                    ORDER BY
                        CASE status
                            WHEN 'waiting' THEN 0
                            WHEN 'running' THEN 1
                            WHEN 'idle' THEN 2
                            WHEN 'error' THEN 3
                            ELSE 4
                        END,
                        last_active DESC
                    """).fetchall()
            else:
                rows = conn.execute("""
                    SELECT * FROM sessions
                    WHERE status != 'offline'
                    ORDER BY
                        CASE status
                            WHEN 'waiting' THEN 0
                            WHEN 'running' THEN 1
                            WHEN 'idle' THEN 2
                            ELSE 3
                        END,
                        last_active DESC
                    """).fetchall()
            return [self._row_to_session(r) for r in rows]

    def find_reusable_session_by_path(
        self,
        project_path: str,
        *,
        client_type: str = "",
        current_pid: int | None = None,
    ) -> SessionRecord | None:
        """Find an existing session for the same workspace that can be safely resumed.

        Reuses a matching workspace session when it belongs to `current_pid` OR when
        its previous process on this host is offline/dead (e.g. after client reconnect
        or app restart). Never hijacks a live session owned by a DIFFERENT alive PID.
        """
        cleaned = (project_path or "").strip()
        if not cleaned:
            return None
        pid_now = current_pid if current_pid is not None else os.getpid()
        with self._connect() as conn:
            if client_type:
                rows = conn.execute(
                    """
                    SELECT * FROM sessions
                    WHERE project_path = ? AND client_type = ? AND hostname = ?
                    ORDER BY last_active DESC
                    """,
                    (cleaned, client_type, self.hostname),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM sessions
                    WHERE project_path = ? AND hostname = ?
                    ORDER BY last_active DESC
                    """,
                    (cleaned, self.hostname),
                ).fetchall()

            for r in rows:
                row_pid = r["pid"]
                if row_pid == pid_now:
                    return self._row_to_session(r)
                if r["status"] == "offline" or not _pid_is_alive(row_pid):
                    return self._row_to_session(r)
        return None

    def update_session(self, session_id: str, **fields: Any) -> SessionRecord | None:
        if not fields:
            return self.get_session(session_id)
        allowed_cols = {
            "alias",
            "client_type",
            "project_path",
            "chat_id",
            "pid",
            "status",
            "current_task",
            "last_summary",
            "last_active",
            "heartbeat_at",
        }
        now = time.time()
        updates: dict[str, Any] = {k: v for k, v in fields.items() if k in allowed_cols}
        if "last_active" not in updates:
            updates["last_active"] = now

        metadata_update = fields.get("metadata")
        with self._connect(immediate=True) as conn:
            existing = conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
            if not existing:
                return None

            if isinstance(metadata_update, dict):
                try:
                    current_meta = json.loads(existing["metadata_json"] or "{}")
                except Exception:
                    current_meta = {}
                current_meta.update(metadata_update)
                updates["metadata_json"] = json.dumps(current_meta, ensure_ascii=False)

            set_clause = ", ".join(f"{col} = ?" for col in updates)
            values = list(updates.values()) + [session_id]
            conn.execute(f"UPDATE sessions SET {set_clause} WHERE session_id = ?", values)
            row = conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
            return self._row_to_session(row) if row else None

    def set_alias(self, session_id: str, alias: str | None) -> tuple[bool, str]:
        cleaned = alias.strip() if alias else None
        if cleaned and not all(c.isalnum() or c in "-_." for c in cleaned):
            return False, "Alias may only contain letters, digits, '-', '_', '.'"
        try:
            updated = self.update_session(session_id, alias=cleaned)
            if not updated:
                return False, f"Session '{session_id}' not found"
            return True, cleaned or ""
        except sqlite3.IntegrityError:
            return False, f"Alias '{cleaned}' is already used by another session"

    def heartbeat(self, session_id: str, pid: int | None = None, status: str | None = None) -> None:
        now = time.time()
        with self._connect(immediate=True) as conn:
            if status:
                conn.execute(
                    "UPDATE sessions SET heartbeat_at = ?, pid = COALESCE(?, pid), status = ? WHERE session_id = ?",
                    (now, pid, status, session_id),
                )
            else:
                conn.execute(
                    "UPDATE sessions SET heartbeat_at = ?, pid = COALESCE(?, pid) WHERE session_id = ?",
                    (now, pid, session_id),
                )

    def mark_offline(self, session_id: str) -> None:
        with self._connect(immediate=True) as conn:
            conn.execute(
                "UPDATE sessions SET status = 'offline', last_active = ? WHERE session_id = ?",
                (time.time(), session_id),
            )

    def delete_session(self, session_id: str) -> bool:
        with self._connect(immediate=True) as conn:
            cur = conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM actions WHERE session_id = ?", (session_id,))
            conn.execute(
                "UPDATE user_state SET active_session_id = NULL WHERE active_session_id = ?",
                (session_id,),
            )
            return cur.rowcount > 0

    def refresh_liveness(self, stale_seconds: int = 90) -> list[str]:
        """Detect dead MCP processes or stale sessions and mark them offline."""
        now = time.time()
        marked_offline: list[str] = []
        with self._connect(immediate=True) as conn:
            rows = conn.execute(
                "SELECT session_id, pid, hostname, heartbeat_at FROM sessions WHERE status != 'offline'"
            ).fetchall()
            for r in rows:
                sid = r["session_id"]
                pid = r["pid"]
                host = r["hostname"]
                hb = r["heartbeat_at"]

                dead = False
                if pid and host == self.hostname and not _pid_is_alive(pid):
                    dead = True
                elif (
                    stale_seconds > 0
                    and (now - hb) > stale_seconds
                    and not (pid and host == self.hostname and _pid_is_alive(pid))
                ):
                    dead = True

                if dead:
                    conn.execute(
                        "UPDATE sessions SET status = 'offline' WHERE session_id = ?", (sid,)
                    )
                    marked_offline.append(sid)
        return marked_offline

    def prune_offline(self) -> int:
        """Delete offline sessions and expired actions/routes."""
        now = time.time()
        with self._connect(immediate=True) as conn:
            offline_rows = conn.execute(
                "SELECT session_id FROM sessions WHERE status = 'offline'"
            ).fetchall()
            offline_ids = [r["session_id"] for r in offline_rows]
            for sid in offline_ids:
                conn.execute("DELETE FROM sessions WHERE session_id = ?", (sid,))
                conn.execute("DELETE FROM messages WHERE session_id = ?", (sid,))
                conn.execute("DELETE FROM actions WHERE session_id = ?", (sid,))
                conn.execute(
                    "UPDATE user_state SET active_session_id = NULL WHERE active_session_id = ?",
                    (sid,),
                )
            conn.execute("DELETE FROM actions WHERE expires_at < ?", (now,))
            conn.execute("DELETE FROM question_polls WHERE expires_at < ?", (now,))
            conn.execute("DELETE FROM message_routes WHERE created_at < ?", (now - 7 * 86400,))
            return len(offline_ids)

    # ------------------------------------------------------------------
    # Messages / Inbox
    # ------------------------------------------------------------------

    def enqueue_message(
        self,
        session_id: str,
        content: str,
        *,
        msg_type: str = "text",
        attachments: list[dict[str, Any]] | None = None,
        reply_to_question_id: str | None = None,
        direction: str = "inbound",
        already_consumed: bool = False,
    ) -> int:
        now = time.time()
        consumed = 1 if (direction != "inbound" or already_consumed) else 0
        consumed_at = now if consumed else None
        with self._connect(immediate=True) as conn:
            cur = conn.execute(
                """
                INSERT INTO messages (
                    session_id, direction, content, msg_type,
                    attachments_json, reply_to_question_id, consumed, created_at, consumed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    direction,
                    content,
                    msg_type,
                    json.dumps(attachments or [], ensure_ascii=False) if attachments else None,
                    reply_to_question_id,
                    consumed,
                    now,
                    consumed_at,
                ),
            )
            conn.execute(
                "UPDATE sessions SET last_active = ? WHERE session_id = ?",
                (now, session_id),
            )
            return int(cur.lastrowid)

    def pop_inbox(
        self,
        session_id: str,
        question_id: str | None = None,
        *,
        min_created_at: float | None = None,
    ) -> InboxMessage | None:
        """Atomically pop the oldest matching unconsumed inbound message for a session.

        When `question_id` is supplied:
        1. Prefer an explicit button/swipe reply bound to `reply_to_question_id == question_id`.
        2. Otherwise, accept an untagged fresh message (`reply_to_question_id IS NULL`) ONLY if
           it arrived at or after `min_created_at` (when specified), preventing stale pre-question
           messages or answers to OTHER questions from hijacking this question!
        """
        now = time.time()
        with self._connect(immediate=True) as conn:
            row = None
            if question_id:
                row = conn.execute(
                    """
                    SELECT * FROM messages
                    WHERE session_id = ? AND direction = 'inbound' AND consumed = 0
                      AND reply_to_question_id = ?
                    ORDER BY id ASC LIMIT 1
                    """,
                    (session_id, question_id),
                ).fetchone()
                if row is None:
                    if min_created_at is not None:
                        row = conn.execute(
                            """
                            SELECT * FROM messages
                            WHERE session_id = ? AND direction = 'inbound' AND consumed = 0
                              AND reply_to_question_id IS NULL AND created_at >= ?
                            ORDER BY id ASC LIMIT 1
                            """,
                            (session_id, float(min_created_at)),
                        ).fetchone()
                    else:
                        row = conn.execute(
                            """
                            SELECT * FROM messages
                            WHERE session_id = ? AND direction = 'inbound' AND consumed = 0
                              AND reply_to_question_id IS NULL
                            ORDER BY id ASC LIMIT 1
                            """,
                            (session_id,),
                        ).fetchone()
            else:
                if min_created_at is not None:
                    row = conn.execute(
                        """
                        SELECT * FROM messages
                        WHERE session_id = ? AND direction = 'inbound' AND consumed = 0
                          AND created_at >= ?
                        ORDER BY id ASC LIMIT 1
                        """,
                        (session_id, float(min_created_at)),
                    ).fetchone()
                else:
                    row = conn.execute(
                        """
                        SELECT * FROM messages
                        WHERE session_id = ? AND direction = 'inbound' AND consumed = 0
                        ORDER BY id ASC LIMIT 1
                        """,
                        (session_id,),
                    ).fetchone()
            if row is None:
                return None
            conn.execute(
                "UPDATE messages SET consumed = 1, consumed_at = ? WHERE id = ?",
                (now, row["id"]),
            )
            msg = self._row_to_message(row)
            msg.consumed = True
            msg.consumed_at = now
            return msg

    def pop_inbox_batch(
        self,
        session_id: str,
        *,
        max_items: int = 10,
        min_created_at: float | None = None,
    ) -> list[InboxMessage]:
        """Atomically pop up to `max_items` unconsumed inbound messages in arrival order."""
        now = time.time()
        cap = max(1, min(int(max_items), 25))
        with self._connect(immediate=True) as conn:
            if min_created_at is not None:
                rows = conn.execute(
                    """
                    SELECT * FROM messages
                    WHERE session_id = ? AND direction = 'inbound' AND consumed = 0
                      AND created_at >= ?
                    ORDER BY id ASC LIMIT ?
                    """,
                    (session_id, float(min_created_at), cap),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM messages
                    WHERE session_id = ? AND direction = 'inbound' AND consumed = 0
                    ORDER BY id ASC LIMIT ?
                    """,
                    (session_id, cap),
                ).fetchall()
            if not rows:
                return []
            ids = [r["id"] for r in rows]
            placeholders = ", ".join("?" for _ in ids)
            conn.execute(
                f"UPDATE messages SET consumed = 1, consumed_at = ? WHERE id IN ({placeholders})",
                [now, *ids],
            )
            out: list[InboxMessage] = []
            for r in rows:
                m = self._row_to_message(r)
                m.consumed = True
                m.consumed_at = now
                out.append(m)
            return out

    def peek_inbox(self, session_id: str, limit: int = 10) -> list[InboxMessage]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM messages
                WHERE session_id = ? AND direction = 'inbound' AND consumed = 0
                ORDER BY id ASC LIMIT ?
                """,
                (session_id, limit),
            ).fetchall()
            return [self._row_to_message(r) for r in rows]

    def count_pending(self, session_id: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM messages WHERE session_id = ? AND direction = 'inbound' AND consumed = 0",
                (session_id,),
            ).fetchone()
            return int(row["cnt"]) if row else 0

    def clear_inbox(self, session_id: str) -> int:
        now = time.time()
        with self._connect(immediate=True) as conn:
            cur = conn.execute(
                "UPDATE messages SET consumed = 1, consumed_at = ? WHERE session_id = ? AND direction = 'inbound' AND consumed = 0",
                (now, session_id),
            )
            return cur.rowcount

    # ------------------------------------------------------------------
    # Dynamic Actions / Buttons & Multi-Select Polls
    # ------------------------------------------------------------------

    def create_action(
        self,
        action_id: str,
        session_id: str,
        label: str,
        command: str,
        *,
        action_type: str = "command",
        question_id: str | None = None,
        ttl_seconds: int = 86400,
    ) -> ActionRecord:
        now = time.time()
        expires = now + ttl_seconds
        with self._connect(immediate=True) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO actions (
                    action_id, session_id, question_id, label, command,
                    action_type, expires_at, executed, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (action_id, session_id, question_id, label, command, action_type, expires, now),
            )
        return ActionRecord(
            action_id=action_id,
            session_id=session_id,
            question_id=question_id,
            label=label,
            command=command,
            action_type=action_type,
            expires_at=expires,
            executed=False,
            created_at=now,
        )

    def consume_action(self, action_id: str) -> tuple[ActionRecord | None, str]:
        """Atomically fetch and mark an action executed. Returns (record, error_reason)."""
        now = time.time()
        with self._connect(immediate=True) as conn:
            row = conn.execute("SELECT * FROM actions WHERE action_id = ?", (action_id,)).fetchone()
            if not row:
                return None, "not_found"
            if row["expires_at"] < now:
                return None, "expired"
            if row["executed"]:
                return None, "already_executed"
            conn.execute("UPDATE actions SET executed = 1 WHERE action_id = ?", (action_id,))
            return (
                ActionRecord(
                    action_id=row["action_id"],
                    session_id=row["session_id"],
                    question_id=row["question_id"],
                    label=row["label"],
                    command=row["command"],
                    action_type=row["action_type"],
                    expires_at=row["expires_at"],
                    executed=True,
                    created_at=row["created_at"],
                ),
                "",
            )

    def create_poll(
        self,
        question_id: str,
        session_id: str,
        options: list[dict[str, str]],
        *,
        extra_buttons: list[dict[str, str]] | None = None,
        ttl_seconds: int = 86400,
    ) -> None:
        """Persist multi-select question state for interactive checkbox toggling."""
        now = time.time()
        with self._connect(immediate=True) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO question_polls (
                    question_id, session_id, options_json, selected_json,
                    extra_buttons_json, expires_at, submitted, created_at
                ) VALUES (?, ?, ?, '[]', ?, ?, 0, ?)
                """,
                (
                    question_id,
                    session_id,
                    json.dumps(options, ensure_ascii=False),
                    json.dumps(extra_buttons or [], ensure_ascii=False),
                    now + ttl_seconds,
                    now,
                ),
            )

    def toggle_poll_option(self, question_id: str, index: int) -> tuple[dict[str, Any] | None, str]:
        """Atomically toggle option `index` in a multi-select question."""
        now = time.time()
        with self._connect(immediate=True) as conn:
            row = conn.execute(
                "SELECT * FROM question_polls WHERE question_id = ?", (question_id,)
            ).fetchone()
            if not row:
                return None, "not_found"
            if row["expires_at"] < now:
                return None, "expired"
            if row["submitted"]:
                return None, "already_submitted"

            options = json.loads(row["options_json"] or "[]")
            selected: list[int] = json.loads(row["selected_json"] or "[]")
            extra_buttons = json.loads(row["extra_buttons_json"] or "[]")
            if not (0 <= index < len(options)):
                return None, "invalid_index"

            if index in selected:
                selected = [i for i in selected if i != index]
            else:
                selected.append(index)
                selected.sort()

            conn.execute(
                "UPDATE question_polls SET selected_json = ? WHERE question_id = ?",
                (json.dumps(selected), question_id),
            )
            return (
                {
                    "question_id": question_id,
                    "session_id": row["session_id"],
                    "options": options,
                    "selected": selected,
                    "extra_buttons": extra_buttons,
                },
                "",
            )

    def submit_poll(self, question_id: str) -> tuple[dict[str, Any] | None, str]:
        """Atomically finalize a multi-select question and return chosen options."""
        now = time.time()
        with self._connect(immediate=True) as conn:
            row = conn.execute(
                "SELECT * FROM question_polls WHERE question_id = ?", (question_id,)
            ).fetchone()
            if not row:
                return None, "not_found"
            if row["expires_at"] < now:
                return None, "expired"
            if row["submitted"]:
                return None, "already_submitted"

            options = json.loads(row["options_json"] or "[]")
            selected: list[int] = json.loads(row["selected_json"] or "[]")
            extra_buttons = json.loads(row["extra_buttons_json"] or "[]")
            if not selected:
                return None, "empty_selection"

            conn.execute(
                "UPDATE question_polls SET submitted = 1 WHERE question_id = ?",
                (question_id,),
            )
            chosen = [options[i] for i in selected if 0 <= i < len(options)]
            return (
                {
                    "question_id": question_id,
                    "session_id": row["session_id"],
                    "chosen": chosen,
                    "extra_buttons": extra_buttons,
                },
                "",
            )

    # ------------------------------------------------------------------
    # Message Routes (Telegram message_id -> session_id)
    # ------------------------------------------------------------------

    def record_message_route(
        self,
        telegram_message_id: int,
        chat_id: str,
        session_id: str,
        question_id: str | None = None,
    ) -> None:
        with self._connect(immediate=True) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO message_routes (
                    telegram_message_id, chat_id, session_id, question_id, created_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (int(telegram_message_id), str(chat_id), session_id, question_id, time.time()),
            )

    def lookup_message_route(self, telegram_message_id: int, chat_id: str) -> MessageRoute | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM message_routes WHERE telegram_message_id = ? AND chat_id = ?",
                (int(telegram_message_id), str(chat_id)),
            ).fetchone()
            if not row:
                return None
            return MessageRoute(
                telegram_message_id=row["telegram_message_id"],
                chat_id=row["chat_id"],
                session_id=row["session_id"],
                question_id=row["question_id"],
                created_at=row["created_at"],
            )

    # ------------------------------------------------------------------
    # Persistent User State (Pinned Session & Queued Pending Target Picker)
    # ------------------------------------------------------------------

    def get_active_session(self, user_id: int | str) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT active_session_id FROM user_state WHERE user_id = ?",
                (str(user_id),),
            ).fetchone()
            return row["active_session_id"] if row else None

    def set_active_session(self, user_id: int | str, session_id: str | None) -> None:
        now = time.time()
        with self._connect(immediate=True) as conn:
            conn.execute(
                """
                INSERT INTO user_state (user_id, active_session_id, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    active_session_id = excluded.active_session_id,
                    updated_at = excluded.updated_at
                """,
                (str(user_id), session_id, now),
            )

    def get_pending_message(self, user_id: int | str) -> dict[str, Any] | None:
        items = self.get_pending_messages(user_id)
        return items[-1] if items else None

    def get_pending_messages(self, user_id: int | str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT pending_message_json FROM user_state WHERE user_id = ?",
                (str(user_id),),
            ).fetchone()
            if not row or not row["pending_message_json"]:
                return []
            try:
                data = json.loads(row["pending_message_json"])
                if isinstance(data, dict):
                    return [data]
                if isinstance(data, list):
                    return [x for x in data if isinstance(x, dict)]
            except Exception:
                pass
            return []

    def set_pending_message(self, user_id: int | str, payload: dict[str, Any] | None) -> None:
        now = time.time()
        raw = json.dumps([payload], ensure_ascii=False) if payload is not None else None
        with self._connect(immediate=True) as conn:
            conn.execute(
                """
                INSERT INTO user_state (user_id, pending_message_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    pending_message_json = excluded.pending_message_json,
                    updated_at = excluded.updated_at
                """,
                (str(user_id), raw, now),
            )

    def append_pending_message(self, user_id: int | str, payload: dict[str, Any]) -> int:
        """Append an unrouted message to the user's pending queue without overwriting prior messages."""
        now = time.time()
        with self._connect(immediate=True) as conn:
            row = conn.execute(
                "SELECT pending_message_json FROM user_state WHERE user_id = ?",
                (str(user_id),),
            ).fetchone()
            items: list[dict[str, Any]] = []
            if row and row["pending_message_json"]:
                try:
                    parsed = json.loads(row["pending_message_json"])
                    if isinstance(parsed, dict):
                        items = [parsed]
                    elif isinstance(parsed, list):
                        items = [x for x in parsed if isinstance(x, dict)]
                except Exception:
                    items = []
            items.append(payload)
            items = items[-10:]  # Cap to 10 queued items
            conn.execute(
                """
                INSERT INTO user_state (user_id, pending_message_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    pending_message_json = excluded.pending_message_json,
                    updated_at = excluded.updated_at
                """,
                (str(user_id), json.dumps(items, ensure_ascii=False), now),
            )
            return len(items)

    def pop_pending_messages(self, user_id: int | str) -> list[dict[str, Any]]:
        """Atomically fetch and clear all pending unrouted messages for `user_id`."""
        now = time.time()
        with self._connect(immediate=True) as conn:
            row = conn.execute(
                "SELECT pending_message_json FROM user_state WHERE user_id = ?",
                (str(user_id),),
            ).fetchone()
            if not row or not row["pending_message_json"]:
                return []
            conn.execute(
                "UPDATE user_state SET pending_message_json = NULL, updated_at = ? WHERE user_id = ?",
                (now, str(user_id)),
            )
            try:
                parsed = json.loads(row["pending_message_json"])
                if isinstance(parsed, dict):
                    return [parsed]
                if isinstance(parsed, list):
                    return [x for x in parsed if isinstance(x, dict)]
            except Exception:
                pass
            return []
