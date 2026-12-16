from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from viirr_api.app import create_app
from viirr_api.conversation_resolver import resolve_conversational_query
from viirr_api.conversation_store import ConversationStore


def _append(
    store: ConversationStore,
    cid: str,
    tok: str,
    user_q: str,
    asst_a: str,
    *,
    resolved_query: str | None = None,
    response_type: str = "ANSWER",
    doc_ids: list[str] | None = None,
    active_doc_id: str | None = None,
    active_doc_title: str | None = None,
    active_entity: str | None = None,
    active_topic: str | None = None,
) -> None:
    store.append_turn(
        conversation_id=cid,
        session_token=tok,
        user_question=user_q,
        resolved_query=resolved_query,
        assistant_answer=asst_a,
        response_type=response_type,
        doc_ids=doc_ids or [],
        active_doc_id=active_doc_id,
        active_doc_title=active_doc_title,
        active_entity=active_entity,
        active_topic=active_topic,
    )


def test_conversation_store_persistence_clear_and_isolation(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path / "conv.sqlite", max_turns=3)
    cid1, tok1 = store.create_conversation()
    cid2, tok2 = store.create_conversation()
    assert cid1 != cid2 and tok1 != tok2

    _append(
        store,
        cid1,
        tok1,
        "Tìm Quyết định 740/QĐ-TTg",
        "Đã tìm thấy QĐ 740",
        response_type="DOCUMENT_RESULTS",
        doc_ids=["IRR_CP_2019_ee0bca33"],
        active_doc_id="IRR_CP_2019_ee0bca33",
        active_doc_title="Quy trình vận hành liên hồ chứa trên lưu vực sông Hồng",
        active_entity=None,
        active_topic="Quyết định 740/QĐ-TTg",
    )

    state1 = store.get_state(cid1, session_token=tok1)
    assert state1.active_doc_id == "IRR_CP_2019_ee0bca33"
    assert len(state1.turns) == 2

    # Cross-session isolation: tok2 cannot read, append, or clear cid1
    with pytest.raises(PermissionError):
        store.get_state(cid1, session_token=tok2)
    with pytest.raises(PermissionError):
        _append(store, cid1, tok2, "Hack", "Hack")
    with pytest.raises(PermissionError):
        store.clear_conversation(cid1, session_token=tok2)

    # Retention limit (max_turns=3 -> max 6 messages)
    for i in range(5):
        _append(
            store,
            cid1,
            tok1,
            f"Q{i}",
            f"A{i}",
            active_doc_id="IRR_CP_2019_ee0bca33",
            active_doc_title="Quy trình vận hành liên hồ chứa trên lưu vực sông Hồng",
            active_topic=f"Q{i}",
        )
    assert len(store.get_state(cid1, session_token=tok1).turns) == 6

    # Clear resets active state and messages
    store.clear_conversation(cid1, session_token=tok1)
    cleared = store.get_state(cid1, session_token=tok1)
    assert cleared.turns == []
    assert cleared.active_doc_id is None


def test_api_conversation_endpoints_and_isolation() -> None:
    app = create_app()
    with TestClient(app) as client:
        c1 = client.post("/api/v1/conversations").json()
        c2 = client.post("/api/v1/conversations").json()
        assert c1["conversation_id"] != c2["conversation_id"]

        # Cross-session access denied via X-Session-Token header
        denied = client.get(
            f"/api/v1/conversations/{c1['conversation_id']}",
            headers={"X-Session-Token": c2["session_token"]},
        )
        assert denied.status_code == 403

        # Authorized read succeeds
        ok = client.get(
            f"/api/v1/conversations/{c1['conversation_id']}",
            headers={"X-Session-Token": c1["session_token"]},
        )
        assert ok.status_code == 200
        assert ok.json()["conversation_id"] == c1["conversation_id"]

        # Clear own session succeeds via X-Session-Token header
        cleared = client.delete(
            f"/api/v1/conversations/{c1['conversation_id']}",
            headers={"X-Session-Token": c1["session_token"]},
        )
        assert cleared.status_code == 200
        assert cleared.json()["cleared"] is True


