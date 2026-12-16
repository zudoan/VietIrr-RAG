from __future__ import annotations

"""Non-live API and SQLite persistence tests for factual multi-turn QA and citation restoration.

All API tests in this file use a stubbed R6 QA backend (clearly non-live) paired with the real
``ConversationStore`` (SQLite temp DB), ``resolve_conversational_query``, and FastAPI ``app``.
"""

from contextlib import contextmanager
import dataclasses
import sys
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from viirr_api.app import create_app
from viirr_api.conversation_resolver import resolve_conversational_query
from viirr_api.conversation_store import ConversationStore
from viirr_api.settings import Settings


class _StubR6Service:
    """Deterministic non-live stub mimicking RAGInferenceService.ask conversation wiring."""

    def __init__(
        self,
        db_path: Path,
        *,
        public_allowed_docs: set[str] | None = None,
        answers_by_query_substr: list[tuple[str, dict[str, Any]]] | None = None,
    ) -> None:
        self.conversation_store = ConversationStore(db_path)
        self.public_allowed_docs = public_allowed_docs or {"IRR_CTL_2024_9a520097", "IRR_SIWRP_2026_cd19368f"}
        self.answers_by_query_substr = answers_by_query_substr or []

    def is_public_allowed(self, doc_id: str) -> bool:
        return doc_id in self.public_allowed_docs

    def ask(
        self,
        question: str,
        *,
        verification_mode: str = "off",
        correction_mode: str = "off",
        public_mode: bool = False,
        conversation_id: str | None = None,
        session_token: str | None = None,
    ) -> dict[str, Any]:
        del verification_mode, correction_mode
        conv_state = None
        resolution = None
        effective_question = question
        context_used = False
        resolved_query: str | None = None

        if conversation_id is not None:
            conv_state = self.conversation_store.get_state(conversation_id, session_token=session_token)
            resolution = resolve_conversational_query(question, conv_state)
            effective_question = resolution.resolved_query
            context_used = resolution.context_used
            resolved_query = resolution.resolved_query if context_used else None

            if resolution.clarification_question is not None:
                clar = resolution.clarification_question
                mid = self.conversation_store.append_turn(
                    conversation_id=conversation_id,
                    session_token=session_token,
                    user_question=question,
                    resolved_query=None,
                    assistant_answer=clar,
                    response_type="CLARIFICATION_NEEDED",
                    doc_ids=[],
                    active_doc_id=conv_state.active_doc_id,
                    active_doc_title=conv_state.active_doc_title,
                    active_entity=conv_state.active_entity,
                    active_topic=conv_state.active_topic,
                )
                return {
                    "request_id": "stub-req",
                    "trace_id": "stub-trace",
                    "conversation_id": conversation_id,
                    "message_id": mid,
                    "context_used": False,
                    "resolved_query": None,
                    "clarification_question": clar,
                    "response_type": "CLARIFICATION_NEEDED",
                    "answer": clar,
                    "clarification_prompt": clar,
                    "document_results": [],
                    "pipeline": "r6",
                    "generation_model": "stub-non-live",
                    "corpus_version": "V4_R6_FROZEN",
                    "verification": {"mode": "off", "status": "NOT_RUN"},
                    "correction": {"mode": "off", "status": "NOT_RUN"},
                    "citations": [],
                    "retrieved_references": [],
                    "timing_ms": {"retrieval": 0.0, "reranking": 0.0, "allocation": 0.0, "generation": 0.0, "guard": 0.0, "total": 0.0},
                    "trace": {"reason_code": "CLARIFICATION_NEEDED"},
                    "abstained": True,
                }

        matched_payload: dict[str, Any] = {
            "response_type": "ABSTAINED",
            "answer": "Không đủ bằng chứng trong ngữ cảnh được cung cấp để trả lời đáng tin cậy.",
            "citations": [],
            "document_results": [],
            "abstained": True,
        }
        for substr, template in self.answers_by_query_substr:
            if substr.lower() in effective_question.lower():
                matched_payload = {
                    **template,
                    "citations": [dict(c) for c in template.get("citations", [])],
                    "document_results": [dict(d) for d in template.get("document_results", [])],
                }
                break

        if public_mode:
            for cit in matched_payload.get("citations", []):
                did = str(cit.get("document_id") or "")
                if did and not self.is_public_allowed(did):
                    cit["viewer_url"] = None
                    cit["provenance_status"] = "PDF_UNAVAILABLE"

        docs_found = matched_payload.get("document_results") or []
        cits = matched_payload.get("citations") or []
        doc_ids: list[str] = []
        next_doc_id = resolution.next_active_doc_id if resolution else None
        next_doc_title = resolution.next_active_doc_title if resolution else None
        if docs_found:
            doc_ids = [str(d.get("doc_id")) for d in docs_found if d.get("doc_id")]
            next_doc_id = str(docs_found[0].get("doc_id") or "")
            next_doc_title = str(docs_found[0].get("title") or "")
        elif cits:
            doc_ids = [str(c.get("document_id")) for c in cits if c.get("document_id")]
            next_doc_id = str(cits[0].get("document_id") or "")
            next_doc_title = str(cits[0].get("title") or "")

        if conversation_id is not None:
            mid = self.conversation_store.append_turn(
                conversation_id=conversation_id,
                session_token=session_token,
                user_question=question,
                resolved_query=resolved_query,
                assistant_answer=str(matched_payload.get("answer") or ""),
                response_type=str(matched_payload.get("response_type") or "ANSWER"),
                doc_ids=doc_ids,
                active_doc_id=next_doc_id,
                active_doc_title=next_doc_title,
                active_entity=resolution.next_active_entity if resolution else None,
                active_topic=resolution.next_active_topic if resolution else question,
                citations=cits,
                document_results=docs_found,
            )
        else:
            mid = None

        return {
            "request_id": "stub-req",
            "trace_id": "stub-trace",
            "conversation_id": conversation_id,
            "message_id": mid,
            "context_used": context_used,
            "resolved_query": resolved_query,
            "clarification_question": None,
            "response_type": matched_payload.get("response_type", "ANSWER"),
            "answer": matched_payload.get("answer", ""),
            "clarification_prompt": None,
            "document_results": docs_found,
            "pipeline": "r6",
            "generation_model": "stub-non-live",
            "corpus_version": "V4_R6_FROZEN",
            "verification": {"mode": "off", "status": "NOT_RUN"},
            "correction": {"mode": "off", "status": "NOT_RUN"},
            "citations": cits,
            "retrieved_references": [],
            "timing_ms": {"retrieval": 0.0, "reranking": 0.0, "allocation": 0.0, "generation": 0.0, "guard": 0.0, "total": 0.0},
            "trace": {},
            "abstained": bool(matched_payload.get("abstained", False)),
        }


