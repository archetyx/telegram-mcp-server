"""Standalone Always-On Telegram Hub Daemon.

Keeps one dedicated Telegram Bot process running stably in the background so you
can open and close Antigravity / Claude Code / Codex windows freely without any
bot failover hiccups. Optionally serves a shared MCP Streamable HTTP endpoint
(`--http --port 8765`) alongside the Telegram Bot Hub.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from .bot import TelegramBotHub
from .config import (
    Settings,
    get_daemon_pid_path,
    get_log_dir,
    load_settings,
)
from .leader import LeaderElector, run_with_leader_election
from .server import create_mcp_server
from .storage import StateStore, _pid_is_alive
from .telegram_api import TelegramClient

logger = logging.getLogger(__name__)


def get_daemon_log_path() -> Path:
    return get_log_dir() / "daemon.log"


def configure_logging(log_file: Path | None = None, *, to_stderr: bool = True) -> None:
    log_dir = get_log_dir()
    log_dir.mkdir(parents=True, exist_ok=True)
    target_log = log_file or (log_dir / "server.log")

    handlers: list[logging.Handler] = [logging.FileHandler(str(target_log), encoding="utf-8")]
    if to_stderr:
        handlers.append(logging.StreamHandler(sys.stderr))

    logging.basicConfig(
        level=getattr(logging, os.getenv("TELEGRAM_LOG_LEVEL", "INFO").upper(), logging.INFO),
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        handlers=handlers,
        force=True,
    )


def get_daemon_pid() -> int | None:
    pid_file = get_daemon_pid_path()
    if not pid_file.exists():
        return None
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
        if _pid_is_alive(pid):
            return pid
        pid_file.unlink(missing_ok=True)
        return None
    except Exception:
        return None


def start_daemon_background(
    *, with_http: bool = False, host: str = "127.0.0.1", port: int = 8765
) -> tuple[bool, str]:
    """Spawn the standalone daemon as a detached background process."""
    existing = get_daemon_pid()
    if existing:
        return False, f"Daemon is already running (PID {existing})."

    settings = load_settings()
    try:
        settings.validate()
    except ValueError as exc:
        return False, str(exc)

    log_path = get_daemon_log_path()
    log_path.parent.mkdir(parents=True, exist_ok=True)

    cmd = [sys.executable, "-m", "telegram_mcp_server", "daemon", "run"]
    if with_http:
        cmd.extend(["--http", "--host", host, "--port", str(port)])

    with open(log_path, "ab") as log_fh:
        kwargs: dict[str, object] = {
            "stdin": subprocess.DEVNULL,
            "stdout": log_fh,
            "stderr": log_fh,
        }
        if os.name == "nt":
            kwargs["creationflags"] = (
                subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
            )
        else:
            kwargs["start_new_session"] = True
        proc = subprocess.Popen(cmd, **kwargs)  # type: ignore[arg-type]

    time.sleep(0.8)
    if proc.poll() is not None:
        return False, f"Daemon exited immediately (code={proc.returncode}). Check log: {log_path}"

    http_note = f" + MCP HTTP http://{host}:{port}/mcp" if with_http else ""
    return True, f"Daemon started (PID {proc.pid}){http_note}. Log: {log_path}"


def stop_daemon() -> tuple[bool, str]:
    pid = get_daemon_pid()
    if not pid:
        return False, "Daemon is not running."
    try:
        os.kill(pid, signal.SIGTERM)
        for _ in range(30):
            if not _pid_is_alive(pid):
                break
            time.sleep(0.1)
        if _pid_is_alive(pid) and os.name != "nt":
            os.kill(pid, signal.SIGKILL)
        get_daemon_pid_path().unlink(missing_ok=True)
        return True, f"Stopped daemon (PID {pid})."
    except Exception as exc:
        return False, f"Failed to stop daemon (PID {pid}): {exc}"


def daemon_status() -> dict[str, object]:
    pid = get_daemon_pid()
    elector = LeaderElector()
    leader_info = elector.read_leader_info()
    return {
        "daemon_running": pid is not None,
        "daemon_pid": pid,
        "bot_leader": leader_info,
        "log_path": str(get_daemon_log_path()),
    }


async def run_daemon_foreground(
    *,
    settings: Settings | None = None,
    with_http: bool = False,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> None:
    """Run the standalone Telegram Hub daemon in the foreground until SIGINT/SIGTERM."""
    configure_logging(get_daemon_log_path(), to_stderr=True)
    cfg = settings or load_settings()
    cfg.validate()

    pid_file = get_daemon_pid_path()
    pid_file.parent.mkdir(parents=True, exist_ok=True)
    pid_file.write_text(str(os.getpid()), encoding="utf-8")

    store = StateStore()
    api = TelegramClient(cfg.bot_token, store=store)
    bot_hub = TelegramBotHub(cfg, store, api)

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                loop.add_signal_handler(sig, stop_event.set)
            except (NotImplementedError, RuntimeError):
                pass

    async def _run_bot() -> None:
        await bot_hub.run_polling(stop_event=stop_event)

    tasks: list[asyncio.Task[None]] = [
        asyncio.create_task(
            run_with_leader_election(_run_bot, stop_event=stop_event),
            name="telegram-bot-leader",
        )
    ]

    runtime = None
    if with_http:
        mcp, runtime = create_mcp_server(cfg, store, api, transport_mode="http")
        logger.info("Starting shared MCP Streamable HTTP server at http://%s:%d/mcp", host, port)
        tasks.append(
            asyncio.create_task(
                mcp.run_streamable_http_async(host=host, port=port),
                name="mcp-streamable-http",
            )
        )

    logger.info("Telegram MCP Hub Daemon running (PID %d)...", os.getpid())
    try:
        await stop_event.wait()
    finally:
        logger.info("Shutting down Telegram MCP Hub Daemon...")
        stop_event.set()
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if runtime is not None:
            await runtime.shutdown()
        pid_file.unlink(missing_ok=True)
