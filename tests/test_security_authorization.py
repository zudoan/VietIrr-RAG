from __future__ import annotations

import json
import logging
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from viirr_api.app import create_app
from viirr_api.conversation_store import ConversationStore

RESULTS_PATH = ROOT / "productization_outputs" / "PRODUCT_HARDENING_MULTIAGENT" / "security_test_results.jsonl"
_RECORDED_RESULTS: list[dict[str, Any]] = []


def _record(case_id: str, name: str, status: str, detail: str) -> None:
    _RECORDED_RESULTS.append(
        {
            "case_id": case_id,
            "name": name,
            "status": status,
            "detail": detail,
        }
    )


@pytest.fixture(scope="module", autouse=True)
def _flush_security_results():
    _RECORDED_RESULTS.clear()
    yield
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with RESULTS_PATH.open("w", encoding="utf-8") as fh:
        for item in _RECORDED_RESULTS:
            fh.write(json.dumps(item, ensure_ascii=False) + "\n")


@pytest.fixture()
def isolated_client(tmp_path: Path):
    app = create_app()
    with TestClient(app) as client:
        # Isolate conversation store to tmp_path so tests never touch workspace data/
        app.state.r6_service.conversation_store = ConversationStore(tmp_path / "conversations.sqlite")
        yield client, app


def test_01_missing_token_get(isolated_client) -> None:
    client, _ = isolated_client
    created = client.post("/api/v1/conversations").json()
    cid = created["conversation_id"]

    resp = client.get(f"/api/v1/conversations/{cid}")
    assert resp.status_code == 401
    _record("SEC-01", "missing_token_get", "PASS", f"GET without token returned {resp.status_code}")


def test_02_wrong_token_get(isolated_client) -> None:
    client, _ = isolated_client
    created = client.post("/api/v1/conversations").json()
    cid = created["conversation_id"]

    resp = client.get(
        f"/api/v1/conversations/{cid}",
        headers={"X-Session-Token": "wrong-token-value"},
    )
    assert resp.status_code == 403
    _record("SEC-02", "wrong_token_get", "PASS", f"GET with wrong token returned {resp.status_code}")


def test_03_missing_token_delete(isolated_client) -> None:
    client, _ = isolated_client
    created = client.post("/api/v1/conversations").json()
    cid = created["conversation_id"]

    resp = client.delete(f"/api/v1/conversations/{cid}")
    assert resp.status_code == 401
    _record("SEC-03", "missing_token_delete", "PASS", f"DELETE without token returned {resp.status_code}")


def test_04_wrong_token_delete(isolated_client) -> None:
    client, _ = isolated_client
    created = client.post("/api/v1/conversations").json()
    cid = created["conversation_id"]

    resp = client.delete(
        f"/api/v1/conversations/{cid}",
        headers={"X-Session-Token": "wrong-token-value"},
    )
    assert resp.status_code == 403
    _record("SEC-04", "wrong_token_delete", "PASS", f"DELETE with wrong token returned {resp.status_code}")


def test_05_missing_token_qa_followup(isolated_client) -> None:
    client, _ = isolated_client
    created = client.post("/api/v1/conversations").json()
    cid = created["conversation_id"]

    resp = client.post(
        "/api/v1/qa",
        json={"question": "Trong đó có những hồ nào?", "conversation_id": cid},
    )
    assert resp.status_code == 401
    _record("SEC-05", "missing_token_qa_followup", "PASS", f"QA follow-up without token returned {resp.status_code}")