@contextmanager
def _make_stub_app(tmp_path: Path, *, public_mode: bool = False) -> Iterator[TestClient]:
    answers = [
        (
            "Tìm báo cáo Nam Măng Thít năm 2024",
            {
                "response_type": "DOCUMENT_RESULTS",
                "answer": "Đã tìm thấy tài liệu Nam Măng Thít năm 2024.",
                "citations": [],
                "document_results": [
                    {
                        "doc_id": "IRR_CTL_2024_9a520097",
                        "title": "Báo cáo tổng kết giám sát, dự báo chất lượng nước hệ thống công trình thủy lợi Nam Măng Thít năm 2024",
                        "viewer_url": "/api/v1/documents/IRR_CTL_2024_9a520097/pdf#page=1",
                        "public_pdf_accessible": True,
                    }
                ],
                "abstained": False,
            },
        ),
        (
            "cao trình đáy",
            {
                "response_type": "ANSWER",
                "answer": "Cao trình đáy của cống Hàm Giang là -3 m.",
                "citations": [
                    {
                        "document_id": "IRR_CTL_2024_9a520097",
                        "page_id": "PAGE_IRR_CTL_2024_9a520097_0056",
                        "page_number": 56,
                        "evidence_id": "TAB_IRR_CTL_2024_9a520097_P0056_T001_R4_C3",
                        "title": "Báo cáo tổng kết giám sát, dự báo chất lượng nước hệ thống công trình thủy lợi Nam Măng Thít năm 2024",
                        "viewer_url": "/api/v1/documents/IRR_CTL_2024_9a520097/pdf#page=56",
                        "provenance_status": "VALID",
                        "unit_type": "TABLE_CELL",
                        "source_agency": "SIWRR",
                        "source_version": "V4_R6_FROZEN",
                    }
                ],
                "document_results": [],
                "abstained": False,
            },
        ),
        (
            "bề rộng",
            {
                "response_type": "ANSWER",
                "answer": "Bề rộng của cống Hàm Giang là 5 m.",
                "citations": [
                    {
                        "document_id": "IRR_CTL_2024_9a520097",
                        "page_id": "PAGE_IRR_CTL_2024_9a520097_0056",
                        "page_number": 56,
                        "evidence_id": "TAB_IRR_CTL_2024_9a520097_P0056_T001_R4_C2",
                        "title": "Báo cáo tổng kết giám sát, dự báo chất lượng nước hệ thống công trình thủy lợi Nam Măng Thít năm 2024",
                        "viewer_url": "/api/v1/documents/IRR_CTL_2024_9a520097/pdf#page=56",
                        "provenance_status": "VALID",
                        "unit_type": "TABLE_CELL",
                        "source_agency": "SIWRR",
                        "source_version": "V4_R6_FROZEN",
                    }
                ],
                "document_results": [],
                "abstained": False,
            },
        ),
        (
            "An Long",
            {
                "response_type": "ANSWER",
                "answer": "Mực nước lớn nhất dự báo của trạm An Long ngày 04/10/2026 là 2,73 m.",
                "citations": [
                    {
                        "document_id": "IRR_SIWRP_2026_cd19368f",
                        "page_id": "PAGE_IRR_SIWRP_2026_cd19368f_0001",
                        "page_number": 1,
                        "evidence_id": "TAB_IRR_SIWRP_2026_cd19368f_P0001_T001_R2_C4",
                        "title": "Bản tin dự báo thủy văn ngày 04/10/2026",
                        "viewer_url": "/api/v1/documents/IRR_SIWRP_2026_cd19368f/pdf#page=1",
                        "provenance_status": "VALID",
                        "unit_type": "TABLE_CELL",
                        "source_agency": "SIWRP",
                        "source_version": "V4_R6_FROZEN",
                    }
                ],
                "document_results": [],
                "abstained": False,
            },
        ),
    ]
    stub = _StubR6Service(
        tmp_path / "conv_test.sqlite",
        public_allowed_docs={"IRR_CTL_2024_9a520097"},
        answers_by_query_substr=answers,
    )
    settings = dataclasses.replace(
        Settings.from_env(),
        public_mode=public_mode,
        r6_enabled=False,
        auto_seed=False,
        database_url=f"sqlite:///{(tmp_path / 'api_test.db').as_posix()}",
    )
    app = create_app(settings=settings)
    with TestClient(app) as client:
        app.state.r6_service = stub
        yield client


