"""Telegram Bot Mobile Control Center for Telegram MCP Server v2 (100% Pure MCP).

Routes user instructions, replies, approvals, screenshots, and files between
your phone and official Antigravity / Claude Code / Codex sessions connected via MCP.
"""

from __future__ import annotations

import logging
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
from .storage import SessionRecord, StateStore
from .telegram_api import TelegramClient, client_badge, client_icon, escape_html

logger = logging.getLogger(__name__)

STATUS_LABELS: dict[str, tuple[str, str]] = {
    "waiting": ("⏸️", "等待回复"),
    "running": ("▶️", "运行中"),
    "idle": ("💤", "空闲"),
    "error": ("⚠️", "出错"),
    "offline": ("⚫", "已离线"),
}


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
    """Resolve `relative_path` safely inside `project_path`, preventing traversal."""
    if not project_path:
        return None
    try:
        root = Path(project_path).expanduser().resolve()
        candidate = (root / relative_path).resolve()
        if candidate == root or candidate.is_relative_to(root):
            return candidate
    except Exception:
        return None
    return None


class TelegramBotHub:
    """Stateful Telegram Bot controller backed by shared SQLite WAL StateStore."""

    def __init__(
        self,
        settings: Settings,
        store: StateStore,
        api: TelegramClient | None = None,
    ):
        self.settings = settings
        self.store = store
        self.api = api or TelegramClient(settings.bot_token, store=store)

    # ------------------------------------------------------------------
    # Authorization & Helpers
    # ------------------------------------------------------------------

    def _is_authorized(self, update: Update) -> bool:
        chat_id = update.effective_chat.id if update.effective_chat else None
        user_id = update.effective_user.id if update.effective_user else None
        ok = self.settings.is_chat_authorized(chat_id, user_id)
        if not ok:
            logger.warning(
                "Rejected unauthorized Telegram access from chat_id=%s user_id=%s",
                chat_id,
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
        return "queued_waiting" if session.status == "waiting" else "queued_busy"

    # ------------------------------------------------------------------
    # Dashboard Rendering
    # ------------------------------------------------------------------

    def _render_sessions_dashboard(
        self, user_id: str
    ) -> tuple[str, InlineKeyboardMarkup]:
        self.store.refresh_liveness(self.settings.stale_session_seconds)
        all_sessions = self.store.list_sessions(include_offline=True)
        active_id = self.store.get_active_session(user_id)

        live_sessions = [s for s in all_sessions if s.is_live]
        offline_sessions = [s for s in all_sessions if not s.is_live]

        if not all_sessions:
            text = (
                "📭 <b>当前没有在线 MCP 会话</b>\n\n"
                "请在官方客户端（Antigravity App/CLI、Claude Code App/CLI、Codex App/CLI）"
                "中开启会话并让 AI 进入远程控制模式，即可自动接入此面板。\n\n"
                "💡 点击下方查看各客户端安全启动指令（100% 官方 MCP 合规）。"
            )
            kb = InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton("📖 安全启动指引", callback_data="dash:launch"),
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

            btn_prefix = "📌 " if sess.session_id == active_id else f"{client_icon(sess.client_type)} "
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
            InlineKeyboardButton("📖 启动指引", callback_data="dash:launch"),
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
                    InlineKeyboardButton("⏹️ 发送停止", callback_data=f"stop:{sess.session_id}"),
                ],
                [
                    InlineKeyboardButton("🧹 清空队列", callback_data=f"clear:{sess.session_id}"),
                    InlineKeyboardButton("🗑️ 关闭并移除", callback_data=f"close:{sess.session_id}"),
                ],
                [InlineKeyboardButton("◀️ 返回会话列表", callback_data="dash:refresh")],
            ]
        )
        return "\n".join(lines), kb

    @staticmethod
    def _launch_guide_html() -> str:
        return (
            "📖 <b>官方客户端一键接入指南（100% 合规纯 MCP）</b>\n\n"
            "在官方客户端中打开任意项目会话，直接输入 <code>/tgbot</code>（或 <code>/tgbot 任务描述</code>）即可一键接管：\n\n"
            "⚡ <b>Antigravity Desktop App / IDE / agy CLI</b>:\n"
            "• 对话框直接输入：<code>/tgbot</code> 或 <code>/tgbot 分析当前项目</code>\n\n"
            "🟣 <b>Claude Code Desktop App / CLI</b>:\n"
            "• 对话框直接输入：<code>/tgbot</code> 或 <code>/tgbot 修复单元测试</code>\n\n"
            "🟢 <b>Codex Desktop App / CLI</b>:\n"
            "• 对话框直接输入：<code>/prompts:tgbot</code> 或 <code>$tgbot</code>\n\n"
            "💡 <b>外出前小技巧</b>：出门前在官方客户端开 1–2 个会话输入 <code>/tgbot</code> 待命，"
            "出门后即可随时在 Telegram 里用 /sessions 切换并派发任务！"
        )

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------

    async def cmd_help(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update):
            return
        help_text = (
            "🤖 <b>Telegram MCP Server v2 — 纯 MCP 移动控制中心</b>\n"
            "支持 Antigravity App/CLI · Claude Code App/CLI · Claude Desktop · Codex App/CLI\n"
            "🛡️ <i>100% 官方 MCP 协议 · 不碰 OAuth · 零第三方 Wrapper 封号风险</i>\n\n"
            "<b>🎛️ 多会话管理</b>\n"
            "• /sessions (/s) — 交互式多会话面板（一键切换/详情/清理离线）\n"
            "• /use &lt;id|别名|off&gt; — 锁定/取消锁定当前对话会话\n"
            "• /to &lt;id|别名&gt; [消息] — 向指定会话发送指令并锁定\n"
            "• /status [id] — 查看会话详情、队列与运行状态\n"
            "• /rename [id] &lt;别名&gt; — 为会话设置简短别名\n"
            "• /stop [id] — 向会话发送中断/停止指令\n"
            "• /exit [id] — 退出远程等待模式并释放桌面端主线程\n"
            "• /clear [id] — 清空该会话未读收件箱队列\n"
            "• /close &lt;id&gt; — 发送退出指令并关闭会话\n\n"
            "<b>📁 工作区浏览</b>\n"
            "• /ls [id] [子目录] — 浏览项目目录\n"
            "• /file [id] &lt;路径&gt; [download] — 查看或下载项目文件\n"
            "• /launch — 查看各官方客户端安全启动指引\n\n"
            "<b>💡 高效交互技巧</b>\n"
            "• <b>左滑回复</b>任意汇报/提问消息 → 精准投递到对应会话与对应问题\n"
            "• <b>直接发文字/截图/文件</b> → 自动发往锁定会话或唯一活跃会话\n"
            "• 会话 ID 支持<b>别名或前缀/后缀简写</b>（如 <code>/to 7f2c 继续</code>）"
        )
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("🎛️ 会话面板", callback_data="dash:refresh"),
                    InlineKeyboardButton("📖 安全启动指引", callback_data="dash:launch"),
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
            f"现在直接发送消息、截图或文件都会自动发往此会话。",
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
            else "📥 已加入收件箱，会话空闲或检查收件箱时将立即读取"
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
        await update.message.reply_text(
            f"⏹️ 已向 <b>{escape_html(sess.short_name)}</b> 投递停止指令。",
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
            f"🚪 已向 <b>{escape_html(sess.short_name)}</b> 发送退出远程等待指令，桌面端主线程将在 1 秒内释放。",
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
                f"🗑️ 已向 <code>{escape_html(sess.display_name)}</code> 发送退出信号并标记离线（稍后可点 🧹 清理离线会话）。",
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

        target = resolve_safe_workspace_path(sess.project_path, subpath)
        if not target:
            await update.message.reply_text("🚫 禁止访问项目目录之外的路径。")
            return
        if not target.exists() or not target.is_dir():
            await update.message.reply_text(
                f"❌ 目录不存在: <code>{escape_html(subpath)}</code>",
                parse_mode=ParseMode.HTML,
            )
            return

        entries = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        visible = [
            e for e in entries if e.name not in {".git", "__pycache__", "node_modules", ".venv"}
        ][:60]
        lines = [f"📂 <b>[{escape_html(sess.short_name)}]</b> <code>{escape_html(subpath)}</code>\n"]
        for entry in visible:
            icon = "📁" if entry.is_dir() else "📄"
            lines.append(f"{icon} <code>{escape_html(entry.name)}</code>")
        if len(entries) > len(visible):
            lines.append(f"\n<i>... 共 {len(entries)} 项（已隐藏常见忽略目录或截断）</i>")
        await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)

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

        full_path = resolve_safe_workspace_path(sess.project_path, rel_path)
        if not full_path:
            await update.message.reply_text("🚫 安全限制：禁止访问项目目录之外的文件。")
            return
        if not full_path.exists() or not full_path.is_file():
            await update.message.reply_text(
                f"❌ 文件不存在: <code>{escape_html(rel_path)}</code>",
                parse_mode=ParseMode.HTML,
            )
            return

        if download_mode or full_path.stat().st_size > 3600:
            try:
                with open(full_path, "rb") as fh:
                    await update.message.reply_document(
                        document=fh,
                        filename=full_path.name,
                        caption=f"📄 [{sess.short_name}] {rel_path}",
                    )
            except Exception as exc:
                await update.message.reply_text(f"❌ 发送文件失败: {exc}")
            return

        try:
            content = full_path.read_text(encoding="utf-8")
            msg = (
                f"📄 <b>[{escape_html(sess.short_name)}]</b> <code>{escape_html(rel_path)}</code>\n"
                f"<pre><code>{escape_html(content)}</code></pre>"
            )
            await update.message.reply_text(msg, parse_mode=ParseMode.HTML)
        except UnicodeDecodeError:
            with open(full_path, "rb") as fh:
                await update.message.reply_document(
                    document=fh,
                    filename=full_path.name,
                    caption=f"📄 [{sess.short_name}] {rel_path} (二进制文件)",
                )

    # ------------------------------------------------------------------
    # Message, Photo & Document Handlers (Precision Routing)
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
        caption = update.message.caption or "用户发送了一张图片，请结合上下文查看。"
        uploads_dir = get_uploads_dir()
        uploads_dir.mkdir(parents=True, exist_ok=True)
        local_path = uploads_dir / f"photo_{int(time.time())}_{photo.file_unique_id}.jpg"
        try:
            tg_file = await context.bot.get_file(photo.file_id)
            await tg_file.download_to_drive(str(local_path))
        except Exception as exc:
            await update.message.reply_text(f"❌ 下载图片失败: {exc}")
            return

        content = f"[图片附件] {caption}\n本地路径: {local_path}"
        attachments = [{"type": "photo", "path": str(local_path), "caption": caption}]
        await self._route_user_payload(
            update, content=content, msg_type="photo", attachments=attachments
        )

    async def handle_document(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update) or not update.message or not update.message.document:
            return
        doc = update.message.document
        caption = update.message.caption or f"用户发送了文件 {doc.file_name or 'attachment'}"
        uploads_dir = get_uploads_dir()
        uploads_dir.mkdir(parents=True, exist_ok=True)
        safe_name = Path(doc.file_name or f"doc_{doc.file_unique_id}").name
        local_path = uploads_dir / f"{int(time.time())}_{safe_name}"
        try:
            tg_file = await context.bot.get_file(doc.file_id)
            await tg_file.download_to_drive(str(local_path))
        except Exception as exc:
            await update.message.reply_text(f"❌ 下载文件失败: {exc}")
            return

        content = f"[文件附件: {safe_name}] {caption}\n本地路径: {local_path}"
        attachments = [{"type": "document", "path": str(local_path), "filename": safe_name}]
        await self._route_user_payload(
            update, content=content, msg_type="file", attachments=attachments
        )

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

        # Priority 1: Swipe-reply to any bot message -> exact session + question_id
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
                    if mode == "queued_busy":
                        await update.message.reply_text(
                            f"📥 已回复给 <b>{escape_html(sess.short_name)}</b>（当前运行中，已排队）",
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
                [[InlineKeyboardButton("📖 查看安全启动指引", callback_data="dash:launch")]]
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

        # Priority 4: Multiple live sessions -> interactive picker buttons
        self.store.set_pending_message(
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
        await update.message.reply_text(
            f"📨 <b>请选择目标会话</b>\n\n💬 {escape_html(preview)}",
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
        note = "⚡ 已送达" if mode == "queued_waiting" else "📥 已加入收件箱队列"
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

        # Dynamic Action & Question Option Button callbacks (handles its own query.answer)
        if data.startswith("act:") or data.startswith("exec:"):
            action_id = data.split(":", 1)[1]
            await self._handle_action_button(query, action_id)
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
            pending = self.store.get_pending_message(uid)
            if not pending:
                await query.edit_message_text("❌ 待发送消息已过期，请重新发送。")
                return
            sess = self.store.get_session(sid)
            if not sess or not sess.is_live:
                await query.edit_message_text("❌ 目标会话已离线或不存在。")
                return

            if pin_after:
                self.store.set_active_session(uid, sid)
            self.store.set_pending_message(uid, None)
            self._enqueue_to_session(
                sess,
                pending["content"],
                msg_type=pending.get("msg_type", "text"),
                attachments=pending.get("attachments"),
            )
            pin_note = "\n📌 已锁定此会话" if pin_after else ""
            await query.edit_message_text(
                f"✅ 已送达 → <b>{escape_html(sess.short_name)}</b>{pin_note}\n\n"
                f"💬 {escape_html(pending['content'][:300])}",
                parse_mode=ParseMode.HTML,
            )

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

        self._enqueue_to_session(
            sess,
            action.command,
            msg_type=action.action_type,
            question_id=action.question_id,
        )

        original_text = query.message.text if query.message else ""
        preserved = escape_html(original_text[:3400]) if original_text else ""
        suffix = (
            f"\n\n━━━━━━━━━━━━\n"
            f"✅ <b>已选择</b>: {escape_html(action.label)}\n"
            f"📤 指令已发往 <code>{escape_html(sess.short_name)}</code>"
        )
        try:
            await query.edit_message_text(preserved + suffix, parse_mode=ParseMode.HTML)
        except Exception:
            await query.edit_message_text(
                f"✅ 已执行: {escape_html(action.label)} → <code>{escape_html(sess.short_name)}</code>",
                parse_mode=ParseMode.HTML,
            )

    # ------------------------------------------------------------------
    # Application Builder
    # ------------------------------------------------------------------

    def build_application(self) -> Application:
        app = Application.builder().token(self.settings.bot_token).build()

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
            BotCommand("ls", "浏览当前会话工作目录"),
            BotCommand("file", "查看或下载项目文件"),
            BotCommand("launch", "官方客户端安全接入指引"),
            BotCommand("help", "查看使用帮助"),
        ]
        try:
            await app.bot.set_my_commands(commands)
        except Exception as exc:
            logger.debug("Failed to register Telegram command menu: %s", exc)

    async def run_polling(self, stop_event: Any = None) -> None:
        """Start Telegram Bot polling and run until cancelled or stop_event is set."""
        import asyncio

        app = self.build_application()
        async with app:
            await app.initialize()
            await self.register_bot_commands(app)
            await app.start()
            await app.updater.start_polling(drop_pending_updates=False)
            logger.info("Telegram Bot polling started")
            try:
                if stop_event is not None:
                    await stop_event.wait()
                else:
                    while True:
                        await asyncio.sleep(1.0)
            finally:
                logger.info("Stopping Telegram Bot polling...")
                try:
                    await app.updater.stop()
                except Exception:
                    pass
                try:
                    await app.stop()
                except Exception:
                    pass
