"""Async Telegram Bot HTTP API client with HTML safety, chunking, and route tracking."""

from __future__ import annotations

import html
import logging
import mimetypes
from pathlib import Path
from typing import Any

import httpx

from .storage import StateStore

logger = logging.getLogger(__name__)

TELEGRAM_MAX_TEXT = 3900
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}

CLIENT_BADGES: dict[str, tuple[str, str]] = {
    "antigravity-app": ("🚀", "Antigravity App"),
    "antigravity-cli": ("⚡", "Agy CLI"),
    "antigravity-ide": ("🚀", "Antigravity IDE"),
    "claude-desktop": ("🟣", "Claude Desktop"),
    "claude-code": ("🟣", "Claude Code"),
    "claude-code-app": ("🟣", "Claude Code App"),
    "codex-app": ("🟢", "Codex App"),
    "codex-cli": ("🟢", "Codex CLI"),
}


def escape_html(text: str) -> str:
    """Escape text for Telegram HTML parse_mode."""
    return html.escape(text or "", quote=False)


def client_badge(client_type: str) -> str:
    """Return icon + human-friendly label for a client type."""
    icon, label = CLIENT_BADGES.get(client_type, ("🤖", client_type or "MCP"))
    return f"{icon} {label}"


def client_icon(client_type: str) -> str:
    icon, _ = CLIENT_BADGES.get(client_type, ("🤖", "MCP"))
    return icon


def chunk_plain_text(text: str, max_len: int = TELEGRAM_MAX_TEXT) -> list[str]:
    """Split plain text cleanly into Telegram-safe chunks."""
    if len(text) <= max_len:
        return [text]

    chunks: list[str] = []
    remaining = text
    while len(remaining) > max_len:
        split_at = remaining.rfind("\n", 0, max_len)
        if split_at < max_len // 2:
            split_at = remaining.rfind(" ", 0, max_len)
        if split_at < max_len // 2:
            split_at = max_len
        chunks.append(remaining[:split_at].rstrip())
        remaining = remaining[split_at:].lstrip("\n")
    if remaining:
        chunks.append(remaining)
    return chunks


def format_session_header(
    session_id: str,
    *,
    alias: str | None = None,
    client_type: str = "mcp-client",
    event_icon: str = "🔔",
    title: str = "",
) -> str:
    """Build consistent HTML header line for outbound Telegram messages."""
    name = f"{alias} · {session_id}" if alias else session_id
    icon = client_icon(client_type)
    header = f"{event_icon} <b>[{escape_html(name)}]</b> {icon}"
    if title:
        header += f" <i>{escape_html(title)}</i>"
    return header


def format_report_html(
    session_id: str,
    event: str,
    summary: str,
    *,
    alias: str | None = None,
    client_type: str = "mcp-client",
    details: str = "",
    has_actions: bool = False,
) -> list[str]:
    """Render structured report as one or more Telegram HTML messages."""
    event_map = {
        "completed": ("✅", "完成"),
        "progress": ("⏳", "进度"),
        "error": ("❌", "错误"),
        "info": ("ℹ️", "信息"),
        "question": ("❓", "询问"),
    }
    icon, label = event_map.get(event, ("🔔", event))
    header = format_session_header(
        session_id, alias=alias, client_type=client_type, event_icon=icon, title=label
    )
    body = f"{header}\n{escape_html(summary)}"
    footer = "\n\n💡 <i>可直接点击下方建议按钮，或直接回复任意指令</i>" if has_actions else ""

    if not details:
        if len(body) + len(footer) <= TELEGRAM_MAX_TEXT:
            return [body + footer]
        raw_chunks = chunk_plain_text(summary, max_len=3400)
        out = [
            f"{header}\n{escape_html(c)}" + (footer if i == len(raw_chunks) - 1 else "")
            for i, c in enumerate(raw_chunks)
        ]
        return out

    details_block = f"\n\n━━━━━━━━━━━━\n📝 <b>详情</b>\n{escape_html(details)}"
    if len(body) + len(details_block) + len(footer) <= TELEGRAM_MAX_TEXT:
        return [body + details_block + footer]

    # Split details cleanly into follow-up messages; attach footer to last message
    detail_chunks = chunk_plain_text(details, max_len=3400)
    messages = [body]
    total = len(detail_chunks)
    for idx, chunk in enumerate(detail_chunks, 1):
        prefix = f"📝 <b>详情 ({idx}/{total})</b>\n" if total > 1 else "📝 <b>详情</b>\n"
        msg = prefix + escape_html(chunk)
        if idx == total:
            msg += footer
        messages.append(msg)
    return messages