def test_06_wrong_token_qa_followup_and_store_fail_closed(isolated_client, tmp_path: Path) -> None:
    client, _ = isolated_client
    created = client.post("/api/v1/conversations").json()
    cid = created["conversation_id"]

    resp = client.post(
        "/api/v1/qa",
        headers={"X-Session-Token": "bad-token-123"},
        json={"question": "Trong đó có những hồ nào?", "conversation_id": cid},
    )
    assert resp.status_code == 403

    # Also verify ConversationStore fails closed on None, empty, and wrong tokens for all methods
    store = ConversationStore(tmp_path / "direct_store.sqlite")
    scid, stok = store.create_conversation()
    for bad in (None, "", "   ", "wrong-token"):
        with pytest.raises(PermissionError):
            store.get_state(scid, session_token=bad)
        with pytest.raises(PermissionError):
            store.append_turn(
                conversation_id=scid,
                session_token=bad,
                user_question="Q",
                resolved_query=None,
                assistant_answer="A",
                response_type="ANSWER",
                doc_ids=[],
                active_doc_id=None,
                active_doc_title=None,
                active_entity=None,
                active_topic=None,
            )
        with pytest.raises(PermissionError):
            store.clear_conversation(scid, session_token=bad)
    assert store.get_state(scid, session_token=stok).turns == []
    _record("SEC-06", "wrong_token_qa_followup", "PASS", "QA wrong token returned 403; store fails closed on None/empty/wrong")


def test_07_authorized_read(isolated_client) -> None:
    client, _ = isolated_client
    created = client.post("/api/v1/conversations").json()
    cid, tok = created["conversation_id"], created["session_token"]

    r_x = client.get(f"/api/v1/conversations/{cid}", headers={"X-Session-Token": tok})
    assert r_x.status_code == 200
    assert r_x.json()["conversation_id"] == cid

    r_bearer = client.get(f"/api/v1/conversations/{cid}", headers={"Authorization": f"Bearer {tok}"})
    assert r_bearer.status_code == 200
    assert r_bearer.json()["conversation_id"] == cid
    _record("SEC-07", "authorized_read", "PASS", "Authorized GET succeeded with X-Session-Token and Bearer")


def test_08_authorized_write_and_single_turn_compat(isolated_client, monkeypatch: pytest.MonkeyPatch) -> None:
    client, app = isolated_client
    created = client.post("/api/v1/conversations").json()
    cid, tok = created["conversation_id"], created["session_token"]

    # Authorized multi-turn QA follow-up (triggers clarification branch before GPU init, writes turn)
    resp = client.post(
        "/api/v1/qa",
        headers={"X-Session-Token": tok},
        json={"question": "Trong đó có những hồ nào?", "conversation_id": cid},
    )
    assert resp.status_code == 200
    assert resp.json()["conversation_id"] == cid
    assert resp.json()["response_type"] == "CLARIFICATION_NEEDED"

    # Verify turn was persisted and readable by owner
    state = client.get(f"/api/v1/conversations/{cid}", headers={"X-Session-Token": tok}).json()
    assert len(state["turns"]) == 2

    # Single-turn QA without conversation_id remains backward-compatible (no token required)
    monkeypatch.setattr(
        app.state.r6_service,
        "ask",
        lambda question, **kwargs: {
            "request_id": "req-single",
            "trace_id": "req-single",
            "answer": "Single-turn OK",
            "pipeline": "r6",
            "generation_model": "mock",
            "corpus_version": "v1",
            "verification": {"mode": "off", "status": "NOT_RUN"},
            "correction": {"mode": "off", "status": "NOT_RUN"},
            "citations": [],
            "timing_ms": {"total": 1.0},
            "trace": {},
        },
    )
    single_resp = client.post("/api/v1/qa", json={"question": "Quyết định 740 quy định gì?"})
    assert single_resp.status_code == 200
    assert single_resp.json()["answer"] == "Single-turn OK"
    _record("SEC-08", "authorized_write", "PASS", "Authorized QA write persisted turn; single-turn QA backward-compatible")


def test_09_authorized_delete(isolated_client) -> None:
    client, _ = isolated_client
    created = client.post("/api/v1/conversations").json()
    cid, tok = created["conversation_id"], created["session_token"]

    resp = client.delete(f"/api/v1/conversations/{cid}", headers={"X-Session-Token": tok})
    assert resp.status_code == 200
    assert resp.json() == {"conversation_id": cid, "cleared": True}
    _record("SEC-09", "authorized_delete", "PASS", "Authorized DELETE cleared conversation with 200")


