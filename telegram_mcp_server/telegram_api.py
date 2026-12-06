"""Async Telegram Bot HTTP API client with Markdown->HTML rendering, expandable blocks, media albums, retries, and route tracking."""

from __future__ import annotations

import asyncio
import html
import json
import logging
import mimetypes
import re
from pathlib import Path
from typing import Any

import httpx

from .security import format_file_size, redact_secrets, safe_error_message
from .storage import StateStore

logger = logging.getLogger(__name__)

TELEGRAM_MAX_TEXT = 3900
EXPANDABLE_THRESHOLD_CHARS = 280
EXPANDABLE_THRESHOLD_LINES = 5
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}

CLIENT_BADGES: dict[str, tuple[str, str]] = {
    "antigravity-app": ("🚀", "Antigravity App"),
    "antigravity-cli": ("⚡", "Agy CLI"),
    "antigravity-ide": ("🚀", "Antigravity IDE"),
    "claude-desktop": ("🟣", "Claude Desktop"),
    "claude-code": ("🟣", "Claude Code CLI"),
    "codex-app": ("🟢", "Codex App"),
    "codex-cli": ("🟢", "Codex CLI"),
}

_FENCED_CODE_RE = re.compile(r"```([a-zA-Z0-9_+-]*)\n?([\s\S]*?)```")
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^\s)]+)\)")
_MD_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+)$", re.MULTILINE)
_MD_BOLD_RE = re.compile(r"\*\*([^*\n]+)\*\*")


def escape_html(text: str) -> str:
    """Escape text for Telegram HTML parse_mode."""
    return html.escape(text or "", quote=False)


def markdown_to_telegram_html(text: str) -> str:
    """Safely convert common LLM Markdown into valid Telegram HTML.

    Preserves raw `<`, `>`, `&` safety while rendering fenced code blocks,
    one-tap copyable `<code>` spans, clickable `<a href>` links, headings, and `<b>` bold.
    """
    if not text:
        return ""
    normalized = text.replace("\r\n", "\n")
    tokens: list[str] = []

    def _stash(html_fragment: str) -> str:
        idx = len(tokens)
        tokens.append(html_fragment)
        return f"\x00TGTOK{idx}END\x00"

    def _replace_fenced(match: re.Match[str]) -> str:
        lang = match.group(1).strip()
        code_body = escape_html(match.group(2).strip("\n"))
        lang_attr = f' class="language-{escape_html(lang)}"' if lang else ""
        return _stash(f"<pre><code{lang_attr}>{code_body}</code></pre>")

    def _replace_inline_code(match: re.Match[str]) -> str:
        return _stash(f"<code>{escape_html(match.group(1))}</code>")

    def _replace_link(match: re.Match[str]) -> str:
        label = escape_html(match.group(1))
        url = html.escape(match.group(2), quote=True)
        return _stash(f'<a href="{url}">{label}</a>')

    step = _FENCED_CODE_RE.sub(_replace_fenced, normalized)
    step = _INLINE_CODE_RE.sub(_replace_inline_code, step)
    step = _MD_LINK_RE.sub(_replace_link, step)

    escaped = escape_html(step)
    escaped = _MD_HEADING_RE.sub(r"<b>\2</b>", escaped)
    escaped = _MD_BOLD_RE.sub(r"<b>\1</b>", escaped)

    for idx, fragment in enumerate(tokens):
        escaped = escaped.replace(f"\x00TGTOK{idx}END\x00", fragment)

    return escaped


def _display_width(text: str) -> int:
    """Approximate visual width on mobile screen (CJK counts as 2, ASCII as 1)."""
    width = 0
    for ch in text:
        width += 2 if ord(ch) > 127 else 1
    return width


def build_inline_keyboard_rows(buttons: list[dict[str, str]]) -> list[list[dict[str, str]]]:
    """Arrange inline buttons cleanly: pair compact buttons 2-per-row, wide buttons 1-per-row."""
    rows: list[list[dict[str, str]]] = []
    pending_compact: dict[str, str] | None = None

    for btn in buttons:
        label = btn.get("text", "")
        is_compact = _display_width(label) <= 22
        if is_compact:
            if pending_compact is None:
                pending_compact = btn
            else:
                rows.append([pending_compact, btn])
                pending_compact = None
        else:
            if pending_compact is not None:
                rows.append([pending_compact])
                pending_compact = None
            rows.append([btn])

    if pending_compact is not None:
        rows.append([pending_compact])

    return rows