def format_question_html(
    session_id: str,
    question: str,
    *,
    alias: str | None = None,
    client_type: str = "mcp-client",
    kind: str = "question",
    details: str = "",
    has_options: bool = False,
) -> list[str]:
    """Render an interactive question / approval prompt in Telegram HTML."""
    kind_map = {
        "question": ("❓", "等待回复"),
        "approval": ("🔐", "等待审批"),
        "decision": ("🧭", "需要决策"),
    }
    icon, label = kind_map.get(kind, ("❓", "等待回复"))
    header = format_session_header(
        session_id, alias=alias, client_type=client_type, event_icon=icon, title=label
    )
    hint = (
        "\n\n👆 <i>点击按钮或直接回复此消息作答</i>"
        if has_options
        else "\n\n💬 <i>直接回复此消息即可继续</i>"
    )
    body = f"{header}\n{escape_html(question)}"
    if details:
        details_part = f"\n\n━━━━━━━━━━━━\n📋 <b>背景信息</b>\n{escape_html(details)}"
        if len(body) + len(details_part) + len(hint) <= TELEGRAM_MAX_TEXT:
            return [body + details_part + hint]
        chunks = chunk_plain_text(details, max_len=3400)
        messages = [body]
        for idx, chunk in enumerate(chunks, 1):
            suffix = hint if idx == len(chunks) else ""
            messages.append(f"📋 <b>背景 ({idx}/{len(chunks)})</b>\n{escape_html(chunk)}{suffix}")
        return messages
    return [body + hint]


