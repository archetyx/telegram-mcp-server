"""CLI for Telegram MCP Server v2 — security-first setup, daemon, diagnostics, and server runner."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import shutil
import sys
from pathlib import Path

from . import __version__
from .clients import (
    configure_antigravity,
    configure_claude_code,
    configure_claude_desktop,
    configure_codex,
    detect_all_clients,
    detect_server_launch_command,
    format_quick_add_commands,
    install_companion_skills,
    uninstall_client_configs_and_skills,
)
from .config import (
    get_config_file,
    get_db_path,
    get_home_dir,
    load_file_config,
    load_settings,
    save_file_config,
)
from .daemon import (
    daemon_status,
    get_daemon_log_path,
    run_daemon_foreground,
    start_daemon_background,
    stop_daemon,
)
from .security import redact_secrets, safe_error_message, validate_private_user_id
from .storage import StateStore
from .telegram_api import TelegramClient

REPO_URL = "https://github.com/archetyx/telegram-mcp-server"

SECURITY_BANNER = """
🛡️  [安全与私密性必读警告 / SECURITY & PRIVACY WARNING]
------------------------------------------------------------
1. 必须使用你在 @BotFather 单独创建的【个人专属私密 Bot】：
   严禁将 Bot Token 发到任何群聊、公开仓库或多人共享环境！
2. 禁止群聊接入：请在 @BotFather 发送 `/setjoingroups` -> 选择你的 Bot -> `Disable`，
   防止任何人把你的 Bot 拉进群组。本服务底层强制拒绝一切负数群组/频道 ID！
3. 强制绑定个人 User ID：下一步必须手动输入【你本人的数字 Telegram User ID】。
   由于 Telegram Bot 用户名公开可搜，强制绑定后，任何陌生人点 Start 或发消息都会被 100% 静默拦截！
