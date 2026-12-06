"""Entry point for running Telegram MCP Server (`python -m telegram_mcp_server`)."""

from __future__ import annotations

import asyncio
import logging
import sys

from .bot import TelegramBotHub
from .config import Settings, load_settings
from .daemon import configure_logging
from .leader import run_with_leader_election
from .server import create_mcp_server
from .storage import StateStore
from .telegram_api import TelegramClient

logger = logging.getLogger(__name__)


async def run_mcp_server(
    *,
    transport: str = "stdio",
    host: str = "127.0.0.1",
    port: int = 8765,
    enable_bot: bool = True,
    settings: Settings | None = None,
) -> None:
    """Run MCP server (stdio or streamable-http) alongside resilient Bot leader election."""
    cfg = settings or load_settings()
    configure_logging(
        to_stderr=True,
        extra_secrets=(cfg.bot_token,) if cfg.bot_token else (),
    )
    store = StateStore()
    api = TelegramClient(cfg.bot_token, store=store, proxy_url=cfg.proxy_url)
    mcp, runtime = create_mcp_server(cfg, store, api, transport_mode=transport)

    stop_event = asyncio.Event()
    bot_task: asyncio.Task[None] | None = None

    if enable_bot and cfg.bot_token and cfg.primary_chat_id:
        try:
            cfg.validate()
            bot_hub = TelegramBotHub(cfg, store, api)

            async def _leader_fn() -> None:
                await bot_hub.run_polling(stop_event=stop_event)

            bot_task = asyncio.create_task(
                run_with_leader_election(_leader_fn, stop_event=stop_event),
                name="telegram-bot-failover",
            )
        except ValueError as exc:
            logger.error("Telegram Bot polling disabled due to security check: %s", exc)
    elif enable_bot:
        logger.warning(
            "Telegram credentials not configured; MCP server started without Telegram Bot polling. "
            "Run `telegram-mcp-server setup`."
        )

    try:
        if transport == "http":
            logger.info("Starting MCP Streamable HTTP server on http://%s:%d/mcp", host, port)
            await mcp.run_streamable_http_async(host=host, port=port)
        else:
            logger.info("Starting MCP stdio server...")
            await mcp.run_stdio_async()
    finally:
        stop_event.set()
        if bot_task is not None:
            bot_task.cancel()
            try:
                await bot_task
            except asyncio.CancelledError:
                pass
        await runtime.shutdown()


def main() -> None:
    from .cli import main as cli_main

    cli_main()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