def build_multiselect_keyboard(
    question_id: str,
    options: list[dict[str, str]],
    selected_indices: list[int] | set[int],
    *,
    extra_url_buttons: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Build toggleable checkbox inline keyboard for multi-select `telegram_ask`."""
    selected_set = set(selected_indices)
    toggle_btns: list[dict[str, str]] = []
    for idx, opt in enumerate(options):
        mark = "☑️" if idx in selected_set else "⬜"
        base_label = opt.get("label", opt.get("text", f"选项 {idx + 1}"))
        toggle_btns.append(
            {
                "text": f"{mark} {base_label}"[:60],
                "callback_data": f"mopt:{question_id}:{idx}",
            }
        )

    rows = build_inline_keyboard_rows(toggle_btns)
    count = len(selected_set)
    submit_label = f"✅ 确认提交 ({count} 项)" if count > 0 else "✅ 确认提交（请先勾选）"
    rows.append([{"text": submit_label, "callback_data": f"msub:{question_id}"}])

    if extra_url_buttons:
        rows.extend(build_inline_keyboard_rows(extra_url_buttons))

    return {"inline_keyboard": rows}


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


def _format_details_html_section(details: str, heading: str = "详情") -> str:
    """Render `details` using Telegram's native `<blockquote expandable>` when lengthy."""
    rendered = markdown_to_telegram_html(details)
    is_long = (
        len(details) > EXPANDABLE_THRESHOLD_CHARS
        or details.count("\n") >= EXPANDABLE_THRESHOLD_LINES
    )
    if is_long and "<pre>" not in rendered:
        return f"\n\n📝 <b>{escape_html(heading)}（点击展开）</b>\n<blockquote expandable>{rendered}</blockquote>"
    return f"\n\n━━━━━━━━━━━━\n📝 <b>{escape_html(heading)}</b>\n{rendered}"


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
    """Render structured report as one or more mobile-friendly Telegram HTML messages."""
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
    body = f"{header}\n{markdown_to_telegram_html(summary)}"
    footer = "\n\n💡 <i>可直接点击下方建议按钮，或左滑回复本消息</i>" if has_actions else ""

    if not details:
        if len(body) + len(footer) <= TELEGRAM_MAX_TEXT:
            return [body + footer]
        raw_chunks = chunk_plain_text(summary, max_len=3200)
        return [
            f"{header}\n{markdown_to_telegram_html(c)}"
            + (footer if i == len(raw_chunks) - 1 else "")
            for i, c in enumerate(raw_chunks)
        ]

    details_block = _format_details_html_section(details, heading="详情")
    if len(body) + len(details_block) + len(footer) <= TELEGRAM_MAX_TEXT:
        return [body + details_block + footer]

    # Split oversized details into collapsible follow-up chunks
    detail_chunks = chunk_plain_text(details, max_len=3200)
    messages = [body]
    total = len(detail_chunks)
    for idx, chunk in enumerate(detail_chunks, 1):
        prefix = f"📝 <b>详情 ({idx}/{total})</b>\n" if total > 1 else "📝 <b>详情</b>\n"
        rendered_chunk = markdown_to_telegram_html(chunk)
        if len(chunk) > EXPANDABLE_THRESHOLD_CHARS and "<pre>" not in rendered_chunk:
            msg = f"{prefix}<blockquote expandable>{rendered_chunk}</blockquote>"
        else:
            msg = prefix + rendered_chunk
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
    multi_select: bool = False,
    option_descriptions: list[str] | None = None,
) -> list[str]:
    """Render an interactive question / multiple-choice / approval prompt in Telegram HTML."""
    kind_map = {
        "question": ("❓", "等待回复"),
        "approval": ("🔐", "等待审批"),
        "decision": ("🧭", "需要决策"),
    }
    icon, label = kind_map.get(kind, ("❓", "等待回复"))
    if multi_select:
        label = f"{label} · 可多选"
    header = format_session_header(
        session_id, alias=alias, client_type=client_type, event_icon=icon, title=label
    )

    options_body = ""
    if option_descriptions:
        numbered = "\n".join(
            f"<b>{idx}.</b> {markdown_to_telegram_html(desc)}"
            for idx, desc in enumerate(option_descriptions, 1)
        )
        options_body = f"\n\n{numbered}"

    if multi_select:
        hint = "\n\n☑️ <i>可勾选多个选项后点「确认提交」，或直接回复文字说明</i>"
    elif has_options:
        hint = "\n\n👆 <i>点击按钮选择，或直接左滑回复自定义意见</i>"
    else:
        hint = "\n\n💬 <i>直接回复此消息即可继续</i>"

    body = f"{header}\n{markdown_to_telegram_html(question)}{options_body}"
    if details:
        details_part = _format_details_html_section(details, heading="背景信息")
        if len(body) + len(details_part) + len(hint) <= TELEGRAM_MAX_TEXT:
            return [body + details_part + hint]
        chunks = chunk_plain_text(details, max_len=3200)
        messages = [body]
        for idx, chunk in enumerate(chunks, 1):
            suffix = hint if idx == len(chunks) else ""
            rendered = markdown_to_telegram_html(chunk)
            messages.append(
                f"📋 <b>背景 ({idx}/{len(chunks)})</b>\n<blockquote expandable>{rendered}</blockquote>{suffix}"
            )
        return messages

    if len(body) + len(hint) <= TELEGRAM_MAX_TEXT:
        return [body + hint]
    raw_chunks = chunk_plain_text(question, max_len=3200)
    return [
        f"{header}\n{markdown_to_telegram_html(c)}"
        + (options_body + hint if i == len(raw_chunks) - 1 else "")
        for i, c in enumerate(raw_chunks)
    ]