def test_10_two_simultaneous_sessions(isolated_client) -> None:
    client, app = isolated_client
    c1 = client.post("/api/v1/conversations").json()
    c2 = client.post("/api/v1/conversations").json()
    assert c1["conversation_id"] != c2["conversation_id"]
    assert c1["session_token"] != c2["session_token"]

    store = app.state.r6_service.conversation_store
    store.append_turn(
        conversation_id=c1["conversation_id"],
        session_token=c1["session_token"],
        user_question="Q session 1",
        resolved_query=None,
        assistant_answer="A session 1",
        response_type="ANSWER",
        doc_ids=["DOC_1"],
        active_doc_id="DOC_1",
        active_doc_title="Tài liệu 1",
        active_entity="Hồ A",
        active_topic="Chủ đề 1",
    )
    store.append_turn(
        conversation_id=c2["conversation_id"],
        session_token=c2["session_token"],
        user_question="Q session 2",
        resolved_query=None,
        assistant_answer="A session 2",
        response_type="ANSWER",
        doc_ids=["DOC_2"],
        active_doc_id="DOC_2",
        active_doc_title="Tài liệu 2",
        active_entity="Cống B",
        active_topic="Chủ đề 2",
    )

    s1 = client.get(f"/api/v1/conversations/{c1['conversation_id']}", headers={"X-Session-Token": c1["session_token"]}).json()
    s2 = client.get(f"/api/v1/conversations/{c2['conversation_id']}", headers={"X-Session-Token": c2["session_token"]}).json()
    assert s1["active_doc_id"] == "DOC_1" and s1["turns"][0]["content"] == "Q session 1"
    assert s2["active_doc_id"] == "DOC_2" and s2["turns"][0]["content"] == "Q session 2"
    _record("SEC-10", "two_simultaneous_sessions", "PASS", "Two sessions maintain completely isolated state and turns")


def test_11_cross_session_attempt(isolated_client) -> None:
    client, _ = isolated_client
    c1 = client.post("/api/v1/conversations").json()
    c2 = client.post("/api/v1/conversations").json()

    r_get = client.get(
        f"/api/v1/conversations/{c1['conversation_id']}",
        headers={"X-Session-Token": c2["session_token"]},
    )
    r_del = client.delete(
        f"/api/v1/conversations/{c1['conversation_id']}",
        headers={"X-Session-Token": c2["session_token"]},
    )
    r_qa = client.post(
        "/api/v1/qa",
        headers={"X-Session-Token": c2["session_token"]},
        json={"question": "Trong đó có gì?", "conversation_id": c1["conversation_id"]},
    )
    assert r_get.status_code == 403
    assert r_del.status_code == 403
    assert r_qa.status_code == 403
    _record("SEC-11", "cross_session_attempt", "PASS", "Cross-session GET, DELETE, and QA all denied with 403")


