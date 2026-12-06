"""Telegram Bot Mobile Control Bridge for Telegram MCP Server v2 (100% Pure MCP).

Routes user choices, approvals, swipe-replies, photos/albums, and documents between
your private Telegram and official Antigravity / Claude Code / Codex sessions via MCP.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from pathlib import Path
from typing import Any

from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from .config import Settings, get_uploads_dir
from .security import (
    ensure_private_dir,
    ensure_private_file,
    format_file_size,
    is_sensitive_path,
    safe_error_message,
    validate_outbound_file_path,
)
from .server import EXIT_SENTINEL
from .storage import SessionRecord, StateStore
from .telegram_api import (
    TelegramClient,
    build_multiselect_keyboard,
    client_badge,
    client_icon,
    escape_html,
)

logger = logging.getLogger(__name__)

STATUS_LABELS: dict[str, tuple[str, str]] = {
    "waiting": ("⏸️", "等待回复"),
    "running": ("▶️", "执行中"),
    "idle": ("💤", "空闲待命"),
    "error": ("⚠️", "出错"),
    "offline": ("⚫", "已离线"),
}

_HIDDEN_LS_NAMES = {".git", "__pycache__", "node_modules", ".venv", ".pytest_cache", ".ruff_cache"}


def format_time_ago(ts: float) -> str:
    diff = max(0.0, time.time() - ts)
    if diff < 60:
        return f"{int(diff)}秒前"
    if diff < 3600:
        return f"{int(diff // 60)}分钟前"
    if diff < 86400:
        return f"{int(diff // 3600)}小时前"
    return f"{int(diff // 86400)}天前"


def resolve_safe_workspace_path(project_path: str, relative_path: str) -> Path | None:
    """Resolve `relative_path` safely inside `project_path`, blocking traversal & secret files."""
    if not project_path:
        return None
    try:
        root = Path(project_path).expanduser().resolve()
        raw_candidate = Path(project_path).expanduser() / relative_path
        blocked_raw, _ = is_sensitive_path(raw_candidate)
        if blocked_raw:
            return None
        candidate = raw_candidate.resolve()
        if candidate != root and not candidate.is_relative_to(root):
            return None
        if candidate != root:
            blocked_res, _ = is_sensitive_path(candidate)
            if blocked_res:
                return None
        return candidate
    except Exception:
        return None


def _extract_preserved_url_rows(message: Any) -> list[list[InlineKeyboardButton]]:
    """Extract URL-only buttons from an existing Telegram message so links remain clickable."""
    markup = getattr(message, "reply_markup", None)
    if not markup or not getattr(markup, "inline_keyboard", None):
        return []
    url_rows: list[list[InlineKeyboardButton]] = []
    for row in markup.inline_keyboard:
        url_btns = [b for b in row if getattr(b, "url", None)]
        if url_btns:
            url_rows.append(url_btns)
    return url_rows


class TelegramBotHub:
    """Stateful Telegram Bot controller backed by shared SQLite WAL StateStore."""

    def __init__(
        self,
        settings: Settings,
        store: StateStore,
        api: TelegramClient | None = None,
        *,
        media_group_window: float = 0.7,
    ):
        self.settings = settings
        self.store = store
        self.api = api or TelegramClient(
            settings.bot_token, store=store, proxy_url=settings.proxy_url
        )
        self.media_group_window = media_group_window
        self._media_buffers: dict[str, dict[str, Any]] = {}
        self._media_tasks: dict[str, asyncio.Task[None]] = {}

    # ------------------------------------------------------------------
    # Strict Private-Chat & Personal User-ID Authorization
    # ------------------------------------------------------------------

    def _is_authorized(self, update: Update) -> bool:
        chat = getattr(update, "effective_chat", None)
        user = getattr(update, "effective_user", None)
        chat_id = getattr(chat, "id", None) if chat is not None else None
        chat_type = getattr(chat, "type", None) if chat is not None else None
        user_id = getattr(user, "id", None) if user is not None else None

        ok = self.settings.is_chat_authorized(chat_id, user_id, chat_type=chat_type)
        if not ok:
            logger.warning(
                "Rejected unauthorized Telegram access (chat_id=%s, chat_type=%s, user_id=%s)",
                chat_id,
                chat_type,
                user_id,
            )
        return ok

    def _user_id(self, update: Update) -> str:
        if update.effective_user:
            return str(update.effective_user.id)
        if update.effective_chat:
            return str(update.effective_chat.id)
        return "0"

    def _chat_id(self, update: Update) -> str:
        if update.effective_chat:
            return str(update.effective_chat.id)
        return self.settings.primary_chat_id

    def _resolve_target_or_active(
        self, update: Update, query: str | None = None
    ) -> SessionRecord | None:
        self.store.refresh_liveness(self.settings.stale_session_seconds)
        if query:
            return self.store.resolve_session(query)
        active_id = self.store.get_active_session(self._user_id(update))
        if active_id:
            sess = self.store.get_session(active_id)
            if sess and sess.is_live:
                return sess
        live = self.store.list_sessions(include_offline=False)
        return live[0] if len(live) == 1 else None

    def _enqueue_to_session(
        self,
        session: SessionRecord,
        content: str,
        *,
        msg_type: str = "text",
        attachments: list[dict[str, Any]] | None = None,
        question_id: str | None = None,
    ) -> str:
        """Enqueue user instruction/reply into SQLite inbox for sub-second MCP wakeup."""
        self.store.enqueue_message(
            session.session_id,
            content,
            msg_type=msg_type,
            attachments=attachments,
            reply_to_question_id=question_id,
        )
        if session.status == "waiting":
            return "queued_waiting"
        if session.status == "running":
            return "queued_busy"
        return "queued_idle"

    # ------------------------------------------------------------------
    # Dashboard & Interactive Directory Browser Rendering
    # ------------------------------------------------------------------

    def _render_sessions_dashboard(self, user_id: str) -> tuple[str, InlineKeyboardMarkup]:
        self.store.refresh_liveness(self.settings.stale_session_seconds)
        all_sessions = self.store.list_sessions(include_offline=True)
        active_id = self.store.get_active_session(user_id)

        live_sessions = [s for s in all_sessions if s.is_live]
        offline_sessions = [s for s in all_sessions if not s.is_live]

        if not all_sessions:
            text = (
                "📭 <b>当前没有在线 MCP 会话</b>\n\n"
                "请在官方客户端（Antigravity App/CLI、Claude Desktop、Claude Code CLI、Codex App/CLI）"
                "中开启会话并输入 <code>/tgbot</code>，即可安全接入此面板。"
            )
            kb = InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton("📖 安全接入指引", callback_data="dash:launch"),
                        InlineKeyboardButton("🔄 刷新", callback_data="dash:refresh"),
                    ]
                ]
            )
            return text, kb

        lines: list[str] = [
            f"🎛️ <b>多会话控制台</b> ({len(live_sessions)} 在线 / {len(offline_sessions)} 离线)\n"
        ]
        keyboard: list[list[InlineKeyboardButton]] = []

        for idx, sess in enumerate(live_sessions, 1):
            st_icon, st_label = STATUS_LABELS.get(sess.status, ("❓", sess.status))
            pinned = " 📌" if sess.session_id == active_id else ""
            pending = self.store.count_pending(sess.session_id)
            queue_str = f" · 📥{pending}" if pending else ""
            proj_name = Path(sess.project_path).name if sess.project_path else "(未指定目录)"

            lines.append(
                f"{idx}. {st_icon} <b>{escape_html(sess.short_name)}</b>{pinned} "
                f"[{client_badge(sess.client_type)}]\n"
                f"   🆔 <code>{escape_html(sess.session_id)}</code> · {st_label}{queue_str}\n"
                f"   📁 <code>{escape_html(proj_name)}</code> · 🕐 {format_time_ago(sess.last_active)}"
            )
            if sess.current_task:
                lines.append(f"   💬 <i>{escape_html(sess.current_task[:80])}</i>")
            lines.append("")

            btn_prefix = (
                "📌 " if sess.session_id == active_id else f"{client_icon(sess.client_type)} "
            )
            keyboard.append(
                [
                    InlineKeyboardButton(
                        f"{btn_prefix}切换到 {sess.short_name}",
                        callback_data=f"pin:{sess.session_id}",
                    ),
                    InlineKeyboardButton(
                        "📊 详情",
                        callback_data=f"info:{sess.session_id}",
                    ),
                ]
            )

        if offline_sessions:
            lines.append(f"⚫ <b>离线会话 ({len(offline_sessions)})</b>:")
            for sess in offline_sessions[:5]:
                lines.append(
                    f"   • <code>{escape_html(sess.short_name)}</code> ({format_time_ago(sess.last_active)})"
                )
            if len(offline_sessions) > 5:
                lines.append(f"   • ... 及其他 {len(offline_sessions) - 5} 个")

        footer_row = [
            InlineKeyboardButton("🔄 刷新", callback_data="dash:refresh"),
            InlineKeyboardButton("📖 接入指引", callback_data="dash:launch"),
        ]
        if offline_sessions:
            footer_row.append(InlineKeyboardButton("🧹 清理离线", callback_data="dash:prune"))
        keyboard.append(footer_row)

        return "\n".join(lines), InlineKeyboardMarkup(keyboard)

    def _render_session_detail(
        self, sess: SessionRecord, user_id: str
    ) -> tuple[str, InlineKeyboardMarkup]:
        st_icon, st_label = STATUS_LABELS.get(sess.status, ("❓", sess.status))
        active_id = self.store.get_active_session(user_id)
        pinned = "（📌 当前锁定）" if sess.session_id == active_id else ""
        pending = self.store.count_pending(sess.session_id)

        lines = [
            f"📊 <b>会话详情</b> {pinned}",
            "━━━━━━━━━━━━━━━━",
            f"🆔 ID: <code>{escape_html(sess.session_id)}</code>",
        ]
        if sess.alias:
            lines.append(f"🏷️ 别名: <code>{escape_html(sess.alias)}</code>")
        lines.extend(
            [
                f"🤖 客户端: {client_badge(sess.client_type)}",
                f"⏱️ 状态: {st_icon} {st_label}",
                f"📁 目录: <code>{escape_html(sess.project_path or '(未设置)')}</code>",
                f"📥 待处理队列: {pending}",
                f"🕐 最后活跃: {format_time_ago(sess.last_active)}",
            ]
        )
        if sess.pid:
            lines.append(f"⚙️ PID: <code>{sess.pid}</code>")
        if sess.current_task:
            lines.append(f"\n📌 <b>当前任务</b>:\n{escape_html(sess.current_task[:200])}")
        if sess.last_summary:
            lines.append(f"\n💬 <b>最近汇报</b>:\n{escape_html(sess.last_summary[:280])}")

        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("📌 锁定此会话", callback_data=f"pin:{sess.session_id}"),
                    InlineKeyboardButton("📂 浏览文件", callback_data=f"lsroot:{sess.session_id}"),
                ],
                [
                    InlineKeyboardButton("⏹️ 发送停止", callback_data=f"stop:{sess.session_id}"),
                    InlineKeyboardButton("🚪 退出等待", callback_data=f"exit:{sess.session_id}"),
                ],
                [
                    InlineKeyboardButton("🧹 清空队列", callback_data=f"clear:{sess.session_id}"),
                    InlineKeyboardButton("🗑️ 关闭移除", callback_data=f"close:{sess.session_id}"),
                ],
                [InlineKeyboardButton("◀️ 返回会话列表", callback_data="dash:refresh")],
            ]
        )
        return "\n".join(lines), kb

    def _render_directory_view(
        self, sess: SessionRecord, subpath: str = "."
    ) -> tuple[str | None, InlineKeyboardMarkup | None, str]:
        """Render safe workspace directory listing with one-tap navigation/preview buttons."""
        if not sess.project_path:
            return None, None, "❌ 当前会话未绑定工作目录。"

        target = resolve_safe_workspace_path(sess.project_path, subpath)
        if not target:
            return None, None, "🚫 安全限制：禁止访问工作目录之外或受保护的敏感路径。"
        if not target.exists() or not target.is_dir():
            return None, None, f"❌ 目录不存在: <code>{escape_html(subpath)}</code>"

        ws_root = Path(sess.project_path).expanduser().resolve()
        rel_display = "." if target == ws_root else str(target.relative_to(ws_root))

        entries = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        visible: list[Path] = []
        for e in entries:
            if e.name in _HIDDEN_LS_NAMES:
                continue
            blocked, _ = is_sensitive_path(e)
            if blocked:
                continue
            visible.append(e)
            if len(visible) >= 40:
                break

        lines = [
            f"📂 <b>[{escape_html(sess.short_name)}]</b> <code>{escape_html(rel_display)}</code>\n"
        ]
        nav_buttons: list[InlineKeyboardButton] = []

        for entry in visible:
            icon = "📁" if entry.is_dir() else "📄"
            lines.append(f"{icon} <code>{escape_html(entry.name)}</code>")
            if len(nav_buttons) < 16:
                entry_rel = str(entry.relative_to(ws_root))
                tok = secrets.token_hex(5)
                act_type = "ls_dir" if entry.is_dir() else "ls_file"
                self.store.create_action(
                    action_id=tok,
                    session_id=sess.session_id,
                    label=entry.name,
                    command=entry_rel,
                    action_type=act_type,
                    ttl_seconds=3600,
                )
                nav_buttons.append(
                    InlineKeyboardButton(
                        f"{icon} {entry.name[:20]}",
                        callback_data=f"nav:{tok}",
                    )
                )

        if len(entries) > len(visible):
            lines.append("\n<i>... 已隐藏忽略项/敏感凭据文件或截断超长列表</i>")

        rows: list[list[InlineKeyboardButton]] = []
        for idx in range(0, len(nav_buttons), 2):
            rows.append(nav_buttons[idx : idx + 2])

        footer: list[InlineKeyboardButton] = []
        if target != ws_root:
            parent_rel = (
                "." if target.parent == ws_root else str(target.parent.relative_to(ws_root))
            )
            ptok = secrets.token_hex(5)
            self.store.create_action(
                action_id=ptok,
                session_id=sess.session_id,
                label="..",
                command=parent_rel,
                action_type="ls_dir",
                ttl_seconds=3600,
            )
            footer.append(InlineKeyboardButton("⬆️ 上级目录", callback_data=f"nav:{ptok}"))
        footer.append(InlineKeyboardButton("📊 会话详情", callback_data=f"info:{sess.session_id}"))
        rows.append(footer)

        return "\n".join(lines), InlineKeyboardMarkup(rows), ""

    @staticmethod
    def _launch_guide_html() -> str:
        return (
            "📖 <b>官方客户端一键接入指南（100% 纯 MCP · 个人私聊专属）</b>\n"
            "支持 Antigravity App/IDE/CLI · Claude Desktop · Claude Code CLI · Codex\n\n"
            "• <b>单次汇报 + 中途拍板（不锁桌面）</b>:\n"
            "  输入 <code>/tgbot once 任务描述</code>\n\n"
            "• <b>连续移动远程交互模式</b>:\n"
            "  输入 <code>/tgbot</code> 或 <code>/tgbot 任务描述</code>\n"
            "  （Codex 用户可使用 <code>/prompts:tgbot</code> 或 <code>$tgbot</code>）\n\n"
            "🛡️ <b>安全提醒</b>：本 Bot 已强制绑定你的个人 Telegram User ID，仅响应 1对1 私聊，"
            "并自动拦截 <code>~/.ssh</code>、<code>.env*</code>、<code>*.pem/*.key</code> 等敏感凭据外发。"
        )

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------

    async def cmd_help(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update):
            return
        help_text = (
            "🤖 <b>Telegram MCP Server — 安全移动交互桥</b>\n"
            "支持 Antigravity App/IDE/CLI · Claude Desktop · Claude Code CLI · Codex\n"
            "🛡️ <i>100% 官方 MCP · 强制个人 User ID 私聊绑定 · 敏感密钥防外泄</i>\n\n"
            "<b>🎛️ 会话控制</b>\n"
            "• /sessions (/s) — 交互式多会话面板（切换/详情/浏览文件）\n"
            "• /use &lt;id|别名|off&gt; — 锁定/取消锁定当前对话会话\n"
            "• /to &lt;id|别名&gt; [消息] — 向指定会话发送指令并锁定\n"
            "• /status [id] — 查看会话状态、队列与最近摘要\n"
            "• /rename [id] &lt;别名&gt; — 设置简短会话别名\n"
            "• /stop [id] — 向会话发送停止信号\n"
            "• /exit [id] — 结束远程等待并释放桌面端\n"
            "• /clear [id] — 清空未读排队消息\n"
            "• /close &lt;id&gt; — 关闭并移除会话\n\n"
            "<b>📁 工作区文件（受沙箱与密钥黑名单保护）</b>\n"
            "• /ls [id] [子目录] — 可点击浏览项目目录\n"
            "• /file [id] &lt;路径&gt; [download] — 预览或下载工作区文件\n\n"
            "<b>💡 移动交互技巧</b>\n"
            "• <b>左滑回复</b>任意文本、图片、代码或文档消息 → 100% 精准回到对应会话与问题\n"
            "• <b>直接发文字 / 多张截图 / 文档</b> → 自动合并送达当前活跃会话"
        )
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("🎛️ 会话面板", callback_data="dash:refresh"),
                    InlineKeyboardButton("📖 接入指引", callback_data="dash:launch"),
                ]
            ]
        )
        await update.message.reply_text(help_text, parse_mode=ParseMode.HTML, reply_markup=kb)

    async def cmd_launch(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update):
            return
        await update.message.reply_text(self._launch_guide_html(), parse_mode=ParseMode.HTML)

    async def cmd_sessions(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update):
            return
        text, kb = self._render_sessions_dashboard(self._user_id(update))
        await update.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)

    async def cmd_status(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update):
            return
        query = context.args[0] if context.args else None
        sess = self._resolve_target_or_active(update, query)
        if not sess:
            await update.message.reply_text(
                "❌ 未找到指定或活跃会话。使用 /sessions 查看全部会话。"
            )
            return
        text, kb = self._render_session_detail(sess, self._user_id(update))
        await update.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)

    async def cmd_use(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update):
            return
        uid = self._user_id(update)
        if not context.args:
            active_id = self.store.get_active_session(uid)
            if active_id:
                sess = self.store.get_session(active_id)
                label = sess.display_name if sess else active_id
                await update.message.reply_text(
                    f"📌 当前锁定会话: <code>{escape_html(label)}</code>\n"
                    f"使用 <code>/use off</code> 取消锁定，或 /sessions 切换。",
                    parse_mode=ParseMode.HTML,
                )
            else:
                text, kb = self._render_sessions_dashboard(uid)
                await update.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
            return

        arg = context.args[0].strip()
        if arg.lower() in {"off", "clear", "none", "cancel"}:
            self.store.set_active_session(uid, None)
            await update.message.reply_text("✅ 已取消会话锁定，后续消息将按智能路由发送。")
            return

        self.store.refresh_liveness(self.settings.stale_session_seconds)
        sess = self.store.resolve_session(arg)
        if not sess:
            await update.message.reply_text(
                f"❌ 未找到会话 <code>{escape_html(arg)}</code>，请使用 /sessions 查看。",
                parse_mode=ParseMode.HTML,
            )
            return
        self.store.set_active_session(uid, sess.session_id)
        await update.message.reply_text(
            f"📌 已切换到会话: <b>{escape_html(sess.display_name)}</b>\n"
            f"🤖 {client_badge(sess.client_type)}\n"
            f"📁 <code>{escape_html(sess.project_path or '(未设置)')}</code>\n\n"
            f"现在直接发送消息、截图相册或文件都会自动发往此会话。",
            parse_mode=ParseMode.HTML,
        )

    async def cmd_to(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update):
            return
        if not context.args:
            await update.message.reply_text("用法: /to <session_id|别名> [消息]")
            return

        uid = self._user_id(update)
        target_query = context.args[0]
        self.store.refresh_liveness(self.settings.stale_session_seconds)
        sess = self.store.resolve_session(target_query)
        if not sess:
            await update.message.reply_text(
                f"❌ 未找到会话 <code>{escape_html(target_query)}</code>",
                parse_mode=ParseMode.HTML,
            )
            return

        self.store.set_active_session(uid, sess.session_id)
        if len(context.args) == 1:
            await update.message.reply_text(
                f"📌 已切换到会话 <b>{escape_html(sess.display_name)}</b>",
                parse_mode=ParseMode.HTML,
            )
            return

        message = " ".join(context.args[1:])
        mode = self._enqueue_to_session(sess, message)
        note = (
            "⚡ 会话正在等待，将在 1 秒内立即响应"
            if mode == "queued_waiting"
            else "📥 已存入收件箱（会话进入等待或检查收件箱时立即读取）"
        )
        await update.message.reply_text(
            f"✅ 已发送到 <b>{escape_html(sess.short_name)}</b>\n"
            f"💬 {escape_html(message[:300])}\n"
            f"<i>{note}</i>",
            parse_mode=ParseMode.HTML,
        )

    async def cmd_rename(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update):
            return
        if not context.args:
            await update.message.reply_text("用法: /rename [session_id] <新别名>")
            return

        if len(context.args) == 1:
            sess = self._resolve_target_or_active(update)
            new_alias = context.args[0]
        else:
            sess = self.store.resolve_session(context.args[0])
            new_alias = context.args[1]

        if not sess:
            await update.message.reply_text("❌ 未找到目标会话。")
            return

        ok, msg = self.store.set_alias(sess.session_id, new_alias)
        if ok:
            await update.message.reply_text(
                f"🏷️ 已将 <code>{escape_html(sess.session_id)}</code> 重命名为 <b>{escape_html(msg)}</b>",
                parse_mode=ParseMode.HTML,
            )
        else:
            await update.message.reply_text(
                f"❌ 重命名失败: {escape_html(msg)}", parse_mode=ParseMode.HTML
            )

    async def cmd_stop(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update):
            return
        query = context.args[0] if context.args else None
        sess = self._resolve_target_or_active(update, query)
        if not sess:
            await update.message.reply_text("❌ 未找到目标会话。用法: /stop [session_id]")
            return

        self.store.enqueue_message(
            sess.session_id,
            "请立即停止当前任务并向我汇报当前状态。",
            msg_type="system",
        )
        hint = (
            "（会话正在等待，将立即响应）"
            if sess.status == "waiting"
            else "（已排队，AI 下次检查收件箱或等待时生效）"
        )
        await update.message.reply_text(
            f"⏹️ 已向 <b>{escape_html(sess.short_name)}</b> 投递停止指令{hint}。",
            parse_mode=ParseMode.HTML,
        )

    async def cmd_clear(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update):
            return
        query = context.args[0] if context.args else None
        sess = self._resolve_target_or_active(update, query)
        if not sess:
            await update.message.reply_text("❌ 未找到目标会话。用法: /clear [session_id]")
            return
        cleared = self.store.clear_inbox(sess.session_id)
        await update.message.reply_text(
            f"🧹 已清空 <b>{escape_html(sess.short_name)}</b> 的 {cleared} 条未读排队消息。",
            parse_mode=ParseMode.HTML,
        )

    async def cmd_exit(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Gracefully exit unattended remote-control wait mode without removing the session."""
        if not self._is_authorized(update):
            return
        query = context.args[0] if context.args else None
        sess = self._resolve_target_or_active(update, query)
        if not sess:
            await update.message.reply_text("❌ 未找到目标会话。用法: /exit [session_id]")
            return

        self.store.enqueue_message(sess.session_id, "exit", msg_type="system")
        await update.message.reply_text(
            f"🚪 已向 <b>{escape_html(sess.short_name)}</b> 发送退出远程等待指令，桌面端将在 1 秒内释放。",
            parse_mode=ParseMode.HTML,
        )

    async def cmd_close(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update):
            return
        if not context.args:
            await update.message.reply_text("用法: /close <session_id|别名>")
            return
        sess = self.store.resolve_session(context.args[0])
        if not sess:
            await update.message.reply_text(
                f"❌ 未找到会话 <code>{escape_html(context.args[0])}</code>",
                parse_mode=ParseMode.HTML,
            )
            return

        if sess.is_live:
            self.store.enqueue_message(sess.session_id, "exit", msg_type="system")
            self.store.mark_offline(sess.session_id)
            await update.message.reply_text(
                f"🗑️ 已向 <code>{escape_html(sess.display_name)}</code> 发送退出信号并标记离线。",
                parse_mode=ParseMode.HTML,
            )
        else:
            self.store.delete_session(sess.session_id)
            await update.message.reply_text(
                f"🗑️ 已移除离线会话 <code>{escape_html(sess.display_name)}</code>",
                parse_mode=ParseMode.HTML,
            )

    async def cmd_cancel(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update):
            return
        self.store.set_pending_message(self._user_id(update), None)
        await update.message.reply_text("✅ 已取消当前待选操作。")

    async def cmd_ls(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update):
            return
        args = context.args or []
        sess: SessionRecord | None = None
        subpath = "."

        if len(args) == 0:
            sess = self._resolve_target_or_active(update)
        elif len(args) == 1:
            candidate = self.store.resolve_session(args[0])
            if candidate:
                sess = candidate
            else:
                sess = self._resolve_target_or_active(update)
                subpath = args[0]
        else:
            sess = self.store.resolve_session(args[0])
            subpath = args[1]

        if not sess or not sess.project_path:
            await update.message.reply_text(
                "❌ 未找到会话或会话未设置工作目录。用法: /ls [session_id] [目录]"
            )
            return

        text, kb, err = self._render_directory_view(sess, subpath)
        if err or text is None:
            await update.message.reply_text(err, parse_mode=ParseMode.HTML)
            return
        await update.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)

    async def _send_workspace_file_to_message(
        self, message_obj: Any, sess: SessionRecord, rel_path: str, *, download_mode: bool = False
    ) -> None:
        full_path, err = validate_outbound_file_path(
            rel_path,
            workspace_path=sess.project_path,
            require_within_workspace=True,
        )
        if err or full_path is None:
            await message_obj.reply_text(f"🚫 {escape_html(err)}", parse_mode=ParseMode.HTML)
            return

        size_bytes = full_path.stat().st_size
        if download_mode or size_bytes > 3600:
            try:
                with open(full_path, "rb") as fh:
                    await message_obj.reply_document(
                        document=fh,
                        filename=full_path.name,
                        caption=f"📄 [{sess.short_name}] {rel_path} ({format_file_size(size_bytes)})",
                    )
            except Exception as exc:
                await message_obj.reply_text(
                    f"❌ 发送文件失败: {escape_html(safe_error_message(exc, self.settings.bot_token))}"
                )
            return

        try:
            content = full_path.read_text(encoding="utf-8")
            msg = (
                f"📄 <b>[{escape_html(sess.short_name)}]</b> <code>{escape_html(rel_path)}</code>\n"
                f"<pre><code>{escape_html(content)}</code></pre>"
            )
            await message_obj.reply_text(msg, parse_mode=ParseMode.HTML)
        except UnicodeDecodeError:
            with open(full_path, "rb") as fh:
                await message_obj.reply_document(
                    document=fh,
                    filename=full_path.name,
                    caption=f"📄 [{sess.short_name}] {rel_path} ({format_file_size(size_bytes)})",
                )

    async def cmd_file(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update):
            return
        args = context.args or []
        if not args:
            await update.message.reply_text(
                "用法:\n"
                "• <code>/file &lt;相对路径&gt; [download]</code>（使用当前锁定会话）\n"
                "• <code>/file &lt;session_id&gt; &lt;相对路径&gt; [download]</code>",
                parse_mode=ParseMode.HTML,
            )
            return

        download_mode = args[-1].lower() == "download"
        core_args = args[:-1] if download_mode else args

        sess: SessionRecord | None = None
        rel_path = ""
        if len(core_args) == 1:
            sess = self._resolve_target_or_active(update)
            rel_path = core_args[0]
        elif len(core_args) >= 2:
            sess = self.store.resolve_session(core_args[0])
            rel_path = core_args[1]
        else:
            await update.message.reply_text("❌ 请提供文件路径。")
            return

        if not sess or not sess.project_path:
            await update.message.reply_text("❌ 未找到会话或会话未设置工作目录。")
            return

        await self._send_workspace_file_to_message(
            update.message, sess, rel_path, download_mode=download_mode
        )

    # ------------------------------------------------------------------
    # Message, Photo/Album & Document Handlers (Precision Routing)
    # ------------------------------------------------------------------

    async def handle_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update) or not update.message:
            return
        text = (update.message.text or "").strip()
        if not text:
            return
        await self._route_user_payload(update, content=text, msg_type="text")

    async def handle_photo(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update) or not update.message or not update.message.photo:
            return
        photo = update.message.photo[-1]
        caption = (update.message.caption or "").strip()
        uploads_dir = ensure_private_dir(get_uploads_dir())
        local_path = uploads_dir / f"photo_{int(time.time())}_{photo.file_unique_id}.jpg"
        try:
            tg_file = await context.bot.get_file(photo.file_id)
            await tg_file.download_to_drive(str(local_path))
            ensure_private_file(local_path)
        except Exception as exc:
            await update.message.reply_text(
                f"❌ 下载图片失败: {escape_html(safe_error_message(exc, self.settings.bot_token))}"
            )
            return

        att = {"type": "photo", "path": str(local_path), "caption": caption}
        mg_id = getattr(update.message, "media_group_id", None)
        if mg_id and self.media_group_window > 0:
            await self._buffer_media_group_item(update, str(mg_id), caption, att)
            return

        label = caption or "用户发送了一张图片，请结合上下文查看。"
        content = f"[图片附件] {label}\n本地路径: {local_path}"
        await self._route_user_payload(update, content=content, msg_type="photo", attachments=[att])

    async def handle_document(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update) or not update.message or not update.message.document:
            return
        doc = update.message.document
        caption = (update.message.caption or "").strip()
        uploads_dir = ensure_private_dir(get_uploads_dir())
        safe_name = Path(doc.file_name or f"doc_{doc.file_unique_id}").name
        local_path = uploads_dir / f"{int(time.time())}_{safe_name}"
        try:
            tg_file = await context.bot.get_file(doc.file_id)
            await tg_file.download_to_drive(str(local_path))
            ensure_private_file(local_path)
        except Exception as exc:
            await update.message.reply_text(
                f"❌ 下载文件失败: {escape_html(safe_error_message(exc, self.settings.bot_token))}"
            )
            return

        att = {"type": "document", "path": str(local_path), "filename": safe_name}
        mg_id = getattr(update.message, "media_group_id", None)
        if mg_id and self.media_group_window > 0:
            await self._buffer_media_group_item(update, str(mg_id), caption, att)
            return

        label = caption or f"用户发送了文件 {safe_name}"
        content = f"[文件附件: {safe_name}] {label}\n本地路径: {local_path}"
        await self._route_user_payload(update, content=content, msg_type="file", attachments=[att])

    async def _buffer_media_group_item(
        self,
        update: Update,
        media_group_id: str,
        caption: str,
        attachment: dict[str, Any],
    ) -> None:
        """Aggregate multi-photo / multi-document albums sent together on mobile into ONE message."""
        key = f"{self._chat_id(update)}:{media_group_id}"
        buf = self._media_buffers.get(key)
        if buf is None:
            buf = {
                "update": update,
                "captions": [],
                "attachments": [],
            }
            self._media_buffers[key] = buf

        if caption and caption not in buf["captions"]:
            buf["captions"].append(caption)
        buf["attachments"].append(attachment)

        old_task = self._media_tasks.get(key)
        if old_task and not old_task.done():
            old_task.cancel()

        async def _flush() -> None:
            await asyncio.sleep(self.media_group_window)
            entry = self._media_buffers.pop(key, None)
            self._media_tasks.pop(key, None)
            if not entry:
                return
            atts: list[dict[str, Any]] = entry["attachments"]
            caps: list[str] = entry["captions"]
            cap_text = " ".join(caps) if caps else f"用户发送了 {len(atts)} 个附件，请一并查看。"
            paths_text = "\n".join(f"- {a['path']}" for a in atts)
            merged_content = f"[多附件组 ({len(atts)} 项)] {cap_text}\n本地路径:\n{paths_text}"
            await self._route_user_payload(
                entry["update"],
                content=merged_content,
                msg_type="media_group",
                attachments=atts,
            )

        self._media_tasks[key] = asyncio.create_task(_flush())

    async def _route_user_payload(
        self,
        update: Update,
        *,
        content: str,
        msg_type: str = "text",
        attachments: list[dict[str, Any]] | None = None,
    ) -> None:
        uid = self._user_id(update)
        chat_id = self._chat_id(update)
        self.store.refresh_liveness(self.settings.stale_session_seconds)

        # Priority 1: Swipe-reply to any bot message (text, photo, album, or document!)
        if update.message and update.message.reply_to_message:
            replied_mid = update.message.reply_to_message.message_id
            route = self.store.lookup_message_route(replied_mid, chat_id)
            if route:
                sess = self.store.get_session(route.session_id)
                if sess and sess.is_live:
                    mode = self._enqueue_to_session(
                        sess,
                        content,
                        msg_type=msg_type,
                        attachments=attachments,
                        question_id=route.question_id,
                    )
                    try:
                        await update.message.set_reaction("👍")
                    except Exception:
                        pass
                    if mode != "queued_waiting":
                        state_hint = (
                            "当前执行中" if mode == "queued_busy" else "当前空闲未在阻塞等待"
                        )
                        await update.message.reply_text(
                            f"📥 已回复给 <b>{escape_html(sess.short_name)}</b>（{state_hint}，已存入收件箱）",
                            parse_mode=ParseMode.HTML,
                        )
                    return

        # Priority 2: Pinned active session
        active_id = self.store.get_active_session(uid)
        if active_id:
            sess = self.store.get_session(active_id)
            if sess and sess.is_live:
                mode = self._enqueue_to_session(
                    sess, content, msg_type=msg_type, attachments=attachments
                )
                await self._ack_delivery(update, sess, mode)
                return
            self.store.set_active_session(uid, None)

        # Priority 3: Single waiting session or single live session
        live = self.store.list_sessions(include_offline=False)
        if not live:
            kb = InlineKeyboardMarkup(
                [[InlineKeyboardButton("📖 查看安全接入指引", callback_data="dash:launch")]]
            )
            await update.message.reply_text(
                "📭 当前没有在线会话。\n请在 Antigravity / Claude Code / Codex 官方客户端中启动会话后再发指令。",
                reply_markup=kb,
            )
            return

        waiting = [s for s in live if s.status == "waiting"]
        if len(waiting) == 1:
            mode = self._enqueue_to_session(
                waiting[0], content, msg_type=msg_type, attachments=attachments
            )
            await self._ack_delivery(update, waiting[0], mode)
            return

        if len(live) == 1:
            mode = self._enqueue_to_session(
                live[0], content, msg_type=msg_type, attachments=attachments
            )
            await self._ack_delivery(update, live[0], mode)
            return

        # Priority 4: Multiple live sessions -> append to pending queue & show picker
        queued_total = self.store.append_pending_message(
            uid, {"content": content, "msg_type": msg_type, "attachments": attachments or []}
        )
        keyboard: list[list[InlineKeyboardButton]] = []
        for sess in live:
            st_icon, _ = STATUS_LABELS.get(sess.status, ("❓", ""))
            keyboard.append(
                [
                    InlineKeyboardButton(
                        f"{st_icon} {client_icon(sess.client_type)} {sess.short_name}",
                        callback_data=f"send:{sess.session_id}",
                    ),
                    InlineKeyboardButton(
                        "📌 发送并锁定",
                        callback_data=f"sendpin:{sess.session_id}",
                    ),
                ]
            )
        keyboard.append([InlineKeyboardButton("❌ 取消", callback_data="send:cancel")])
        preview = content[:120] + ("..." if len(content) > 120 else "")
        count_badge = f"（共 {queued_total} 条待发）" if queued_total > 1 else ""
        await update.message.reply_text(
            f"📨 <b>请选择目标会话{count_badge}</b>\n\n💬 {escape_html(preview)}",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(keyboard),
        )

    async def _ack_delivery(self, update: Update, sess: SessionRecord, mode: str) -> None:
        if mode == "queued_waiting":
            try:
                await update.message.set_reaction("👍")
                return
            except Exception:
                pass
        if mode == "queued_waiting":
            note = "⚡ 已送达"
        elif mode == "queued_busy":
            note = "📥 已加入执行队列"
        else:
            note = "📥 已存入收件箱（会话当前未阻塞等待）"
        await update.message.reply_text(
            f"{note} → <b>{escape_html(sess.short_name)}</b>",
            parse_mode=ParseMode.HTML,
        )

    # ------------------------------------------------------------------
    # Callback Query Handler
    # ------------------------------------------------------------------

    async def handle_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update) or not update.callback_query:
            return
        query = update.callback_query
        uid = self._user_id(update)
        data = query.data or ""

        if data.startswith("act:") or data.startswith("exec:"):
            action_id = data.split(":", 1)[1]
            await self._handle_action_button(query, action_id)
            return

        if data.startswith("mopt:"):
            parts = data.split(":")
            if len(parts) == 3 and parts[2].isdigit():
                await self._handle_poll_toggle(query, parts[1], int(parts[2]))
            else:
                await query.answer("无效选项", show_alert=True)
            return

        if data.startswith("msub:"):
            qid = data.split(":", 1)[1]
            await self._handle_poll_submit(query, qid)
            return

        if data.startswith("nav:"):
            tok = data.split(":", 1)[1]
            await self._handle_directory_nav(query, tok)
            return

        await query.answer()

        if data == "dash:refresh":
            text, kb = self._render_sessions_dashboard(uid)
            try:
                await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
            except Exception:
                pass
            return

        if data == "dash:launch":
            kb = InlineKeyboardMarkup(
                [[InlineKeyboardButton("◀️ 返回会话列表", callback_data="dash:refresh")]]
            )
            await query.edit_message_text(
                self._launch_guide_html(), parse_mode=ParseMode.HTML, reply_markup=kb
            )
            return

        if data == "dash:prune":
            removed = self.store.prune_offline()
            text, kb = self._render_sessions_dashboard(uid)
            await query.edit_message_text(
                f"🧹 已清理 {removed} 个离线会话\n\n{text}",
                parse_mode=ParseMode.HTML,
                reply_markup=kb,
            )
            return

        if data.startswith("lsroot:"):
            sid = data.split(":", 1)[1]
            sess = self.store.get_session(sid)
            if not sess:
                await query.edit_message_text("❌ 会话已不存在。")
                return
            text, kb, err = self._render_directory_view(sess, ".")
            if err or text is None:
                await query.edit_message_text(err, parse_mode=ParseMode.HTML)
                return
            await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
            return

        if data.startswith("pin:"):
            sid = data.split(":", 1)[1]
            sess = self.store.get_session(sid)
            if not sess:
                await query.edit_message_text("❌ 会话已不存在。")
                return
            self.store.set_active_session(uid, sid)
            text, kb = self._render_sessions_dashboard(uid)
            try:
                await query.edit_message_text(
                    f"📌 已锁定会话 <b>{escape_html(sess.short_name)}</b>\n\n{text}",
                    parse_mode=ParseMode.HTML,
                    reply_markup=kb,
                )
            except Exception:
                pass
            return

        if data.startswith("info:"):
            sid = data.split(":", 1)[1]
            sess = self.store.get_session(sid)
            if not sess:
                await query.edit_message_text("❌ 会话已不存在。")
                return
            text, kb = self._render_session_detail(sess, uid)
            await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
            return

        if data.startswith("stop:"):
            sid = data.split(":", 1)[1]
            self.store.enqueue_message(
                sid, "请立即停止当前任务并向我汇报当前状态。", msg_type="system"
            )
            await query.edit_message_text(
                f"⏹️ 已向 <code>{escape_html(sid)}</code> 投递停止指令。",
                parse_mode=ParseMode.HTML,
            )
            return

        if data.startswith("exit:"):
            sid = data.split(":", 1)[1]
            self.store.enqueue_message(sid, EXIT_SENTINEL, msg_type="system")
            await query.edit_message_text(
                f"🚪 已结束 <code>{escape_html(sid)}</code> 的远程等待模式。",
                parse_mode=ParseMode.HTML,
            )
            return

        if data.startswith("clear:"):
            sid = data.split(":", 1)[1]
            cleared = self.store.clear_inbox(sid)
            await query.edit_message_text(
                f"🧹 已清空 <code>{escape_html(sid)}</code> 的 {cleared} 条排队消息。",
                parse_mode=ParseMode.HTML,
            )
            return

        if data.startswith("close:"):
            sid = data.split(":", 1)[1]
            sess = self.store.get_session(sid)
            if sess and sess.is_live:
                self.store.enqueue_message(sid, "exit", msg_type="system")
                self.store.mark_offline(sid)
                note = f"🗑️ 已向 <code>{escape_html(sid)}</code> 发送退出信号并标记离线"
            else:
                self.store.delete_session(sid)
                note = f"🗑️ 已移除会话 <code>{escape_html(sid)}</code>"
            text, kb = self._render_sessions_dashboard(uid)
            await query.edit_message_text(
                f"{note}\n\n{text}",
                parse_mode=ParseMode.HTML,
                reply_markup=kb,
            )
            return

        if data == "send:cancel":
            self.store.set_pending_message(uid, None)
            await query.edit_message_text("❌ 已取消发送。")
            return

        if data.startswith("send:") or data.startswith("sendpin:"):
            pin_after = data.startswith("sendpin:")
            sid = data.split(":", 1)[1]
            sess = self.store.get_session(sid)
            if not sess or not sess.is_live:
                await query.edit_message_text("❌ 目标会话已离线或不存在。")
                return

            pending_items = self.store.pop_pending_messages(uid)
            if not pending_items:
                await query.edit_message_text("❌ 待发送消息已过期，请重新发送。")
                return

            if pin_after:
                self.store.set_active_session(uid, sid)
            for item in pending_items:
                self._enqueue_to_session(
                    sess,
                    item["content"],
                    msg_type=item.get("msg_type", "text"),
                    attachments=item.get("attachments"),
                )
            pin_note = "\n📌 已锁定此会话" if pin_after else ""
            summary_preview = "\n".join(p["content"][:150] for p in pending_items[:3])
            await query.edit_message_text(
                f"✅ 已送达 {len(pending_items)} 条消息 → <b>{escape_html(sess.short_name)}</b>{pin_note}\n\n"
                f"💬 {escape_html(summary_preview[:300])}",
                parse_mode=ParseMode.HTML,
            )

    async def _handle_directory_nav(self, query: Any, token: str) -> None:
        action, err = self.store.consume_action(token)
        if err or action is None:
            await query.answer("目录链接已过期，请重新执行 /ls", show_alert=True)
            return
        sess = self.store.get_session(action.session_id)
        if not sess:
            await query.answer("会话已不存在", show_alert=True)
            return
        await query.answer()

        if action.action_type == "ls_dir":
            text, kb, dir_err = self._render_directory_view(sess, action.command)
            if dir_err or text is None:
                await query.edit_message_text(dir_err, parse_mode=ParseMode.HTML)
                return
            await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
            return

        if action.action_type == "ls_file" and query.message:
            await self._send_workspace_file_to_message(query.message, sess, action.command)

    async def _handle_poll_toggle(self, query: Any, question_id: str, index: int) -> None:
        state, err = self.store.toggle_poll_option(question_id, index)
        if err == "already_submitted":
            await query.answer("该多选题已提交过", show_alert=False)
            return
        if err or state is None:
            await query.answer("此问题已过期", show_alert=True)
            return

        await query.answer()
        kb_dict = build_multiselect_keyboard(
            question_id,
            state["options"],
            state["selected"],
            extra_url_buttons=state.get("extra_buttons") or None,
        )
        try:
            await query.edit_message_reply_markup(reply_markup=kb_dict)
        except Exception:
            pass

    async def _handle_poll_submit(self, query: Any, question_id: str) -> None:
        res, err = self.store.submit_poll(question_id)
        if err == "empty_selection":
            await query.answer("请至少勾选一项，或直接打字回复", show_alert=True)
            return
        if err == "already_submitted":
            await query.answer("该多选题已提交过", show_alert=False)
            return
        if err or res is None:
            await query.answer("此问题已过期", show_alert=True)
            return

        sess = self.store.get_session(res["session_id"])
        if not sess or not sess.is_live:
            await query.answer("目标会话已离线", show_alert=True)
            return

        chosen: list[dict[str, str]] = res["chosen"]
        values = [c.get("value") or c.get("text") or "" for c in chosen]
        labels = [c.get("text") or c.get("label") or "" for c in chosen]
        await query.answer(f"已提交 {len(chosen)} 项选择")

        self._enqueue_to_session(
            sess,
            ", ".join(values),
            msg_type="choice",
            question_id=question_id,
        )

        preserved_html = self._get_message_html(query.message)
        url_rows = _extract_preserved_url_rows(query.message)
        preserved_kb = InlineKeyboardMarkup(url_rows) if url_rows else None
        suffix = (
            f"\n\n━━━━━━━━━━━━\n"
            f"✅ <b>已多选提交</b>: {escape_html(', '.join(labels))}\n"
            f"📤 已回传至 <code>{escape_html(sess.short_name)}</code>"
        )
        await self._edit_query_message_preserving_html(query, preserved_html + suffix, preserved_kb)

    @staticmethod
    def _get_message_html(message: Any) -> str:
        """Preserve original HTML formatting (`<b>`, `<code>`, `<a href>`, `<blockquote expandable>`)."""
        if message is None:
            return ""
        html_body = getattr(message, "text_html", None) or getattr(message, "caption_html", None)
        if html_body:
            return str(html_body)[:3300]
        plain = getattr(message, "text", None) or getattr(message, "caption", None) or ""
        return escape_html(str(plain)[:3300])

    @staticmethod
    async def _edit_query_message_preserving_html(
        query: Any, new_html: str, reply_markup: InlineKeyboardMarkup | None = None
    ) -> None:
        try:
            await query.edit_message_text(
                new_html, parse_mode=ParseMode.HTML, reply_markup=reply_markup
            )
        except Exception:
            try:
                plain_fallback = getattr(query.message, "text", "") or ""
                await query.edit_message_text(
                    escape_html(plain_fallback[:3000]),
                    parse_mode=ParseMode.HTML,
                    reply_markup=reply_markup,
                )
            except Exception:
                pass

    async def _handle_action_button(self, query: Any, action_id: str) -> None:
        action, err = self.store.consume_action(action_id)
        if err == "not_found":
            await query.answer("操作不存在或已清理", show_alert=True)
            return
        if err == "expired":
            await query.answer("此操作按钮已过期", show_alert=True)
            return
        if err == "already_executed":
            await query.answer("该按钮已执行过", show_alert=False)
            return
        assert action is not None
        await query.answer(f"已选择: {action.label[:40]}")

        sess = self.store.get_session(action.session_id)
        if not sess or not sess.is_live:
            await query.edit_message_text(
                f"❌ 目标会话 <code>{escape_html(action.session_id)}</code> 已离线。",
                parse_mode=ParseMode.HTML,
            )
            return

        mode = self._enqueue_to_session(
            sess,
            action.command,
            msg_type=action.action_type,
            question_id=action.question_id,
        )

        preserved_html = self._get_message_html(query.message)
        url_rows = _extract_preserved_url_rows(query.message)
        preserved_kb = InlineKeyboardMarkup(url_rows) if url_rows else None

        delivery_note = (
            f"📤 已即时回传至 <code>{escape_html(sess.short_name)}</code>"
            if mode == "queued_waiting"
            else f"📥 已存入 <code>{escape_html(sess.short_name)}</code> 收件箱（会话当前未阻塞等待）"
        )
        suffix = (
            f"\n\n━━━━━━━━━━━━\n"
            f"✅ <b>已选择</b>: {escape_html(action.label)}\n"
            f"{delivery_note}"
        )
        try:
            await query.edit_message_text(
                preserved_html + suffix,
                parse_mode=ParseMode.HTML,
                reply_markup=preserved_kb,
            )
        except Exception:
            await query.edit_message_text(
                f"✅ 已选择: {escape_html(action.label)} → <code>{escape_html(sess.short_name)}</code>",
                parse_mode=ParseMode.HTML,
                reply_markup=preserved_kb,
            )

    # ------------------------------------------------------------------
    # Application Builder & Resilient Polling
    # ------------------------------------------------------------------

    async def _on_bot_error(self, update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
        err = getattr(context, "error", None)
        if err is not None:
            logger.warning(
                "Telegram Bot polling error: %s",
                safe_error_message(err, self.settings.bot_token),
            )

    def build_application(self) -> Application:
        builder = Application.builder().token(self.settings.bot_token)
        if self.settings.proxy_url:
            builder = builder.proxy(self.settings.proxy_url).get_updates_proxy(
                self.settings.proxy_url
            )
        app = builder.build()

        app.add_handler(CommandHandler("start", self.cmd_help))
        app.add_handler(CommandHandler("help", self.cmd_help))
        app.add_handler(CommandHandler("launch", self.cmd_launch))
        app.add_handler(CommandHandler(["sessions", "session", "s"], self.cmd_sessions))
        app.add_handler(CommandHandler("status", self.cmd_status))
        app.add_handler(CommandHandler(["use", "switch", "keep"], self.cmd_use))
        app.add_handler(CommandHandler("to", self.cmd_to))
        app.add_handler(CommandHandler("cancel", self.cmd_cancel))
        app.add_handler(CommandHandler("rename", self.cmd_rename))
        app.add_handler(CommandHandler("stop", self.cmd_stop))
        app.add_handler(CommandHandler("exit", self.cmd_exit))
        app.add_handler(CommandHandler("clear", self.cmd_clear))
        app.add_handler(CommandHandler(["close", "delete"], self.cmd_close))
        app.add_handler(CommandHandler("ls", self.cmd_ls))
        app.add_handler(CommandHandler("file", self.cmd_file))

        app.add_handler(CallbackQueryHandler(self.handle_callback))
        app.add_handler(MessageHandler(filters.PHOTO, self.handle_photo))
        app.add_handler(MessageHandler(filters.Document.ALL, self.handle_document))
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self.handle_text))
        app.add_error_handler(self._on_bot_error)

        return app

    async def register_bot_commands(self, app: Application) -> None:
        commands = [
            BotCommand("sessions", "查看并切换活跃会话面板"),
            BotCommand("use", "锁定/切换当前对话会话"),
            BotCommand("to", "向指定会话发送指令"),
            BotCommand("status", "查看会话详情与队列状态"),
            BotCommand("exit", "退出远程等待模式并释放桌面端"),
            BotCommand("stop", "向会话发送停止指令"),
            BotCommand("clear", "清空会话未读队列"),
            BotCommand("rename", "给会话起个简短别名"),
            BotCommand("close", "关闭并移除会话"),
            BotCommand("ls", "可点击浏览当前工作目录"),
            BotCommand("file", "预览或下载工作区文件"),
            BotCommand("help", "查看使用帮助"),
        ]
        try:
            await app.bot.set_my_commands(commands)
        except Exception as exc:
            logger.debug(
                "Failed to register Telegram command menu: %s",
                safe_error_message(exc, self.settings.bot_token),
            )

    async def run_polling(self, stop_event: Any = None) -> None:
        """Start Telegram Bot polling with graceful failover conflict recovery."""
        app = self.build_application()
        async with app:
            await app.initialize()
            await self.register_bot_commands(app)
            await app.start()
            await app.updater.start_polling(
                drop_pending_updates=False,
                bootstrap_retries=3,
            )
            logger.info("Telegram Bot polling started")
            try:
                if stop_event is not None:
                    await stop_event.wait()
                else:
                    while True:
                        await asyncio.sleep(1.0)
            finally:
                logger.info("Stopping Telegram Bot polling...")
                for task in list(self._media_tasks.values()):
                    task.cancel()
                self._media_tasks.clear()
                self._media_buffers.clear()
                try:
                    await app.updater.stop()
                except Exception:
                    pass
                try:
                    await app.stop()
                except Exception:
                    pass