class TelegramClient:
    """Async Telegram Bot API helper backed by httpx."""

    def __init__(self, bot_token: str, store: StateStore | None = None):
        self.bot_token = bot_token
        self.store = store
        self.base_url = f"https://api.telegram.org/bot{bot_token}"

    async def _post_json(
        self, method: str, payload: dict[str, Any], timeout: float = 15.0
    ) -> dict[str, Any]:
        url = f"{self.base_url}/{method}"
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(url, json=payload)
            if resp.status_code == 400 and payload.get("parse_mode"):
                # Safe fallback: retry without parse_mode if formatting was rejected
                logger.warning("Telegram %s parse_mode failed (400); retrying plain text", method)
                fallback = dict(payload)
                fallback.pop("parse_mode", None)
                resp = await client.post(url, json=fallback)
            resp.raise_for_status()
            data = resp.json()
            if not data.get("ok"):
                raise RuntimeError(f"Telegram API error: {data.get('description', data)}")
            return data.get("result", {})

    async def send_message(
        self,
        chat_id: str,
        text: str,
        *,
        parse_mode: str | None = "HTML",
        reply_markup: dict[str, Any] | None = None,
        disable_notification: bool = False,
        session_id: str | None = None,
        question_id: str | None = None,
    ) -> int | None:
        """Send a single message and optionally record its route for swipe-reply."""
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "disable_notification": disable_notification,
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_markup:
            payload["reply_markup"] = reply_markup

        result = await self._post_json("sendMessage", payload)
        msg_id = result.get("message_id")
        if msg_id and session_id and self.store:
            try:
                self.store.record_message_route(
                    telegram_message_id=int(msg_id),
                    chat_id=str(chat_id),
                    session_id=session_id,
                    question_id=question_id,
                )
            except Exception as exc:
                logger.debug("Failed to record message route: %s", exc)
        return int(msg_id) if msg_id is not None else None

    async def send_messages(
        self,
        chat_id: str,
        messages: list[str],
        *,
        parse_mode: str | None = "HTML",
        reply_markup: dict[str, Any] | None = None,
        disable_notification: bool = False,
        session_id: str | None = None,
        question_id: str | None = None,
    ) -> list[int]:
        """Send multiple chunked messages, attaching inline keyboard to the final chunk."""
        sent_ids: list[int] = []
        total = len(messages)
        for idx, msg in enumerate(messages):
            is_last = idx == total - 1
            mid = await self.send_message(
                chat_id,
                msg,
                parse_mode=parse_mode,
                reply_markup=reply_markup if is_last else None,
                disable_notification=disable_notification,
                session_id=session_id,
                question_id=question_id,
            )
            if mid is not None:
                sent_ids.append(mid)
        return sent_ids

    async def send_code(
        self,
        chat_id: str,
        code: str,
        *,
        language: str = "",
        caption: str = "",
        session_id: str | None = None,
        alias: str | None = None,
        client_type: str = "mcp-client",
    ) -> int | None:
        """Send syntax-highlighted code block, or upload as file if too large."""
        header = format_session_header(
            session_id or "code",
            alias=alias,
            client_type=client_type,
            event_icon="💻",
            title=caption or "代码片段",
        )
        lang_attr = f' class="language-{escape_html(language)}"' if language else ""
        escaped_code = escape_html(code)
        full_msg = f"{header}\n<pre><code{lang_attr}>{escaped_code}</code></pre>"

        if len(full_msg) <= TELEGRAM_MAX_TEXT:
            return await self.send_message(
                chat_id,
                full_msg,
                parse_mode="HTML",
                session_id=session_id,
            )

        # Too big for inline message -> upload as downloadable text/source attachment
        ext_map = {
            "python": ".py",
            "py": ".py",
            "javascript": ".js",
            "js": ".js",
            "typescript": ".ts",
            "ts": ".ts",
            "go": ".go",
            "rust": ".rs",
            "bash": ".sh",
            "sh": ".sh",
            "json": ".json",
            "yaml": ".yaml",
            "toml": ".toml",
            "diff": ".diff",
            "sql": ".sql",
            "markdown": ".md",
        }
        ext = ext_map.get(language.lower(), ".txt")
        filename = f"snippet{ext}"
        file_caption = f"💻 [{alias or session_id or 'code'}] {caption or '代码片段'}"
        return await self.send_bytes_as_document(
            chat_id,
            code.encode("utf-8"),
            filename=filename,
            caption=file_caption[:1000],
            session_id=session_id,
        )

    async def send_bytes_as_document(
        self,
        chat_id: str,
        content: bytes,
        *,
        filename: str,
        caption: str = "",
        session_id: str | None = None,
    ) -> int | None:
        url = f"{self.base_url}/sendDocument"
        mime, _ = mimetypes.guess_type(filename)
        files = {"document": (filename, content, mime or "application/octet-stream")}
        data: dict[str, Any] = {"chat_id": chat_id}
        if caption:
            data["caption"] = caption[:1024]
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(url, data=data, files=files)
            resp.raise_for_status()
            payload = resp.json()
            if not payload.get("ok"):
                raise RuntimeError(f"Telegram API error: {payload}")
            msg_id = payload.get("result", {}).get("message_id")
            if msg_id and session_id and self.store:
                self.store.record_message_route(int(msg_id), str(chat_id), session_id)
            return int(msg_id) if msg_id is not None else None

    async def send_file(
        self,
        chat_id: str,
        file_path: Path,
        *,
        caption: str = "",
        as_document: bool = False,
        session_id: str | None = None,
    ) -> int | None:
        """Send an image (as photo unless as_document=True) or any file as document."""
        ext = file_path.suffix.lower()
        is_image = (ext in IMAGE_EXTENSIONS) and not as_document
        method = "sendPhoto" if is_image else "sendDocument"
        field_name = "photo" if is_image else "document"
        mime, _ = mimetypes.guess_type(str(file_path))

        url = f"{self.base_url}/{method}"
        with open(file_path, "rb") as fh:
            files = {field_name: (file_path.name, fh, mime or "application/octet-stream")}
            data: dict[str, Any] = {"chat_id": chat_id}
            if caption:
                data["caption"] = caption[:1024]
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.post(url, data=data, files=files)
                if resp.status_code == 400 and is_image:
                    # Fallback: large/odd image dimensions rejected by sendPhoto -> sendDocument
                    fh.seek(0)
                    files_doc = {"document": (file_path.name, fh, mime or "application/octet-stream")}
                    resp = await client.post(
                        f"{self.base_url}/sendDocument", data=data, files=files_doc
                    )
                resp.raise_for_status()
                payload = resp.json()
                if not payload.get("ok"):
                    raise RuntimeError(f"Telegram API error: {payload}")
                msg_id = payload.get("result", {}).get("message_id")
                if msg_id and session_id and self.store:
                    self.store.record_message_route(int(msg_id), str(chat_id), session_id)
                return int(msg_id) if msg_id is not None else None

    async def send_chat_action(self, chat_id: str, action: str = "typing") -> None:
        try:
            await self._post_json(
                "sendChatAction", {"chat_id": chat_id, "action": action}, timeout=5.0
            )
        except Exception:
            pass

    async def get_me(self) -> dict[str, Any]:
        url = f"{self.base_url}/getMe"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()
            if not data.get("ok"):
                raise RuntimeError(f"Telegram getMe failed: {data}")
            return data["result"]