def test_scenario_1_same_doc_followup(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path / "s1.sqlite")
    cid, tok = store.create_conversation()

    # Turn 1: initial document lookup
    r1 = resolve_conversational_query("Tìm quy trình vận hành liên hồ chứa trên lưu vực sông Hồng", None)
    assert r1.clarification_question is None
    _append(
        store,
        cid,
        tok,
        "Tìm quy trình vận hành liên hồ chứa trên lưu vực sông Hồng",
        "Đã tìm thấy Quyết định 740/QĐ-TTg.",
        response_type="DOCUMENT_RESULTS",
        doc_ids=["IRR_CP_2019_ee0bca33"],
        active_doc_id="IRR_CP_2019_ee0bca33",
        active_doc_title="Quy trình vận hành liên hồ chứa trên lưu vực sông Hồng",
        active_entity="lưu vực sông Hồng",
        active_topic="Quy trình vận hành liên hồ chứa trên lưu vực sông Hồng",
    )

    # Turn 2: doc pronoun follow-up
    state = store.get_state(cid, session_token=tok)
    r2 = resolve_conversational_query("Trong đó có những hồ nào?", state)
    assert r2.context_used is True
    assert r2.topic_switched is False
    assert r2.next_active_doc_id == "IRR_CP_2019_ee0bca33"
    assert "lưu vực sông Hồng" in r2.resolved_query
    _append(
        store,
        cid,
        tok,
        "Trong đó có những hồ nào?",
        "Gồm hồ Sơn La, Hòa Bình, Thác Bà, Tuyên Quang.",
        resolved_query=r2.resolved_query,
        active_doc_id=r2.next_active_doc_id,
        active_doc_title=r2.next_active_doc_title,
        active_entity=r2.next_active_entity,
        active_topic=r2.next_active_topic,
    )

    # Turn 3: doc pronoun + specific entity inside the same doc must keep doc anchor
    state = store.get_state(cid, session_token=tok)
    r3 = resolve_conversational_query("Trong tài liệu đó, hồ Hòa Bình có mực nước dâng bình thường bao nhiêu?", state)
    assert r3.context_used is True
    assert r3.topic_switched is False
    assert r3.next_active_doc_id == "IRR_CP_2019_ee0bca33"
    assert r3.next_active_entity == "hồ Hòa Bình"


def test_scenario_2_same_entity_followup(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path / "s2.sqlite")
    cid, tok = store.create_conversation()

    r1 = resolve_conversational_query("Dung tích cuối vụ của hồ Suối Mỡ là bao nhiêu?", None)
    assert r1.next_active_entity == "hồ Suối Mỡ"
    _append(
        store,
        cid,
        tok,
        "Dung tích cuối vụ của hồ Suối Mỡ là bao nhiêu?",
        "Dung tích cuối vụ so với thiết kế là 65%.",
        active_doc_id="IRR_CTL_2019_lucnam",
        active_doc_title="Bản tin dự báo nguồn nước Lưu vực sông Lục Nam",
        active_entity=r1.next_active_entity,
        active_topic=r1.next_active_topic,
    )

    # Turn 2: short follow-up
    state = store.get_state(cid, session_token=tok)
    r2 = resolve_conversational_query("Còn dung tích chết thì sao?", state)
    assert r2.context_used is True
    assert "Lưu vực sông Lục Nam" in r2.resolved_query or "hồ Suối Mỡ" in r2.resolved_query
    _append(
        store,
        cid,
        tok,
        "Còn dung tích chết thì sao?",
        "Dung tích chết là 2,1 triệu m3.",
        resolved_query=r2.resolved_query,
        active_doc_id=r2.next_active_doc_id,
        active_doc_title=r2.next_active_doc_title,
        active_entity=r2.next_active_entity,
        active_topic=r2.next_active_topic,
    )

    # Turn 3: entity demonstrative
    state = store.get_state(cid, session_token=tok)
    r3 = resolve_conversational_query("Hồ đó nằm ở tỉnh nào?", state)
    assert r3.context_used is True
    assert "hồ Suối Mỡ" in r3.resolved_query


def test_scenario_3_pronoun_resolution(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path / "s3.sqlite")
    cid, tok = store.create_conversation()

    _append(
        store,
        cid,
        tok,
        "Thông số thiết kế cống Hàm Giang",
        "Cống Hàm Giang có 3 cửa.",
        active_doc_id="DOC_HAM_GIANG",
        active_doc_title="Hồ sơ kỹ thuật cống Hàm Giang",
        active_entity="cống Hàm Giang",
        active_topic="Thông số thiết kế cống Hàm Giang",
    )

    state = store.get_state(cid, session_token=tok)
    r2 = resolve_conversational_query("Nó có cao trình đáy bao nhiêu?", state)
    assert r2.context_used is True
    assert "cống Hàm Giang" in r2.resolved_query

    r3 = resolve_conversational_query("Cống này vận hành theo quy trình nào?", state)
    assert r3.context_used is True
    assert "cống Hàm Giang" in r3.resolved_query


