"""Tests for cross-platform OS file-lock leader election & automatic failover."""

from __future__ import annotations

import asyncio
from pathlib import Path

from telegram_mcp_server.leader import LeaderElector, run_with_leader_election


def test_leader_elector_exclusivity_and_release(tmp_path: Path):
    lock_file = tmp_path / "bot.lock"
    e1 = LeaderElector(lock_file)
    e2 = LeaderElector(lock_file)

    assert e1.try_acquire() is True
    assert e2.try_acquire() is False
    info = e2.read_leader_info()
    assert info is not None and isinstance(info["pid"], int)

    e1.release()
    assert e2.try_acquire() is True
    e2.release()


async def test_automatic_failover_when_leader_exits(tmp_path: Path):
    lock_file = tmp_path / "bot.lock"
    leader1 = LeaderElector(lock_file)
    assert leader1.try_acquire() is True

    took_over = asyncio.Event()
    stop_event = asyncio.Event()

    async def standby_leader_fn() -> None:
        took_over.set()
        stop_event.set()

    task = asyncio.create_task(
        run_with_leader_election(
            standby_leader_fn,
            lock_path=lock_file,
            retry_interval=0.05,
            stop_event=stop_event,
        )
    )

    await asyncio.sleep(0.12)
    assert not took_over.is_set()

    # Leader 1 exits -> Standby immediately acquires leadership!
    leader1.release()
    await asyncio.wait_for(took_over.wait(), timeout=2.0)
    await asyncio.wait_for(task, timeout=2.0)
    assert took_over.is_set()
