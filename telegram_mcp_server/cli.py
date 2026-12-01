"""CLI for Telegram MCP Server v2 — setup, daemon, diagnostics, and server runner."""

from __future__ import annotations

import argparse
import asyncio
import json
import platform
import sys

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
)
from .config import (
    get_config_file,
    get_db_path,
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
from .storage import StateStore
from .telegram_api import TelegramClient

REPO_URL = "https://github.com/archetyx/telegram-mcp-server"


async def interactive_setup() -> None:
    """Interactive setup wizard for Antigravity, Claude Code, Claude Desktop, and Codex."""
    print(f"🤖 Telegram MCP Server v{__version__} — Interactive Setup")
    print("=" * 60)
    print("100% Pure Official MCP Bridge (Zero OAuth / Zero CLI Wrapper Risk)")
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

    # Step 2: Telegram Bot Token
    print("Step 2: Telegram Bot Credentials")
    print("-" * 60)
    existing_token = str(existing_cfg.get("bot_token") or "")
    if existing_token:
        masked = f"{existing_token[:10]}...{existing_token[-4:]}"
        token_in = input(f"Bot Token [Enter to keep {masked}]: ").strip()
        bot_token = token_in or existing_token
    else:
        print("1. Open Telegram -> @BotFather -> /newbot")
        print("2. Copy the Bot Token (format: 123456789:ABCdef...)")
        bot_token = input("Enter Bot Token: ").strip()

    if not bot_token or ":" not in bot_token:
        print("❌ Valid Bot Token is required.")
        sys.exit(1)

    api = TelegramClient(bot_token)
    try:
        me = await api.get_me()
        print(f"✅ Bot verified: @{me.get('username')} ({me.get('first_name')})")
    except Exception as exc:
        print(f"❌ Failed to verify bot token: {exc}")
        sys.exit(1)

    # Step 3: Chat ID
    print()
    existing_chat = str(existing_cfg.get("chat_id") or "")
    if existing_chat:
        chat_in = input(f"Telegram Chat ID [Enter to keep {existing_chat}]: ").strip()
        chat_id = chat_in or existing_chat
    else:
        print("Enter your Telegram Chat ID directly, OR send a message to your bot and press Enter to auto-detect:")
        manual_chat = input("Chat ID (or press Enter to auto-detect): ").strip()
        chat_id = manual_chat
        if chat_id:
            print(f"✅ Using entered Chat ID: {chat_id}")
        else:
            detected_label = ""
            try:
                import httpx

                async with httpx.AsyncClient(timeout=10.0) as client:
                    resp = await client.get(f"https://api.telegram.org/bot{bot_token}/getUpdates")
                    updates = resp.json().get("result", [])
                    for upd in reversed(updates):
                        msg = upd.get("message") or upd.get("edited_message")
                        chat = msg.get("chat", {}) if isinstance(msg, dict) else {}
                        if chat.get("id") is not None:
                            chat_id = str(chat["id"])
                            detected_label = (
                                chat.get("username")
                                or chat.get("title")
                                or chat.get("first_name")
                                or ""
                            )
                            break
            except Exception as exc:
                print(f"⚠️  Auto-detection failed: {exc}")
            if chat_id:
                who = f" ({detected_label})" if detected_label else ""
                confirm = input(f"✅ Detected Chat ID: {chat_id}{who}. Use this? [Y/n]: ").strip().lower()
                if confirm not in {"", "y", "yes"}:
                    chat_id = input("Enter your Telegram Chat ID manually: ").strip()
            else:
                chat_id = input("Enter your Telegram Chat ID manually: ").strip()

    if not chat_id:
        print("❌ Chat ID is required.")
        sys.exit(1)

    # Step 4: Save unified ~/.telegram-mcp/config.json
    print()
    print("Step 3: Writing Shared Config & Client MCP Configs")
    print("-" * 60)
    merged_cfg = dict(existing_cfg)
    merged_cfg["bot_token"] = bot_token
    merged_cfg["chat_id"] = chat_id
    merged_cfg.setdefault("allowed_chat_ids", [chat_id])
    if chat_id not in merged_cfg["allowed_chat_ids"]:
        merged_cfg["allowed_chat_ids"].append(chat_id)
    shared_path = save_file_config(merged_cfg)
    print(f"✅ Shared config saved (0600): {shared_path}")

    cmd, args = detect_server_launch_command()
    print(f"   Server launch command: {cmd} {' '.join(args)}".strip())

    if "antigravity" in selected_keys:
        p = configure_antigravity(bot_token, chat_id, scope="user", command=cmd, args=args)
        print(f"✅ Antigravity App / IDE / agy CLI configured: {p}")

    if "claude-code" in selected_keys:
        p, sp = configure_claude_code(bot_token, chat_id, scope="user", command=cmd, args=args)
        print(f"✅ Claude Code CLI / Desktop App configured: {p}")
        if sp:
            print(f"   Timeout settings updated: {sp}")

    if "claude-desktop" in selected_keys:
        p = configure_claude_desktop(bot_token, chat_id, command=cmd, args=args)
        print(f"✅ Claude Desktop configured: {p}")

    if "codex" in selected_keys:
        p = configure_codex(bot_token, chat_id, scope="user", command=cmd, args=args)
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

    # Step 6: Send test notification
    print()
    try:
        await api.send_message(
            chat_id,
            f"✅ <b>Telegram MCP Server v{__version__} 配置完成！</b>\n\n"
            f"已配置客户端: <code>{', '.join(selected_keys)}</code>\n"
            f"🛡️ 纯官方 MCP 协议接入，零封号风险\n"
            f"⚡ 在客户端里直接输入 <code>/tgbot</code> 即可一键接入远程控制！",
            parse_mode="HTML",
        )
        print("✅ Test notification sent to Telegram!")
    except Exception as exc:
        print(f"⚠️  Failed to send test notification: {exc}")

    print()
    print("=" * 60)
    print("🎉 Setup complete!")
    print("1. Start the background Telegram Hub daemon (recommended):")
    print("   telegram-mcp-server daemon start")
    print("2. Restart your AI app (Antigravity / Claude Code / Codex) and type:")
    print("   /tgbot")
    print()
    print("Check full health anytime:")
    print("   telegram-mcp-server doctor")
    print("=" * 60)


def cmd_show_config() -> None:
    cfg_path = get_config_file()
    settings = load_settings()
    print(f"📋 Telegram MCP Server v{__version__} Configuration")
    print("=" * 60)
    print(f"Shared config file : {cfg_path} ({'exists' if cfg_path.exists() else 'not created'})")
    print(f"SQLite WAL store   : {get_db_path()}")
    if settings.bot_token:
        masked = f"{settings.bot_token[:10]}...{settings.bot_token[-4:]}"
        print(f"Bot Token          : {masked}")
    else:
        print("Bot Token          : ❌ Not set")
    print(f"Primary Chat ID    : {settings.primary_chat_id or '❌ Not set'}")
    print(f"Allowed Chat IDs   : {', '.join(settings.allowed_chat_ids) or '❌ None'}")
    print(f"Wait chunk (CLI)   : {settings.default_cli_wait}s")
    print(f"Wait chunk (App)   : {settings.default_app_wait}s")
    print(f"Wait chunk (Claude): {settings.default_desktop_wait}s")
    print()
    print("Detected AI Clients:")
    for c in detect_all_clients():
        st = "✅ configured" if c.configured else ("⚪ installed" if c.installed else "⬜ not found")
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
    print(f"🩺 Telegram MCP Server v{__version__} Doctor")
    print("=" * 60)
    print("Mode       : Pure Official MCP Bridge (100% ToS-compliant, zero CLI wrapping)")
    print(f"Python     : {platform.python_version()} ({platform.system()} {platform.release()})")
    cmd, args = detect_server_launch_command()
    print(f"Launch cmd : {cmd} {' '.join(args)}".strip())

    settings = load_settings()
    if settings.bot_token and settings.primary_chat_id:
        try:
            me = await TelegramClient(settings.bot_token).get_me()
            print(
                f"Telegram   : ✅ Connected as @{me.get('username')} (chat_id={settings.primary_chat_id})"
            )
        except Exception as exc:
            print(f"Telegram   : ❌ API check failed: {exc}")
    else:
        print(
            "Telegram   : ❌ Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID (run `telegram-mcp-server setup`)"
        )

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
        description="Telegram MCP Server v2 — 100% Pure MCP Mobile Remote Control Hub",
    )
    parser.add_argument("-v", "--version", action="store_true", help="Show version and exit")
    parser.add_argument("-s", "--setup", action="store_true", help="Run interactive setup wizard")
    parser.add_argument("-c", "--config", action="store_true", help="Show current configuration")

    sub = parser.add_subparsers(dest="command")

    p_serve = sub.add_parser("serve", help="Run MCP server (default when called with no args)")
    p_serve.add_argument("--transport", choices=["stdio", "http"], default="stdio")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8765)
    p_serve.add_argument("--no-bot", action="store_true", help="Disable embedded Bot leader election")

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

    sub.add_parser("doctor", help="Run full environment & connectivity diagnostics")
    sub.add_parser("config", help="Show unified configuration")

    p_skill = sub.add_parser("install-skill", help="Install companion SKILL.md for AI clients")
    p_skill.add_argument(
        "--targets",
        nargs="*",
        choices=["antigravity", "claude-code", "codex"],
        default=["antigravity", "claude-code", "codex"],
    )

    sub.add_parser("version", help="Show version")

    return parser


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

    if args.command == "daemon":
        if args.action == "run":
            asyncio.run(
                run_daemon_foreground(with_http=args.http, host=args.host, port=args.port)
            )
        elif args.action == "start":
            ok, msg = start_daemon_background(
                with_http=args.http, host=args.host, port=args.port
            )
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
    asyncio.run(
        run_mcp_server(transport=transport, host=host, port=port, enable_bot=enable_bot)
    )


if __name__ == "__main__":
    main()