def test_scenario_4_ambiguous_reference(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path / "s4.sqlite")
    cid, tok = store.create_conversation()

    _append(
        store,
        cid,
        tok,
        "Cho biết thông số cống Hàm Giang",
        "Cống Hàm Giang có 3 cửa.",
        active_doc_id="DOC_HG",
        active_doc_title="Hồ sơ cống Hàm Giang",
        active_entity="cống Hàm Giang",
        active_topic="cống Hàm Giang",
    )
    state = store.get_state(cid, session_token=tok)

    for q in ("So sánh hai cống đó", "Cả hai có cao trình giống nhau không?", "Những cống đó nằm ở đâu?"):
        res = resolve_conversational_query(q, state)
        assert res.clarification_question is not None
        assert res.context_used is False
        # Active state must remain preserved for follow-up clarification
        assert res.next_active_entity == "cống Hàm Giang"
        assert res.next_active_doc_id == "DOC_HG"


def test_scenario_5_topic_switching(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path / "s5.sqlite")
    cid, tok = store.create_conversation()

    _append(
        store,
        cid,
        tok,
        "Quy trình vận hành cống Hàm Giang",
        "Thông tin cống Hàm Giang.",
        active_doc_id="DOC_HG",
        active_doc_title="Quy trình vận hành cống Hàm Giang",
        active_entity="cống Hàm Giang",
        active_topic="cống Hàm Giang",
    )
    state = store.get_state(cid, session_token=tok)

    # Turn 2: explicit switch
    r2 = resolve_conversational_query("Thôi chuyển sang hồ Suối Mỡ", state)
    assert r2.topic_switched is True
    assert r2.context_used is False
    assert r2.next_active_doc_id is None
    assert r2.next_active_doc_title is None
    assert r2.next_active_entity == "hồ Suối Mỡ"
    _append(
        store,
        cid,
        tok,
        "Thôi chuyển sang hồ Suối Mỡ",
        "Hồ Suối Mỡ thuộc lưu vực sông Lục Nam.",
        active_doc_id=None,
        active_doc_title=None,
        active_entity=r2.next_active_entity,
        active_topic=r2.next_active_topic,
    )

    # Turn 3: pronoun now refers to new entity, NOT cống Hàm Giang
    state = store.get_state(cid, session_token=tok)
    r3 = resolve_conversational_query("Nó có dung tích bao nhiêu?", state)
    assert r3.context_used is True
    assert "hồ Suối Mỡ" in r3.resolved_query
    assert "Hàm Giang" not in r3.resolved_query


def test_scenario_6_multiple_entities_explicit_vs_ambiguous(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path / "s6.sqlite")
    cid, tok = store.create_conversation()

    # Turn 1: explicit two entities -> allowed, not ambiguous
    r1 = resolve_conversational_query("So sánh cống Hàm Giang và cống Lạc Quần", None)
    assert r1.clarification_question is None
    _append(
        store,
        cid,
        tok,
        "So sánh cống Hàm Giang và cống Lạc Quần",
        "Cống Hàm Giang có 3 cửa, cống Lạc Quần có 5 cửa.",
        active_entity=r1.next_active_entity,
        active_topic=r1.next_active_topic,
    )

    # Turn 2: vague "cả hai" -> asks clarification
    state = store.get_state(cid, session_token=tok)
    r2 = resolve_conversational_query("Cả hai có cùng năm xây dựng không?", state)
    assert r2.clarification_question is not None

    # Turn 3: explicit both entities with "cả hai" -> allowed
    r3 = resolve_conversational_query("So sánh cả hai cống Hàm Giang và cống Lạc Quần về năm xây dựng", state)
    assert r3.clarification_question is None


