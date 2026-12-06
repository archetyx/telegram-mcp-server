"""Cross-platform atomic OS file-lock leader election with automatic failover.

Ensures that only ONE process on a machine runs Telegram Bot long-polling at any
moment, while any standby MCP server process seamlessly takes over leadership if
the previous leader exits or crashes (OS kernel releases flock automatically).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from pathlib import Path
from typing import Awaitable, Callable

from .config import get_lock_path

logger = logging.getLogger(__name__)


class LeaderElector:
    """Non-blocking cross-platform OS file lock for Bot leader election."""

    def __init__(self, lock_path: Path | None = None):
        self.lock_path = Path(lock_path) if lock_path else get_lock_path()
        self.meta_path = Path(f"{self.lock_path}.meta")
        self._fd: int | None = None
        self.is_leader: bool = False

    def try_acquire(self) -> bool:
        """Attempt to acquire exclusive leadership without blocking."""
        if self.is_leader and self._fd is not None:
            return True

        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_CREAT | os.O_RDWR
        fd = os.open(str(self.lock_path), flags, 0o600)
        try:
            if os.name == "nt":
                import msvcrt

                # Lock 1 byte at offset 0 non-blockingly
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False

        # Leadership acquired! Write metadata starting at byte 1 (leaving byte 0 for Windows lock)
        # and also mirror to unlocked sidecar so Windows readers never hit mandatory lock errors.
        info = json.dumps({"pid": os.getpid(), "acquired_at": time.time()})
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            os.ftruncate(fd, 0)
            os.write(fd, (" " + info).encode("utf-8"))
        except OSError:
            pass
        try:
            self.meta_path.write_text(info, encoding="utf-8")
        except OSError:
            pass

        self._fd = fd
        self.is_leader = True
        return True

    def read_leader_info(self) -> dict[str, object] | None:
        """Read current lock owner metadata for diagnostics (safe under Windows mandatory byte-0 lock)."""
        if self.meta_path.exists():
            try:
                raw_meta = self.meta_path.read_text(encoding="utf-8").strip()
                if raw_meta:
                    data = json.loads(raw_meta)
                    if isinstance(data, dict):
                        return data
            except Exception:
                pass
        if not self.lock_path.exists():
            return None
        try:
            with open(self.lock_path, "rb") as fh:
                fh.seek(1)
                raw = fh.read().decode("utf-8", errors="replace").strip()
            if not raw:
                return None
            data = json.loads(raw)
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def release(self) -> None:
        """Release exclusive leadership lock."""
        if self._fd is None:
            self.is_leader = False
            return
        fd = self._fd
        self._fd = None
        self.is_leader = False
        try:
            self.meta_path.unlink(missing_ok=True)
        except OSError:
            pass
        try:
            if os.name == "nt":
                import msvcrt

                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            try:
                os.close(fd)
            except OSError:
                pass


async def run_with_leader_election(
    run_leader_fn: Callable[[], Awaitable[None]],
    *,
    lock_path: Path | None = None,
    retry_interval: float = 2.5,
    stop_event: asyncio.Event | None = None,
) -> None:
    """Continuously attempt to become leader and run `run_leader_fn` until cancelled.

    If another process holds leadership, this coroutine waits quietly in standby
    and automatically takes over the moment leadership becomes free.
    """
    elector = LeaderElector(lock_path)
    announced_standby = False

    try:
        while stop_event is None or not stop_event.is_set():
            if elector.try_acquire():
                announced_standby = False
                logger.info("Acquired Telegram Bot leadership (PID %d)", os.getpid())
                try:
                    await run_leader_fn()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.error("Leader loop exited with error: %s", exc, exc_info=True)
                    await asyncio.sleep(retry_interval)
                finally:
                    elector.release()
                    logger.info("Released Telegram Bot leadership (PID %d)", os.getpid())
            else:
                if not announced_standby:
                    info = elector.read_leader_info()
                    owner_pid = info.get("pid") if info else "unknown"
                    logger.info(
                        "Telegram Bot already running in leader PID %s; entering standby failover mode",
                        owner_pid,
                    )
                    announced_standby = True
                if stop_event is not None:
                    try:
                        await asyncio.wait_for(stop_event.wait(), timeout=retry_interval)
                    except asyncio.TimeoutError:
                        pass
                else:
                    await asyncio.sleep(retry_interval)
    finally:
        elector.release()
