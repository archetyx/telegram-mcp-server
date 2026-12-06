"""Tests for SQLite WAL StateStore, causal question matching, polls, and queued pending messages."""

from __future__ import annotations

import os
import time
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


def test_causal_question_routing_prevents_stale_message_hijack(tmp_path: Path):
    store = StateStore(tmp_path / "state.db")
    store.upsert_session("s1", chat_id="1001", pid=os.getpid())

    # Stale message arrives BEFORE `telegram_ask` is sent!
    store.enqueue_message("s1", "stale old message from 5 mins ago")
    # Also an answer targeted to a DIFFERENT question `q_other`
    store.enqueue_message("s1", "wrong question answer", reply_to_question_id="q_other")
    time.sleep(0.02)

    asked_at = time.time()
    # Popping for `q_current` with `min_created_at=asked_at` MUST NOT consume the stale or wrong-question messages!
    assert store.pop_inbox("s1", question_id="q_current", min_created_at=asked_at) is None
    assert store.count_pending("s1") == 2

    # Now user sends a fresh plain-text reply after `asked_at` -> matched cleanly!
    time.sleep(0.01)
    store.enqueue_message("s1", "fresh direct answer")
    ans = store.pop_inbox("s1", question_id="q_current", min_created_at=asked_at)
    assert ans is not None and ans.content == "fresh direct answer"

    # And `q_other` still gets its own targeted answer!
    ans_other = store.pop_inbox("s1", question_id="q_other")
    assert ans_other is not None and ans_other.content == "wrong question answer"

    # General batch pop drains remaining stale message
    batch = store.pop_inbox_batch("s1")
    assert len(batch) == 1 and batch[0].content == "stale old message from 5 mins ago"
    assert store.count_pending("s1") == 0


def test_multiselect_polls_and_actions(tmp_path: Path):
    store = StateStore(tmp_path / "state.db")
    store.upsert_session("s1", chat_id="1001", pid=os.getpid())

    store.create_action("act1", "s1", "Run tests", "pytest -q", ttl_seconds=60)
    rec, err = store.consume_action("act1")
    assert err == "" and rec is not None and rec.command == "pytest -q"
    assert store.consume_action("act1")[1] == "already_executed"

    store.create_action("act_old", "s1", "Expired", "noop", ttl_seconds=-10)
    assert store.consume_action("act_old")[1] == "expired"

    # Multi-select poll lifecycle
    store.create_poll(
        "q_multi",
        "s1",
        [
            {"label": "Web", "value": "web", "text": "Web Frontend"},
            {"label": "API", "value": "api", "text": "Backend API"},
            {"label": "Docs", "value": "docs", "text": "Documentation"},
        ],
    )
    # Submitting with 0 selected returns empty_selection without consuming
    sub_empty, err_empty = store.submit_poll("q_multi")
    assert sub_empty is None and err_empty == "empty_selection"

    st1, _ = store.toggle_poll_option("q_multi", 0)
    assert st1["selected"] == [0]
    st2, _ = store.toggle_poll_option("q_multi", 2)
    assert st2["selected"] == [0, 2]
    # Toggle index 0 off again -> only [2] remains
    st3, _ = store.toggle_poll_option("q_multi", 0)
    assert st3["selected"] == [2]
    st4, _ = store.toggle_poll_option("q_multi", 1)
    assert st4["selected"] == [1, 2]

    final, err_sub = store.submit_poll("q_multi")
    assert err_sub == "" and [c["value"] for c in final["chosen"]] == ["api", "docs"]
    # Second submit rejected
    assert store.submit_poll("q_multi")[1] == "already_submitted"


def test_message_routes_and_queued_pending_messages(tmp_path: Path):
    store = StateStore(tmp_path / "state.db")
    store.record_message_route(999, "chat1", "s1", question_id="q_7")
    route = store.lookup_message_route(999, "chat1")
    assert route is not None and route.session_id == "s1" and route.question_id == "q_7"

    store.set_active_session("u1", "s1")
    assert store.get_active_session("u1") == "s1"

    # Rapid multi-message burst queues without overwriting first message!
    assert store.append_pending_message("u1", {"content": "check this bug"}) == 1
    assert store.append_pending_message("u1", {"content": "[photo] screenshot.jpg"}) == 2
    popped = store.pop_pending_messages("u1")
    assert [m["content"] for m in popped] == ["check this bug", "[photo] screenshot.jpg"]
    assert store.pop_pending_messages("u1") == []


def test_liveness_and_find_reusable_session(tmp_path: Path):
    store = StateStore(tmp_path / "state.db")
    store.upsert_session("live-mcp", pid=os.getpid(), status="waiting")
    store.upsert_session("dead-mcp", pid=9999999, status="running")

    marked = store.refresh_liveness(stale_seconds=90)
    assert "dead-mcp" in marked and "live-mcp" not in marked
    assert store.prune_offline() == 1
    assert store.get_session("dead-mcp") is None

    proj = str((tmp_path / "videos").resolve())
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