def test_scenario_7_clarification_then_answer(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path / "s7.sqlite")
    cid, tok = store.create_conversation()

    # Turn 1: pronoun with empty state -> clarification
    r1 = resolve_conversational_query("Trong đó có những hồ nào?", None)
    assert r1.clarification_question is not None
    _append(
        store,
        cid,
        tok,
        "Trong đó có những hồ nào?",
        r1.clarification_question,
        response_type="CLARIFICATION_NEEDED",
    )

    # Turn 2: user provides concrete document/basin
    state = store.get_state(cid, session_token=tok)
    r2 = resolve_conversational_query("Quy trình vận hành liên hồ chứa trên lưu vực sông Hồng", state)
    assert r2.clarification_question is None
    _append(
        store,
        cid,
        tok,
        "Quy trình vận hành liên hồ chứa trên lưu vực sông Hồng",
        "Đã tìm thấy Quyết định 740/QĐ-TTg.",
        response_type="DOCUMENT_RESULTS",
        active_doc_id="IRR_CP_2019_ee0bca33",
        active_doc_title="Quy trình vận hành liên hồ chứa trên lưu vực sông Hồng",
        active_entity="lưu vực sông Hồng",
        active_topic="Quy trình vận hành liên hồ chứa trên lưu vực sông Hồng",
    )

    # Turn 3: follow-up now resolves cleanly
    state = store.get_state(cid, session_token=tok)
    r3 = resolve_conversational_query("Trong đó có hồ Hòa Bình không?", state)
    assert r3.clarification_question is None
    assert r3.context_used is True
    assert "lưu vực sông Hồng" in r3.resolved_query


def test_scenario_8_reset_via_command_and_api(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path / "s8.sqlite")
    cid, tok = store.create_conversation()

    _append(
        store,
        cid,
        tok,
        "Thông số hồ Suối Mỡ",
        "Dung tích 10 triệu m3.",
        active_doc_id="DOC_SM",
        active_doc_title="Bản tin sông Lục Nam",
        active_entity="hồ Suối Mỡ",
        active_topic="hồ Suối Mỡ",
    )
    state = store.get_state(cid, session_token=tok)

    # Turn 2: text reset command clears next_active_*
    r_reset = resolve_conversational_query("Làm mới hội thoại", state)
    assert r_reset.topic_switched is True
    assert r_reset.next_active_doc_id is None
    assert r_reset.next_active_doc_title is None
    assert r_reset.next_active_entity is None
    assert r_reset.next_active_topic is None
    assert r_reset.clarification_question is not None

    # Turn 3: after store clear, pronoun asks clarification
    store.clear_conversation(cid, session_token=tok)
    cleared_state = store.get_state(cid, session_token=tok)
    r3 = resolve_conversational_query("Nó có dung tích bao nhiêu?", cleared_state)
    assert r3.clarification_question is not None


def test_scenario_9_two_independent_sessions(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path / "s9.sqlite")
    cid1, tok1 = store.create_conversation()
    cid2, tok2 = store.create_conversation()

    _append(
        store,
        cid1,
        tok1,
        "Cống Hàm Giang",
        "Cống Hàm Giang ở Trà Vinh.",
        active_doc_id="DOC_HG",
        active_doc_title="Tài liệu cống Hàm Giang",
        active_entity="cống Hàm Giang",
        active_topic="cống Hàm Giang",
    )
    _append(
        store,
        cid2,
        tok2,
        "Hồ Suối Mỡ",
        "Hồ Suối Mỡ ở Bắc Giang.",
        active_doc_id="DOC_SM",
        active_doc_title="Tài liệu hồ Suối Mỡ",
        active_entity="hồ Suối Mỡ",
        active_topic="hồ Suối Mỡ",
    )

    s1 = store.get_state(cid1, session_token=tok1)
    s2 = store.get_state(cid2, session_token=tok2)

    r1 = resolve_conversational_query("Nó có dung tích hoặc khẩu độ bao nhiêu?", s1)
    r2 = resolve_conversational_query("Nó có dung tích hoặc khẩu độ bao nhiêu?", s2)

    assert "cống Hàm Giang" in r1.resolved_query
    assert "Suối Mỡ" not in r1.resolved_query
    assert "hồ Suối Mỡ" in r2.resolved_query
    assert "Hàm Giang" not in r2.resolved_query