def test_12_sqlite_restart_persistence_and_legacy_fail_closed(tmp_path: Path) -> None:
    db_path = tmp_path / "restart.sqlite"
    store1 = ConversationStore(db_path)
    cid, tok = store1.create_conversation()
    store1.append_turn(
        conversation_id=cid,
        session_token=tok,
        user_question="Hồ Hòa Bình có dung tích bao nhiêu?",
        resolved_query=None,
        assistant_answer="Dung tích 9.8 tỷ m3.",
        response_type="ANSWER",
        doc_ids=["DOC_HB"],
        active_doc_id="DOC_HB",
        active_doc_title="Quy trình vận hành",
        active_entity="Hồ Hòa Bình",
        active_topic="Dung tích hồ Hòa Bình",
    )

    # Verify raw token is NOT stored in SQLite (SHA-256 hex digest is stored instead)
    with sqlite3.connect(str(db_path)) as conn:
        stored_tok = conn.execute(
            "SELECT session_token FROM conversations WHERE conversation_id = ?",
            (cid,),
        ).fetchone()[0]
        assert stored_tok != tok
        assert len(stored_tok) == 64

        # Insert legacy unhashed / empty-token rows to verify fail-closed behavior
        conn.execute(
            "INSERT INTO conversations (conversation_id, session_token, created_at, updated_at) VALUES (?, ?, ?, ?)",
            ("legacy-empty", "", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
        )
        conn.execute(
            "INSERT INTO conversations (conversation_id, session_token, created_at, updated_at) VALUES (?, ?, ?, ?)",
            ("legacy-plaintext", "plain-legacy-tok", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
        )

    # Simulate process restart with a fresh ConversationStore instance
    store2 = ConversationStore(db_path)
    state = store2.get_state(cid, session_token=tok)
    assert state.active_entity == "Hồ Hòa Bình"
    assert len(state.turns) == 2
    assert state.session_token == ""

    with pytest.raises(PermissionError):
        store2.get_state("legacy-empty", session_token="")
    with pytest.raises(PermissionError):
        store2.get_state("legacy-plaintext", session_token="plain-legacy-tok")
    _record("SEC-12", "sqlite_restart_persistence", "PASS", "Hashed token persists across restart; legacy rows fail closed")


def test_13_reset_clear(isolated_client) -> None:
    client, app = isolated_client
    created = client.post("/api/v1/conversations").json()
    cid, tok = created["conversation_id"], created["session_token"]

    app.state.r6_service.conversation_store.append_turn(
        conversation_id=cid,
        session_token=tok,
        user_question="Tìm QĐ 740",
        resolved_query=None,
        assistant_answer="Đã tìm thấy QĐ 740",
        response_type="DOCUMENT_RESULTS",
        doc_ids=["DOC_740"],
        active_doc_id="DOC_740",
        active_doc_title="QĐ 740",
        active_entity="Hồ Sơn La",
        active_topic="QĐ 740",
    )
    r_del = client.delete(f"/api/v1/conversations/{cid}", headers={"X-Session-Token": tok})
    assert r_del.status_code == 200

    r_get = client.get(f"/api/v1/conversations/{cid}", headers={"X-Session-Token": tok})
    assert r_get.status_code == 200
    body = r_get.json()
    assert body["turns"] == []
    assert body["active_doc_id"] is None
    assert body["active_entity"] is None
    assert body["active_topic"] is None
    _record("SEC-13", "reset_clear", "PASS", "Authorized DELETE resets turns and active context while keeping session")


def test_14_token_not_in_url_and_not_in_errors_or_logs(isolated_client, caplog: pytest.LogCaptureFixture) -> None:
    client, _ = isolated_client
    created = client.post("/api/v1/conversations").json()
    cid, tok = created["conversation_id"], created["session_token"]

    # 1. URL query parameter must never be accepted
    r_get_qs = client.get(f"/api/v1/conversations/{cid}?session_token={tok}")
    r_del_qs = client.delete(f"/api/v1/conversations/{cid}?session_token={tok}")
    r_qa_qs = client.post(
        f"/api/v1/qa?session_token={tok}",
        json={"question": "Trong đó có gì?", "conversation_id": cid},
    )
    assert r_get_qs.status_code == 401
    assert r_del_qs.status_code == 401
    assert r_qa_qs.status_code == 401

    # 2. Frontend api.ts must not put session_token in URL query parameters
    api_ts = (ROOT / "frontend" / "src" / "api.ts").read_text(encoding="utf-8")
    assert "?session_token=" not in api_ts
    assert "X-Session-Token" in api_ts

    # 3. Token must never appear in error responses, GET responses, or logs
    with caplog.at_level(logging.DEBUG):
        r_wrong = client.get(
            f"/api/v1/conversations/{cid}",
            headers={"X-Session-Token": "secret-wrong-tok-xyz"},
        )
        r_ok = client.get(f"/api/v1/conversations/{cid}", headers={"X-Session-Token": tok})
        assert "secret-wrong-tok-xyz" not in r_wrong.text
        assert tok not in r_ok.text
        assert tok not in r_get_qs.text
        assert tok not in r_del_qs.text
        assert tok not in r_qa_qs.text
        assert tok not in caplog.text
        assert "secret-wrong-tok-xyz" not in caplog.text

    _record("SEC-14", "token_not_in_url_or_logs", "PASS", "Query param tokens rejected; token absent from api.ts URLs, errors, and logs")
