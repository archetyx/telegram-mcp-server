"""Tests for SQLite WAL StateStore."""

from __future__ import annotations

import os
from pathlib import Path

from telegram_mcp_server.storage import StateStore


def test_session_crud_alias_and_resolution(tmp_path: Path):
    store = StateStore(tmp_path / "state.db")
    proj = tmp_path / "my-webapp"
    proj.mkdir()

    s1 = store.upsert_session(
        "agy-webapp-a1b2",
        client_type="antigravity-app",
        project_path=str(proj),
        chat_id="1001",
        pid=os.getpid(),
        status="running",
        current_task="Inspect auth flow",
    )
    assert s1.session_id == "agy-webapp-a1b2"
    assert s1.is_desktop_client is True

    # Alias and unique prefix/suffix resolution
    ok, alias = store.set_alias("agy-webapp-a1b2", "web")
    assert ok and alias == "web"
    assert store.resolve_session("web").session_id == "agy-webapp-a1b2"
    assert store.resolve_session("a1b2").session_id == "agy-webapp-a1b2"
    assert store.resolve_session("agy-web").session_id == "agy-webapp-a1b2"

    # Duplicate alias rejected
    store.upsert_session(
        "claude-api-c3d4", client_type="claude-code", chat_id="1001", pid=os.getpid()
    )
    ok2, err = store.set_alias("claude-api-c3d4", "web")
    assert not ok2
    assert "already used" in err


def test_atomic_inbox_and_question_routing(tmp_path: Path):
    store = StateStore(tmp_path / "state.db")
    store.upsert_session("s1", chat_id="1001", pid=os.getpid())

    store.enqueue_message("s1", "general cmd")
    store.enqueue_message("s1", "option A", msg_type="choice", reply_to_question_id="q_123")
    assert store.count_pending("s1") == 2

    # Question-targeted pop prioritizes matching question_id
    ans = store.pop_inbox("s1", question_id="q_123")
    assert ans is not None
    assert ans.content == "option A"
    assert ans.reply_to_question_id == "q_123"
    assert store.count_pending("s1") == 1

    # Next pop gets remaining message; subsequent pop returns None
    msg2 = store.pop_inbox("s1")
    assert msg2 is not None and msg2.content == "general cmd"
    assert store.pop_inbox("s1") is None

    # clear_inbox
    store.enqueue_message("s1", "m1")
    store.enqueue_message("s1", "m2")
    assert store.clear_inbox("s1") == 2
    assert store.count_pending("s1") == 0


def test_actions_single_use_and_expiry(tmp_path: Path):
    store = StateStore(tmp_path / "state.db")
    store.upsert_session("s1", chat_id="1001", pid=os.getpid())

    store.create_action("act1", "s1", "Run tests", "pytest -q", ttl_seconds=60)
    rec, err = store.consume_action("act1")
    assert err == "" and rec is not None and rec.command == "pytest -q"

    # Second click rejected
    rec2, err2 = store.consume_action("act1")
    assert rec2 is None and err2 == "already_executed"

    # Expired action rejected
    store.create_action("act_old", "s1", "Expired", "noop", ttl_seconds=-10)
    rec3, err3 = store.consume_action("act_old")
    assert rec3 is None and err3 == "expired"


def test_message_routes_and_user_state(tmp_path: Path):
    store = StateStore(tmp_path / "state.db")
    store.record_message_route(999, "chat1", "s1", question_id="q_7")
    route = store.lookup_message_route(999, "chat1")
    assert route is not None
    assert route.session_id == "s1"
    assert route.question_id == "q_7"

    store.set_active_session("u1", "s1")
    assert store.get_active_session("u1") == "s1"

    store.set_pending_message("u1", {"content": "hello"})
    assert store.get_pending_message("u1")["content"] == "hello"
    store.set_pending_message("u1", None)
    assert store.get_pending_message("u1") is None


def test_liveness_and_prune_offline(tmp_path: Path):
    store = StateStore(tmp_path / "state.db")
    store.upsert_session("live-mcp", pid=os.getpid(), status="waiting")
    store.upsert_session("dead-mcp", pid=9999999, status="running")

    marked = store.refresh_liveness(stale_seconds=90)
    assert "dead-mcp" in marked
    assert "live-mcp" not in marked
    assert store.get_session("dead-mcp").status == "offline"
    assert store.get_session("live-mcp").status == "waiting"

    pruned = store.prune_offline()
    assert pruned == 1
    assert store.get_session("dead-mcp") is None
    assert store.get_session("live-mcp") is not None


def test_find_reusable_session_by_path(tmp_path: Path):
    store = StateStore(tmp_path / "state.db")
    proj = str((tmp_path / "videos").resolve())

    # Dead/offline session for same workspace + client_type IS reusable by a new PID
    store.upsert_session(
        "agy-app-videos-1111",
        client_type="antigravity-app",
        project_path=proj,
        pid=9999999,
        status="offline",
    )
    found = store.find_reusable_session_by_path(
        proj, client_type="antigravity-app", current_pid=os.getpid()
    )
    assert found is not None and found.session_id == "agy-app-videos-1111"

    # Different client_type is NOT mixed
    assert (
        store.find_reusable_session_by_path(
            proj, client_type="claude-code", current_pid=os.getpid()
        )
        is None
    )

    # Live session owned by a DIFFERENT alive PID (e.g. parent PID) is NOT hijacked
    store.upsert_session(
        "agy-app-videos-live",
        client_type="antigravity-app",
        project_path=proj,
        pid=os.getppid(),
        status="waiting",
    )
    store.delete_session("agy-app-videos-1111")
    assert (
        store.find_reusable_session_by_path(
            proj, client_type="antigravity-app", current_pid=os.getpid()
        )
        is None
    )