class TelegramClient:
    """Async Telegram Bot API helper with connection pooling, proxy support, retries, and token-safe errors."""

    def __init__(self, bot_token: str, store: StateStore | None = None, *, proxy_url: str = ""):
        self.bot_token = bot_token
        self.store = store
        self.proxy_url = (proxy_url or "").strip()
        self.base_url = f"https://api.telegram.org/bot{bot_token}"
        self._client: httpx.AsyncClient | None = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            kwargs: dict[str, Any] = {"timeout": 30.0}
            if self.proxy_url:
                kwargs["proxy"] = self.proxy_url
            self._client = httpx.AsyncClient(**kwargs)
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None

    async def _request_with_retry(
        self,
        method_http: str,
        url: str,
        *,
        max_attempts: int = 3,
        **kwargs: Any,
    ) -> httpx.Response:
        client = self._get_client()
        last_exc: BaseException | None = None
        for attempt in range(1, max_attempts + 1):
            try:
                if method_http == "GET":
                    resp = await client.get(url, **kwargs)
                else:
                    resp = await client.post(url, **kwargs)

                if resp.status_code == 429 and attempt < max_attempts:
                    retry_after = 1.5
                    try:
                        retry_after = min(
                            5.0,
                            float(resp.json().get("parameters", {}).get("retry_after", 1.5)),
                        )
                    except Exception:
                        pass
                    await asyncio.sleep(retry_after)
                    continue
                return resp
            except httpx.TransportError as exc:
                last_exc = exc
                if attempt >= max_attempts:
                    break
                await asyncio.sleep(0.5 * attempt)

        assert last_exc is not None
        raise RuntimeError(safe_error_message(last_exc, self.bot_token)) from None

    def _raise_for_telegram_response(self, resp: httpx.Response, method: str) -> dict[str, Any]:
        if resp.status_code >= 400:
            desc = ""
            try:
                desc = resp.json().get("description", "")
            except Exception:
                desc = resp.text[:200]
            clean_desc = redact_secrets(desc, (self.bot_token,))
            raise RuntimeError(
                f"Telegram {method} HTTP {resp.status_code}: {clean_desc or 'request failed'}"
            )
        data = resp.json()
        if not data.get("ok"):
            clean_desc = redact_secrets(str(data.get("description", data)), (self.bot_token,))
            raise RuntimeError(f"Telegram API error ({method}): {clean_desc}")
        return data.get("result", {})

    async def _post_json(
        self, method: str, payload: dict[str, Any], timeout: float = 15.0
    ) -> dict[str, Any]:
        url = f"{self.base_url}/{method}"
        resp = await self._request_with_retry("POST", url, json=payload, timeout=timeout)
        if resp.status_code == 400 and payload.get("parse_mode"):
            logger.warning("Telegram %s parse_mode failed (400); retrying plain text", method)
            fallback = dict(payload)
            fallback.pop("parse_mode", None)
            resp = await self._request_with_retry("POST", url, json=fallback, timeout=timeout)
        return self._raise_for_telegram_response(resp, method)

    def _record_route(
        self,
        msg_id: int | None,
        chat_id: str,
        session_id: str | None,
        question_id: str | None = None,
    ) -> None:
        if msg_id is not None and session_id and self.store:
            try:
                self.store.record_message_route(
                    telegram_message_id=int(msg_id),
                    chat_id=str(chat_id),
                    session_id=session_id,
                    question_id=question_id,
                )
            except Exception as exc:
                logger.debug("Failed to record message route: %s", exc)

    async def send_message(
        self,
        chat_id: str,
        text: str,
        *,
        parse_mode: str | None = "HTML",
        reply_markup: dict[str, Any] | None = None,
        disable_notification: bool = False,
        disable_web_page_preview: bool = False,
        session_id: str | None = None,
        question_id: str | None = None,
    ) -> int | None:
        """Send a single message and optionally record its route for swipe-reply."""
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "disable_notification": disable_notification,
        }
        if disable_web_page_preview:
            payload["link_preview_options"] = {"is_disabled": True}
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_markup:
            payload["reply_markup"] = reply_markup

        result = await self._post_json("sendMessage", payload)
        msg_id = result.get("message_id")
        self._record_route(msg_id, chat_id, session_id, question_id)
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
        disable_notification: bool = False,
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
                disable_notification=disable_notification,
                session_id=session_id,
            )

        ext_map = {
            "python": ".py",
            "py": ".py",
            "javascript": ".js",
            "js": ".js",
            "typescript": ".ts",
            "ts": ".ts",
            "tsx": ".tsx",
            "jsx": ".jsx",
            "go": ".go",
            "rust": ".rs",
            "bash": ".sh",
            "sh": ".sh",
            "json": ".json",
            "yaml": ".yaml",
            "toml": ".toml",
            "diff": ".diff",
            "patch": ".patch",
            "sql": ".sql",
            "markdown": ".md",
            "html": ".html",
            "css": ".css",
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
            disable_notification=disable_notification,
        )

    async def send_bytes_as_document(
        self,
        chat_id: str,
        content: bytes,
        *,
        filename: str,
        caption: str = "",
        session_id: str | None = None,
        question_id: str | None = None,
        disable_notification: bool = False,
    ) -> int | None:
        url = f"{self.base_url}/sendDocument"
        mime, _ = mimetypes.guess_type(filename)
        files = {"document": (filename, content, mime or "application/octet-stream")}
        data: dict[str, Any] = {
            "chat_id": chat_id,
            "disable_notification": str(disable_notification).lower(),
        }
        if caption:
            data["caption"] = caption[:1024]
        resp = await self._request_with_retry("POST", url, data=data, files=files, timeout=60.0)
        result = self._raise_for_telegram_response(resp, "sendDocument")
        msg_id = result.get("message_id")
        self._record_route(msg_id, chat_id, session_id, question_id)
        return int(msg_id) if msg_id is not None else None

    async def send_file(
        self,
        chat_id: str,
        file_path: Path,
        *,
        caption: str = "",
        as_document: bool = False,
        disable_notification: bool = False,
        session_id: str | None = None,
        question_id: str | None = None,
    ) -> int | None:
        """Send an image (as photo unless as_document=True) or any Office/PDF/MD/code file."""
        ext = file_path.suffix.lower()
        size_bytes = file_path.stat().st_size
        # Telegram sendPhoto caps at 10 MB; larger images automatically send as lossless document
        is_image = (ext in IMAGE_EXTENSIONS) and not as_document and size_bytes <= 10 * 1024 * 1024
        method = "sendPhoto" if is_image else "sendDocument"
        field_name = "photo" if is_image else "document"
        mime, _ = mimetypes.guess_type(str(file_path))

        url = f"{self.base_url}/{method}"
        file_bytes = file_path.read_bytes()
        files = {field_name: (file_path.name, file_bytes, mime or "application/octet-stream")}
        data: dict[str, Any] = {
            "chat_id": chat_id,
            "disable_notification": str(disable_notification).lower(),
        }
        if caption:
            data["caption"] = caption[:1024]

        resp = await self._request_with_retry("POST", url, data=data, files=files, timeout=60.0)
        if resp.status_code == 400 and is_image:
            # Fallback: tall web screenshots rejected by sendPhoto -> sendDocument
            files_doc = {
                "document": (file_path.name, file_bytes, mime or "application/octet-stream")
            }
            resp = await self._request_with_retry(
                "POST", f"{self.base_url}/sendDocument", data=data, files=files_doc, timeout=60.0
            )
            method = "sendDocument"

        result = self._raise_for_telegram_response(resp, method)
        msg_id = result.get("message_id")
        self._record_route(msg_id, chat_id, session_id, question_id)
        return int(msg_id) if msg_id is not None else None

    async def send_files_bundle(
        self,
        chat_id: str,
        file_paths: list[Path],
        *,
        session_label: str = "",
        session_id: str | None = None,
        question_id: str | None = None,
        disable_notification: bool = False,
    ) -> list[int]:
        """Deliver screenshots, images, Markdown, Office (.docx/.xlsx/.pptx), or PDF files cleanly.

        - Multiple images (2-10) are grouped into a sleek swipeable Telegram mobile album (`sendMediaGroup`).
        - Documents and single images are sent with file-size captions and swipe-reply routes recorded.
        """
        if not file_paths:
            return []

        photos: list[Path] = []
        docs: list[Path] = []
        for p in file_paths:
            if p.suffix.lower() in IMAGE_EXTENSIONS and p.stat().st_size <= 10 * 1024 * 1024:
                photos.append(p)
            else:
                docs.append(p)

        sent_ids: list[int] = []
        prefix = f"[{session_label}] " if session_label else ""

        # Group 2..10 images as a swipeable Media Group album
        if len(photos) >= 2:
            for start in range(0, len(photos), 10):
                batch = photos[start : start + 10]
                if len(batch) == 1:
                    mid = await self.send_file(
                        chat_id,
                        batch[0],
                        caption=f"🖼️ {prefix}{batch[0].name}",
                        disable_notification=disable_notification,
                        session_id=session_id,
                        question_id=question_id,
                    )
                    if mid is not None:
                        sent_ids.append(mid)
                    continue

                media_items: list[dict[str, Any]] = []
                multipart_files: dict[str, Any] = {}
                for idx, img_path in enumerate(batch):
                    attach_key = f"photo_{idx}"
                    mime, _ = mimetypes.guess_type(str(img_path))
                    multipart_files[attach_key] = (
                        img_path.name,
                        img_path.read_bytes(),
                        mime or "image/png",
                    )
                    item: dict[str, Any] = {
                        "type": "photo",
                        "media": f"attach://{attach_key}",
                    }
                    if idx == 0:
                        item["caption"] = (
                            f"🖼️ {prefix}共 {len(batch)} 张图片: "
                            + ", ".join(p.name for p in batch)
                        )[:1024]
                    media_items.append(item)

                data = {
                    "chat_id": chat_id,
                    "media": json.dumps(media_items, ensure_ascii=False),
                    "disable_notification": str(disable_notification).lower(),
                }
                resp = await self._request_with_retry(
                    "POST",
                    f"{self.base_url}/sendMediaGroup",
                    data=data,
                    files=multipart_files,
                    timeout=60.0,
                )
                if resp.status_code == 200 and resp.json().get("ok"):
                    for msg_obj in resp.json().get("result", []):
                        mid = msg_obj.get("message_id")
                        self._record_route(mid, chat_id, session_id, question_id)
                        if mid is not None:
                            sent_ids.append(int(mid))
                else:
                    # Fallback to individual sends if any image dimension rejected album grouping
                    for img_path in batch:
                        mid = await self.send_file(
                            chat_id,
                            img_path,
                            caption=f"🖼️ {prefix}{img_path.name}",
                            disable_notification=disable_notification,
                            session_id=session_id,
                            question_id=question_id,
                        )
                        if mid is not None:
                            sent_ids.append(mid)
        elif len(photos) == 1:
            p = photos[0]
            mid = await self.send_file(
                chat_id,
                p,
                caption=f"🖼️ {prefix}{p.name} ({format_file_size(p.stat().st_size)})",
                disable_notification=disable_notification,
                session_id=session_id,
                question_id=question_id,
            )
            if mid is not None:
                sent_ids.append(mid)

        # Send Office / PDF / Markdown / archive documents
        for doc_path in docs:
            size_str = format_file_size(doc_path.stat().st_size)
            mid = await self.send_file(
                chat_id,
                doc_path,
                caption=f"📎 {prefix}{doc_path.name} ({size_str})",
                as_document=True,
                disable_notification=disable_notification,
                session_id=session_id,
                question_id=question_id,
            )
            if mid is not None:
                sent_ids.append(mid)

        return sent_ids

    async def send_chat_action(self, chat_id: str, action: str = "typing") -> None:
        try:
            await self._post_json(
                "sendChatAction", {"chat_id": chat_id, "action": action}, timeout=5.0
            )
        except Exception:
            pass

    async def get_me(self) -> dict[str, Any]:
        url = f"{self.base_url}/getMe"
        resp = await self._request_with_retry("GET", url, timeout=10.0)
        return self._raise_for_telegram_response(resp, "getMe")