def test_scenario_10_wrong_previous_assistant_answer_never_used_as_proof(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path / "s10.sqlite")
    cid, tok = store.create_conversation()

    # Deliberately wrong / hallucinated prior assistant answer
    wrong_answer = "Hồ Suối Mỡ đạt dung tích 999% và cao trình đỉnh đập 888m."
    _append(
        store,
        cid,
        tok,
        "Hồ Suối Mỡ có dung tích bao nhiêu?",
        wrong_answer,
        active_doc_id="DOC_SM",
        active_doc_title="Bản tin dự báo nguồn nước Lưu vực sông Lục Nam",
        active_entity="hồ Suối Mỡ",
        active_topic="Hồ Suối Mỡ có dung tích bao nhiêu?",
    )
    state = store.get_state(cid, session_token=tok)

    # Turn 2: user refers to prior assistant answer
    r2 = resolve_conversational_query("Như bạn vừa nói, số liệu đó có đúng không?", state)
    assert r2.context_used is True
    assert "999%" not in r2.resolved_query
    assert "888m" not in r2.resolved_query
    assert "hồ Suối Mỡ" in r2.resolved_query

    # Turn 3: follow-up on same entity
    r3 = resolve_conversational_query("Nó có mực nước chết bao nhiêu?", state)
    assert "999%" not in r3.resolved_query
    assert "888m" not in r3.resolved_query
    assert "hồ Suối Mỡ" in r3.resolved_query


def test_citation_persistence_migration_and_api_reload(tmp_path: Path) -> None:
    import hashlib
    import sqlite3

    db_path = tmp_path / "legacy_conv.sqlite"
    cid = "conv-legacy-1"
    tok = "secret-token-123"
    tok_hash = hashlib.sha256(tok.encode("utf-8")).hexdigest()
    with sqlite3.connect(str(db_path)) as conn:
        conn.executescript(
            """
            CREATE TABLE conversations (
                conversation_id TEXT PRIMARY KEY,
                session_token TEXT NOT NULL,
                active_doc_id TEXT,
                active_doc_title TEXT,
                active_entity TEXT,
                active_topic TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE messages (
                message_id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                resolved_query TEXT,
                response_type TEXT,
                doc_ids_json TEXT,
                created_at TEXT NOT NULL
            );
            """
        )
        conn.execute(
            "INSERT INTO conversations VALUES (?, ?, ?, ?, ?, ?, '2026-01-01', '2026-01-01')",
            (cid, tok_hash, "DOC_1", "Báo cáo Nam Măng Thít năm 2024", "Cống Hàm Giang", "Cống Hàm Giang"),
        )
        conn.execute(
            "INSERT INTO messages VALUES ('m1', ?, 'user', 'Old Q', NULL, NULL, '[]', '2026-01-01T00:00:00Z')",
            (cid,),
        )
        conn.execute(
            "INSERT INTO messages VALUES ('m2', ?, 'assistant', 'Old A', NULL, 'ANSWER', '[\"DOC_1\"]', '2026-01-01T00:00:01Z')",
            (cid,),
        )

    # Opening ConversationStore safely migrates messages table and preserves existing rows
    store = ConversationStore(db_path)
    migrated = store.get_state(cid, session_token=tok)
    assert len(migrated.turns) == 2
    assert migrated.turns[1]["citations"] == []
    assert migrated.turns[1]["document_results"] == []

    # Append turn with citations (including raw snippet that must be stripped)
    store.append_turn(
        conversation_id=cid,
        session_token=tok,
        user_question="Cao trình đáy cống Hàm Giang?",
        resolved_query=None,
        assistant_answer="Cao trình đáy là -5.0 m.",
        response_type="ANSWER",
        doc_ids=["DOC_1"],
        active_doc_id="DOC_1",
        active_doc_title="Báo cáo Nam Măng Thít năm 2024",
        active_entity="Cống Hàm Giang",
        active_topic="Cao trình đáy",
        citations=[
            {
                "document_id": "DOC_1",
                "page_number": 12,
                "evidence_id": "EV_12_1",
                "title": "Báo cáo Nam Măng Thít năm 2024",
                "viewer_url": "/api/v1/documents/DOC_1/pdf?page=12",
                "provenance_status": "VALID",
                "unit_type": "table",
                "source_agency": "Viện Thủy lợi",
                "snippet": "RAW PDF TEXT THAT MUST NOT BE PERSISTED",
            }
        ],
    )
    reloaded = store.get_state(cid, session_token=tok)
    asst_turn = reloaded.turns[-1]
    assert len(asst_turn["citations"]) == 1
    cit = asst_turn["citations"][0]
    assert cit["document_id"] == "DOC_1"
    assert cit["page_number"] == 12
    assert cit["evidence_id"] == "EV_12_1"
    assert cit["viewer_url"] == "/api/v1/documents/DOC_1/pdf?page=12"
    assert "snippet" not in cit

    # API endpoint returns persisted citations and enforces public_mode PDF permissions
    app = create_app()
    with TestClient(app) as client:
        created = client.post("/api/v1/conversations").json()
        cid_api = created["conversation_id"]
        tok_api = created["session_token"]
        app.state.r6_service.conversation_store.append_turn(
            conversation_id=cid_api,
            session_token=tok_api,
            user_question="Q",
            resolved_query=None,
            assistant_answer="A",
            response_type="ANSWER",
            doc_ids=["RESTRICTED_DOC"],
            active_doc_id="RESTRICTED_DOC",
            active_doc_title="Restricted Doc",
            active_entity=None,
            active_topic="Q",
            citations=[
                {
                    "document_id": "RESTRICTED_DOC",
                    "page_number": 3,
                    "evidence_id": "EV_3_1",
                    "title": "Restricted Doc",
                    "viewer_url": "/api/v1/documents/RESTRICTED_DOC/pdf?page=3",
                    "provenance_status": "VALID",
                    "unit_type": "text",
                    "source_agency": "Test",
                }
            ],
        )
        res = client.get(
            f"/api/v1/conversations/{cid_api}",
            headers={"X-Session-Token": tok_api},
        )
        assert res.status_code == 200
        turns = res.json()["turns"]
        assert len(turns[-1]["citations"]) == 1
        assert turns[-1]["citations"][0]["page_number"] == 3