def test_non_live_factual_multiturn_citation_persistence_and_reload(tmp_path: Path) -> None:
    """Non-live API test: V1_MT_01-like flow + reload restores exact citations; empty-citation turns are separate."""
    with _make_stub_app(tmp_path, public_mode=False) as client:
        conv = client.post("/api/v1/conversations").json()
        cid, tok = conv["conversation_id"], conv["session_token"]
        headers = {"X-Session-Token": tok}

        # Turn 1: Document navigation (0 citations)
        r1 = client.post(
            "/api/v1/qa",
            json={"question": "Tìm báo cáo Nam Măng Thít năm 2024", "conversation_id": cid},
            headers=headers,
        ).json()
        assert r1["response_type"] == "DOCUMENT_RESULTS"
        assert r1["citations"] == []

        # Turn 2: Factual follow-up with "trong đó" (1 citation)
        r2 = client.post(
            "/api/v1/qa",
            json={"question": "Cống Hàm Giang trong đó có cao trình đáy là bao nhiêu mét?", "conversation_id": cid},
            headers=headers,
        ).json()
        assert r2["context_used"] is True
        assert "Cống Hàm Giang" in r2["resolved_query"]
        assert len(r2["citations"]) == 1

        # Turn 3: Pronoun follow-up "Còn bề rộng của nó..." (1 citation)
        r3 = client.post(
            "/api/v1/qa",
            json={"question": "Còn bề rộng của nó là bao nhiêu mét?", "conversation_id": cid},
            headers=headers,
        ).json()
        assert r3["context_used"] is True
        assert "Cống Hàm Giang" in r3["resolved_query"]
        assert len(r3["citations"]) == 1

        # Turn 4: Ambiguous comparison -> CLARIFICATION_NEEDED (0 citations)
        r4 = client.post(
            "/api/v1/qa",
            json={"question": "So sánh hai cống đó", "conversation_id": cid},
            headers=headers,
        ).json()
        assert r4["response_type"] == "CLARIFICATION_NEEDED"
        assert r4["citations"] == []

        # Reload conversation from SQLite via GET /api/v1/conversations/{id}
        reloaded = client.get(f"/api/v1/conversations/{cid}", headers=headers).json()
        assert reloaded["active_doc_id"] == "IRR_CTL_2024_9a520097"
        assert reloaded["active_entity"] == "Cống Hàm Giang"

        assistant_turns = [t for t in reloaded["turns"] if t["role"] == "assistant"]
        assert len(assistant_turns) == 4

        turns_with_citations = [t for t in assistant_turns if t.get("citations")]
        turns_without_citations = [t for t in assistant_turns if not t.get("citations")]
        assert len(turns_with_citations) == 2
        assert len(turns_without_citations) == 2

        # Verify exact locator restoration on factual turns
        assert turns_with_citations[0]["citations"][0]["document_id"] == "IRR_CTL_2024_9a520097"
        assert turns_with_citations[0]["citations"][0]["page_number"] == 56
        assert turns_with_citations[0]["citations"][0]["evidence_id"] == "TAB_IRR_CTL_2024_9a520097_P0056_T001_R4_C3"
        assert turns_with_citations[0]["citations"][0]["viewer_url"] == "/api/v1/documents/IRR_CTL_2024_9a520097/pdf#page=56"

        assert turns_with_citations[1]["citations"][0]["document_id"] == "IRR_CTL_2024_9a520097"
        assert turns_with_citations[1]["citations"][0]["page_number"] == 56
        assert turns_with_citations[1]["citations"][0]["evidence_id"] == "TAB_IRR_CTL_2024_9a520097_P0056_T001_R4_C2"