------------------------------------------------------------
""".strip()


async def _lookup_private_sender_candidates(
    bot_token: str, proxy_url: str = ""
) -> list[tuple[str, str]]:
    """Fetch recent 1-on-1 PRIVATE chat senders as a lookup hint (ignores all groups/channels)."""
    import httpx

    seen: dict[str, str] = {}
    client_kwargs: dict[str, object] = {"timeout": 10.0}
    if proxy_url:
        client_kwargs["proxy"] = proxy_url
    async with httpx.AsyncClient(**client_kwargs) as client:
        resp = await client.get(f"https://api.telegram.org/bot{bot_token}/getUpdates")
        data = resp.json() if resp.status_code == 200 else {}
        for upd in reversed(data.get("result", [])):
            msg = upd.get("message") or upd.get("edited_message")
            if not isinstance(msg, dict):
                continue
            chat = msg.get("chat") or {}
            sender = msg.get("from") or {}
            if str(chat.get("type", "")).lower() != "private":
                continue
            uid = sender.get("id") or chat.get("id")
            if uid is None:
                continue
            uid_str = str(uid).strip()
            if not (uid_str.isdigit() and int(uid_str) > 0):
                continue
            if uid_str not in seen:
                uname = sender.get("username") or chat.get("username") or ""
                fname = sender.get("first_name") or chat.get("first_name") or ""
                label = f"@{uname}" if uname else fname
                seen[uid_str] = label
    return list(seen.items())


async def interactive_setup() -> None:
    """Interactive security-hardened setup wizard for Antigravity, Claude Code, Claude Desktop, and Codex."""
    print(f"🤖 Telegram MCP Server v{__version__} — Interactive Setup")
    print("=" * 60)
    print("100% Pure Official MCP Bridge · Private 1-on-1 User ID Locked")
    print()

    existing_cfg = load_file_config()
    clients = detect_all_clients()

    print("Step 1: Detect AI Coding Clients")
    print("-" * 60)
    for idx, c in enumerate(clients, 1):
        inst = "✅ installed" if c.installed else "⚪ not detected"
        conf = " [configured]" if c.configured else ""
        print(f"  {idx}. {c.name} — {inst}{conf}")
        print(f"     Config: {c.config_path}")
    print("  A. Configure ALL detected clients (recommended)")
    print("  E. Configure ALL clients (even if not detected yet)")
    print()

    raw_choice = input("Choose clients (e.g. A, 1,2,4, or E) [A]: ").strip().upper() or "A"
    selected_keys: list[str] = []
    if raw_choice == "A":
        selected_keys = [c.key for c in clients if c.installed]
        if not selected_keys:
            selected_keys = ["antigravity", "claude-code", "codex"]
    elif raw_choice == "E":
        selected_keys = [c.key for c in clients]
    else:
        for tok in raw_choice.replace(" ", ",").split(","):
            if tok.isdigit():
                i = int(tok) - 1
                if 0 <= i < len(clients):
                    selected_keys.append(clients[i].key)
    if not selected_keys:
        print("❌ No clients selected.")
        sys.exit(1)

    print(f"Selected: {', '.join(selected_keys)}")
    print()

    # Step 2: Prominent Security Warning + Bot Token + Optional Proxy
    print("Step 2: Bot Privacy Warning & Bot Token")
    print(SECURITY_BANNER)
    print()

    existing_token = str(existing_cfg.get("bot_token") or "")
    if existing_token:
        masked = f"{existing_token[:8]}...{existing_token[-4:]}"
        token_in = input(f"Bot Token [Enter to keep {masked}]: ").strip()
        bot_token = token_in or existing_token
    else:
        print("1. Open Telegram -> @BotFather -> /newbot (create a PRIVATE personal bot)")
        print("2. In @BotFather, run `/setjoingroups` -> Disable (recommended)")
        print("3. Paste your Bot Token below (format: 123456789:ABCdef...)")
        bot_token = input("Enter Bot Token: ").strip()

    if not bot_token or ":" not in bot_token:
        print("❌ Valid Bot Token is required.")
        sys.exit(1)

    detected_proxy = str(
        existing_cfg.get("proxy_url")
        or os.getenv("TELEGRAM_PROXY")
        or os.getenv("HTTPS_PROXY")
        or os.getenv("https_proxy")
        or os.getenv("HTTP_PROXY")
        or os.getenv("http_proxy")
        or ""
    ).strip()
    if detected_proxy:
        proxy_in = input(
            f"HTTP/SOCKS Proxy URL for GUI apps [Enter to use {redact_secrets(detected_proxy)}, or 'none' to disable]: "
        ).strip()
        if proxy_in.lower() in {"none", "off", "clear", "-"}:
            proxy_url = ""
        else:
            proxy_url = proxy_in or detected_proxy
    else:
        proxy_url = input(
            "Optional HTTP/SOCKS Proxy URL (e.g. http://127.0.0.1:7890, Enter to skip): "
        ).strip()
        if proxy_url.lower() in {"none", "off", "clear", "-"}:
            proxy_url = ""

    api = TelegramClient(bot_token, proxy_url=proxy_url)
    bot_username = ""
    try:
        me = await api.get_me()
        bot_username = str(me.get("username") or "")
        print(f"✅ Bot verified: @{bot_username} ({me.get('first_name')})")
        if me.get("can_join_groups"):
            print(
                f"⚠️  [安全提醒] 检测到 @{bot_username} 当前允许被拉入群聊 (can_join_groups=True)！\n"
                f"   强烈建议前往 @BotFather 发送 `/setjoingroups` 选择 @{bot_username} 并设为 `Disable`。"
            )
    except Exception as exc:
        await api.aclose()
        print(f"❌ Failed to verify bot token: {safe_error_message(exc, bot_token)}")
        sys.exit(1)

    # Step 3: Mandatory Personal Numeric Telegram USER_ID Input
    print()
    print("Step 3: Bind Your Personal Telegram User ID (Mandatory)")
    print("-" * 60)
    print(
        "为确保只有你本人能收发消息（拒绝群聊及陌生人访问），必须手动输入你的正整数 Telegram User ID。"
    )
    print(
        f"💡 不知道自己的数字 User ID？可先在 Telegram 私聊 @{bot_username} 发送任意一句话，"
        f"然后在此输入 `?` 查询参考（查询后仍需你手动输入数字 ID 确认）。"
    )

    existing_uid = str(existing_cfg.get("user_id") or existing_cfg.get("chat_id") or "").strip()
    valid_existing, _ = validate_private_user_id(existing_uid)

    user_id = ""
    while not user_id:
        if valid_existing:
            prompt_label = f"Enter your numeric Telegram User ID [Enter to keep {existing_uid}, or '?' to lookup]: "
        else:
            prompt_label = (
                "Enter your numeric Telegram User ID (or '?' to lookup from private message): "
            )

        raw_uid = input(prompt_label).strip()
        if not raw_uid and valid_existing:
            user_id = existing_uid
            break

        if raw_uid in {"?", "detect", "lookup"}:
            try:
                candidates = await _lookup_private_sender_candidates(bot_token, proxy_url=proxy_url)
                if candidates:
                    print("🔍 最近私聊过该 Bot 的个人账号参考（已自动过滤所有群聊）：")
                    for cid, clabel in candidates[:5]:
                        who = f" ({clabel})" if clabel else ""
                        print(f"   • User ID: {cid}{who}")
                    print("请核对确认为你本人账号后，在下方手动输入该数字 User ID：")
                else:
                    print(
                        f"⚠️  暂未查到私聊记录。请先用手机 Telegram 打开 @{bot_username} 点击 Start 发一条私信，或通过 @userinfobot 查看你的数字 ID。"
                    )
            except Exception as exc:
                print(f"⚠️  查询失败: {safe_error_message(exc, bot_token)}")
            continue

        ok_uid, msg_or_uid = validate_private_user_id(raw_uid)
        if not ok_uid:
            print(f"❌ {msg_or_uid}")
            continue
        user_id = msg_or_uid

    print(f"✅ Personal User ID bound: {user_id} (1-on-1 private chat only)")

    # Step 4: Save unified ~/.telegram-mcp/config.json (0700 dir / 0600 file) & zero-secret client configs
    print()
    print("Step 4: Writing Protected Config (0600) & Client MCP Configs")
    print("-" * 60)
    merged_cfg = dict(existing_cfg)
    merged_cfg["bot_token"] = bot_token
    merged_cfg["user_id"] = user_id
    merged_cfg["chat_id"] = user_id
    merged_cfg["allowed_user_ids"] = [user_id]
    merged_cfg["allowed_chat_ids"] = [user_id]
    if proxy_url:
        merged_cfg["proxy_url"] = proxy_url
    else:
        merged_cfg.pop("proxy_url", None)
    shared_path = save_file_config(merged_cfg)
    print(f"✅ Protected credentials saved (0600, owner-only): {shared_path}")
    print("   (Client MCP configs omit plaintext Bot Tokens and read from this protected file)")

    cmd, args = detect_server_launch_command()
    print(f"   Server launch command: {cmd} {' '.join(args)}".strip())

    if "antigravity" in selected_keys:
        p = configure_antigravity(bot_token, user_id, scope="user", command=cmd, args=args)
        print(f"✅ Antigravity App / IDE / agy CLI configured: {p}")

    if "claude-code" in selected_keys:
        p, sp = configure_claude_code(bot_token, user_id, scope="user", command=cmd, args=args)
        print(f"✅ Claude Code CLI configured: {p}")
        if sp:
            print(f"   Timeout settings updated: {sp}")

    if "claude-desktop" in selected_keys:
        p = configure_claude_desktop(bot_token, user_id, command=cmd, args=args)
        print(f"✅ Claude Desktop configured: {p}")

    if "codex" in selected_keys:
        p = configure_codex(bot_token, user_id, scope="user", command=cmd, args=args)
        print(f"✅ Codex App / CLI configured: {p}")

    # Step 5: Optional `/tgbot` slash-command Skill installation
    print()
    install_sk = (
        input("Install `/tgbot` slash-command Skill for AI clients (recommended)? [Y/n]: ")
        .strip()
        .lower()
    )
    if install_sk in {"", "y", "yes"}:
        paths = install_companion_skills(selected_keys)
        for p in paths:
            print(f"✅ Installed /tgbot skill: {p}")

    # Step 6: Send private verification message
    print()
    try:
        await api.send_message(
            user_id,
            f"✅ <b>Telegram MCP Server v{__version__} 安全配对完成！</b>\n\n"
            f"🔒 已绑定唯一授权个人 User ID: <code>{user_id}</code>（仅限 1对1 私聊，拒绝一切群聊与陌生账号）\n"
            f"🛡️ 已开启敏感凭据护栏（自动拦截 <code>~/.ssh</code>、<code>~/.aws</code>、<code>.env*</code>、<code>*.pem/*.key</code>）\n"
            f"🤖 已配置客户端: <code>{', '.join(selected_keys)}</code>\n\n"
            f"⚡ 在客户端输入 <code>/tgbot once 任务</code>（单次汇报+提问）或 <code>/tgbot</code>（连续移动控制）即可使用！",
            parse_mode="HTML",
        )
        print("✅ Private verification message sent to your Telegram!")
    except Exception as exc:
        print(
            f"⚠️  Could not send test message yet ({safe_error_message(exc, bot_token)}).\n"
            f"   Make sure you have opened @{bot_username} in Telegram and tapped 'Start'!"
        )
    finally:
        await api.aclose()

    print()
    print("=" * 60)
    print("🎉 Setup complete!")
    print("1. Optional background Bot hub daemon:")
    print("   telegram-mcp-server daemon start")
    print("2. Restart your AI app (Antigravity / Claude Code / Codex) and type:")
    print("   /tgbot once 分析当前项目结构   (or `/tgbot` for continuous remote mode)")
    print()
    print("Run security & connectivity audit anytime:")
    print("   telegram-mcp-server doctor")
    print("=" * 60)


def cmd_show_config() -> None:
    cfg_path = get_config_file()
    settings = load_settings()
    print(f"📋 Telegram MCP Server v{__version__} Configuration")
    print("=" * 60)
    print(
        f"Shared config file : {cfg_path} ({'exists (0600)' if cfg_path.exists() else 'not created'})"
    )
    print(f"SQLite WAL store   : {get_db_path()}")
    if settings.bot_token:
        masked = f"{settings.bot_token[:8]}...{settings.bot_token[-4:]}"
        print(f"Bot Token          : {masked}")
    else:
        print("Bot Token          : ❌ Not set")
    print(f"Bound User ID      : {settings.primary_user_id or '❌ Not set'}")
    print(f"Private Chat ID    : {settings.primary_chat_id or '❌ Not set'}")
    print(f"Allowed User IDs   : {', '.join(settings.effective_allowed_user_ids) or '❌ None'}")
    print(
        f"Proxy URL          : {redact_secrets(settings.proxy_url) if settings.proxy_url else 'direct (no proxy)'}"
    )
    print(f"Wait chunk (CLI)   : {settings.default_cli_wait}s")
    print(f"Wait chunk (App)   : {settings.default_app_wait}s")
    print(f"Wait chunk (Claude): {settings.default_desktop_wait}s")
    print()
    print("Detected AI Clients:")
    for c in detect_all_clients():
        st = (
            "✅ configured" if c.configured else ("⚪ installed" if c.installed else "⬜ not found")
        )
        print(f"  - {c.name}: {st}")
        print(f"    {c.config_path}")
    print()
    print("Quick CLI add commands:")
    print(format_quick_add_commands())


def cmd_list_sessions(show_all: bool = False) -> None:
    settings = load_settings()
    store = StateStore()
    store.refresh_liveness(settings.stale_session_seconds)
    sessions = store.list_sessions(include_offline=show_all)
    if not sessions:
        print("No sessions found.")
        return
    print(f"{'SESSION':<28} {'CLIENT':<18} {'STATUS':<9} {'QUEUE':<5} {'WORKSPACE'}")
    print("-" * 92)
    for s in sessions:
        q = store.count_pending(s.session_id)
        name = f"{s.alias} ({s.session_id})" if s.alias else s.session_id
        print(f"{name[:27]:<28} {s.client_type[:17]:<18} {s.status:<9} {q:<5} {s.project_path}")


async def cmd_doctor() -> None:
    print(f"🩺 Telegram MCP Server v{__version__} Security & Connectivity Doctor")
    print("=" * 60)
    print("Mode       : Pure Official MCP Bridge (100% ToS-compliant, Private User-ID Locked)")
    print(f"Python     : {platform.python_version()} ({platform.system()} {platform.release()})")
    cmd, args = detect_server_launch_command()
    cmd_exists = Path(cmd).exists() or bool(shutil.which(cmd))
    print(
        f"Launch cmd : {cmd} {' '.join(args)} ({'✅ executable' if cmd_exists else '⚠️ not found'})".strip()
    )

    settings = load_settings()
    print(
        f"Proxy      : {redact_secrets(settings.proxy_url) if settings.proxy_url else 'direct (no proxy)'}"
    )
    try:
        settings.validate()
        print(f"User Auth  : ✅ Private personal User ID bound ({settings.primary_user_id})")
    except ValueError as exc:
        print(f"User Auth  : ❌ {exc}")

    if settings.bot_token:
        api = TelegramClient(settings.bot_token, proxy_url=settings.proxy_url)
        try:
            me = await api.get_me()
            uname = me.get("username")
            group_warn = (
                " ⚠️ [can_join_groups=True: run /setjoingroups -> Disable in @BotFather!]"
                if me.get("can_join_groups")
                else " 🔒 [groups disabled]"
            )
            print(f"Telegram   : ✅ Connected as @{uname}{group_warn}")
        except Exception as exc:
            print(
                f"Telegram   : ❌ API check failed: {safe_error_message(exc, settings.bot_token)}"
            )
        finally:
            await api.aclose()
    else:
        print("Telegram   : ❌ Missing TELEGRAM_BOT_TOKEN (run `telegram-mcp-server setup`)")

    try:
        store = StateStore()
        store.refresh_liveness(settings.stale_session_seconds)
        live = store.list_sessions(include_offline=False)
        all_s = store.list_sessions(include_offline=True)
        print(f"State DB   : ✅ {store.db_path} ({len(live)} live / {len(all_s)} total sessions)")
    except Exception as exc:
        print(f"State DB   : ❌ {exc}")

    dstat = daemon_status()
    daemon_str = (
        f"✅ running (PID {dstat['daemon_pid']})"
        if dstat["daemon_running"]
        else "⚪ stopped (MCP clients auto-elect leader)"
    )
    leader = dstat.get("bot_leader")
    leader_str = (
        f"PID {leader.get('pid')}" if isinstance(leader, dict) and leader.get("pid") else "none"
    )
    print(f"Daemon     : {daemon_str} | Bot lock owner: {leader_str}")

    agy_skill = Path.home() / ".gemini" / "config" / "skills" / "tgbot" / "SKILL.md"
    print(
        f"/tgbot Skill: {'✅ installed' if agy_skill.exists() else '⚪ not installed (run `telegram-mcp-server install-skill`)'}"
    )

    print()
    print("Client MCP Configurations:")
    for c in detect_all_clients():
        st = (
            "✅ configured"
            if c.configured
            else ("⚠️  not configured" if c.installed else "⬜ not installed")
        )
        print(f"  - {c.name:<44} {st}")
        print(f"    {c.config_path}")
    print("=" * 60)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="telegram-mcp-server",
        description="Telegram MCP Server v2 — Secure Pure MCP Mobile Bridge",
    )
    parser.add_argument("-v", "--version", action="store_true", help="Show version and exit")
    parser.add_argument("-s", "--setup", action="store_true", help="Run interactive setup wizard")
    parser.add_argument("-c", "--config", action="store_true", help="Show current configuration")

    sub = parser.add_subparsers(dest="command")

    p_serve = sub.add_parser("serve", help="Run MCP server (default when called with no args)")
    p_serve.add_argument("--transport", choices=["stdio", "http"], default="stdio")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8765)
    p_serve.add_argument(
        "--no-bot", action="store_true", help="Disable embedded Bot leader election"
    )

    sub.add_parser("setup", help="Interactive multi-client setup wizard")

    p_daemon = sub.add_parser("daemon", help="Manage dedicated background Telegram Hub daemon")
    p_daemon.add_argument("action", choices=["run", "start", "stop", "status", "logs"])
    p_daemon.add_argument(
        "--http", action="store_true", help="Also serve shared MCP Streamable HTTP"
    )
    p_daemon.add_argument("--host", default="127.0.0.1")
    p_daemon.add_argument("--port", type=int, default=8765)

    p_sess = sub.add_parser("sessions", help="List sessions in shared state store")
    p_sess.add_argument("--all", action="store_true", help="Include offline sessions")

    sub.add_parser("doctor", help="Run full security, environment & connectivity diagnostics")
    sub.add_parser("config", help="Show unified configuration")

    p_skill = sub.add_parser("install-skill", help="Install companion SKILL.md for AI clients")
    p_skill.add_argument(
        "--targets",
        nargs="*",
        choices=["antigravity", "claude-code", "codex"],
        default=["antigravity", "claude-code", "codex"],
    )

    p_uninst = sub.add_parser(
        "uninstall", help="Remove Telegram MCP entries from client configs and skills"
    )
    p_uninst.add_argument(
        "--purge",
        action="store_true",
        help="Also delete ~/.telegram-mcp (config.json, state.db, logs, uploads)",
    )

    sub.add_parser("version", help="Show version")

    return parser


def cmd_uninstall(*, purge: bool = False) -> None:
    """Stop daemon, remove client MCP entries & `/tgbot` skills, and optionally purge ~/.telegram-mcp."""
    stopped, msg = stop_daemon()
    if stopped:
        print(f"✅ {msg}")

    removed = uninstall_client_configs_and_skills()
    for p in removed:
        print(f"🧹 Cleaned: {p}")
    if not removed:
        print("ℹ️  No client MCP entries or /tgbot skills needed cleanup.")

    home_dir = get_home_dir()
    if purge and home_dir.exists():
        shutil.rmtree(home_dir, ignore_errors=True)
        print(f"🗑️  Purged state & credentials directory: {home_dir}")
    elif home_dir.exists():
        print(f"ℹ️  Kept {home_dir} (pass `--purge` to delete saved credentials & state.db).")

    print("\nTo remove the CLI package itself, run:")
    print("  uv tool uninstall telegram-mcp-server   # or: pip uninstall telegram-mcp-server")


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.version or args.command == "version":
        print(f"telegram-mcp-server v{__version__}")
        print(REPO_URL)
        return

    if args.setup or args.command == "setup":
        asyncio.run(interactive_setup())
        return

    if args.config or args.command == "config":
        cmd_show_config()
        return

    if args.command == "sessions":
        cmd_list_sessions(show_all=args.all)
        return

    if args.command == "doctor":
        asyncio.run(cmd_doctor())
        return

    if args.command == "install-skill":
        paths = install_companion_skills(args.targets)
        for p in paths:
            print(f"✅ Installed skill: {p}")
        return

    if args.command == "uninstall":
        cmd_uninstall(purge=args.purge)
        return

    if args.command == "daemon":
        if args.action == "run":
            asyncio.run(run_daemon_foreground(with_http=args.http, host=args.host, port=args.port))
        elif args.action == "start":
            ok, msg = start_daemon_background(with_http=args.http, host=args.host, port=args.port)
            print(("✅ " if ok else "❌ ") + msg)
            sys.exit(0 if ok else 1)
        elif args.action == "stop":
            ok, msg = stop_daemon()
            print(("✅ " if ok else "❌ ") + msg)
            sys.exit(0 if ok else 1)
        elif args.action == "status":
            print(json.dumps(daemon_status(), indent=2))
        elif args.action == "logs":
            log_file = get_daemon_log_path()
            if not log_file.exists():
                print(f"No daemon log yet at {log_file}")
            else:
                lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
                print("\n".join(lines[-80:]))
        return

    from .__main__ import run_mcp_server

    transport = getattr(args, "transport", "stdio")
    host = getattr(args, "host", "127.0.0.1")
    port = getattr(args, "port", 8765)
    enable_bot = not getattr(args, "no_bot", False)
    asyncio.run(run_mcp_server(transport=transport, host=host, port=port, enable_bot=enable_bot))


if __name__ == "__main__":
    main()