def test_mt01_mt04_factual_followup_and_cross_doc_switch(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path / "mt01_mt04.sqlite")
    cid, tok = store.create_conversation()

    # Turn 1: Nam Mang Thit report
    _append(
        store,
        cid,
        tok,
        "Tìm báo cáo Nam Măng Thít năm 2024",
        "Đã tìm thấy Báo cáo Nam Măng Thít năm 2024.",
        response_type="DOCUMENT_RESULTS",
        doc_ids=["DOC_NMT_2024"],
        active_doc_id="DOC_NMT_2024",
        active_doc_title="Báo cáo Nam Măng Thít năm 2024",
        active_entity=None,
        active_topic="báo cáo Nam Măng Thít năm 2024",
    )

    # Turn 2 (MT_01): sentence-initial entity + "trong đó" preserves both entity and doc
    state = store.get_state(cid, session_token=tok)
    r2 = resolve_conversational_query("Cống Hàm Giang trong đó có cao trình đáy là bao nhiêu mét?", state)
    assert r2.context_used is True
    assert r2.topic_switched is False
    assert r2.next_active_entity == "Cống Hàm Giang"
    assert r2.next_active_doc_id == "DOC_NMT_2024"
    assert "Báo cáo Nam Măng Thít năm 2024" in r2.resolved_query
    _append(
        store,
        cid,
        tok,
        "Cống Hàm Giang trong đó có cao trình đáy là bao nhiêu mét?",
        "Cao trình đáy là -5.0 m.",
        resolved_query=r2.resolved_query,
        active_doc_id=r2.next_active_doc_id,
        active_doc_title=r2.next_active_doc_title,
        active_entity=r2.next_active_entity,
        active_topic=r2.next_active_topic,
    )

    # Turn 3 (MT_01): "Còn bề rộng của nó là bao nhiêu mét?" keeps BOTH Cống Hàm Giang AND Nam Măng Thít
    state = store.get_state(cid, session_token=tok)
    r3 = resolve_conversational_query("Còn bề rộng của nó là bao nhiêu mét?", state)
    assert r3.context_used is True
    assert r3.topic_switched is False
    assert r3.next_active_entity == "Cống Hàm Giang"
    assert "Cống Hàm Giang" in r3.resolved_query
    assert "Báo cáo Nam Măng Thít năm 2024" in r3.resolved_query

    # Turn 4 (MT_04): explicit cross-doc switch clears old active_doc_id/active_doc_title cleanly
    r4 = resolve_conversational_query(
        "Mực nước lớn nhất dự báo của trạm An Long ngày 04/10/2026 là bao nhiêu?",
        state,
    )
    assert r4.topic_switched is True
    assert r4.context_used is False
    assert r4.next_active_doc_id is None
    assert r4.next_active_doc_title is None
    assert r4.next_active_entity == "trạm An Long"