def test_non_live_topic_switch_and_public_mode_viewer_url_redaction(tmp_path: Path) -> None:
    """Non-live API test: topic switch clears stale active_doc and public_mode redacts restricted viewer_url."""
    with _make_stub_app(tmp_path, public_mode=True) as client:
        conv = client.post("/api/v1/conversations").json()
        cid, tok = conv["conversation_id"], conv["session_token"]
        headers = {"X-Session-Token": tok}

        # Turn 1: Nam Mang Thit (public_allowed=True)
        client.post(
            "/api/v1/qa",
            json={"question": "Tìm báo cáo Nam Măng Thít năm 2024", "conversation_id": cid},
            headers=headers,
        )
        # Turn 2: Implicit topic switch to An Long 2026 (IRR_SIWRP_2026_cd19368f, public_allowed=False)
        r2 = client.post(
            "/api/v1/qa",
            json={"question": "Mực nước lớn nhất dự báo của trạm An Long ngày 04/10/2026 là bao nhiêu?", "conversation_id": cid},
            headers=headers,
        ).json()
        assert r2["context_used"] is False
        assert len(r2["citations"]) == 1
        assert r2["citations"][0]["viewer_url"] is None
        assert r2["citations"][0]["provenance_status"] == "PDF_UNAVAILABLE"

        # Reload in public_mode=True must also keep viewer_url=None for restricted doc
        reloaded = client.get(f"/api/v1/conversations/{cid}", headers=headers).json()
        assert reloaded["active_doc_id"] == "IRR_SIWRP_2026_cd19368f"
        assert reloaded["active_entity"] == "trạm An Long"
        last_asst = [t for t in reloaded["turns"] if t["role"] == "assistant"][-1]
        assert len(last_asst["citations"]) == 1
        assert last_asst["citations"][0]["evidence_id"] == "TAB_IRR_SIWRP_2026_cd19368f_P0001_T001_R2_C4"
        assert last_asst["citations"][0]["viewer_url"] is None
        assert last_asst["citations"][0]["provenance_status"] == "PDF_UNAVAILABLE"


def test_non_live_explicit_topic_switch_then_pronoun_followup(tmp_path: Path) -> None:
    """Non-live API test: V1_MT_02-like explicit topic switch clears stale active_doc and resolves pronoun."""
    with _make_stub_app(tmp_path, public_mode=False) as client:
        conv = client.post("/api/v1/conversations").json()
        cid, tok = conv["conversation_id"], conv["session_token"]
        headers = {"X-Session-Token": tok}

        # Turn 1: Initial doc nav
        client.post(
            "/api/v1/qa",
            json={"question": "Tìm báo cáo Nam Măng Thít năm 2024", "conversation_id": cid},
            headers=headers,
        )
        # Turn 2: Explicit topic switch
        r2 = client.post(
            "/api/v1/qa",
            json={"question": "Thôi chuyển sang cống Hàm Giang", "conversation_id": cid},
            headers=headers,
        ).json()
        assert r2["context_used"] is False

        # Turn 3: Pronoun follow-up "Nó có cao trình đáy là bao nhiêu mét?"
        r3 = client.post(
            "/api/v1/qa",
            json={"question": "Nó có cao trình đáy là bao nhiêu mét?", "conversation_id": cid},
            headers=headers,
        ).json()
        assert r3["context_used"] is True
        assert "cống Hàm Giang" in r3["resolved_query"]
        assert len(r3["citations"]) == 1

        reloaded = client.get(f"/api/v1/conversations/{cid}", headers=headers).json()
        asst_turns = [t for t in reloaded["turns"] if t["role"] == "assistant"]
        with_cits = [t for t in asst_turns if t.get("citations")]
        without_cits = [t for t in asst_turns if not t.get("citations")]
        assert len(with_cits) == 1
        assert len(without_cits) == 2
        assert with_cits[0]["citations"][0]["evidence_id"] == "TAB_IRR_CTL_2024_9a520097_P0056_T001_R4_C3"
