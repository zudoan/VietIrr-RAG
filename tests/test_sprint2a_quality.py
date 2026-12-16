from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from viirr_api.r6_service import RAGInferenceService
from viirr_rag.pipeline import (
    Evidence,
    GenerationResult,
    build_context,
    classify_question_type,
    enforce_citation_grounding,
    parse_generation,
)


def _ev(eid: str, doc_id: str, page: int, text: str, unit_type: str = "TEXT_REGION") -> Evidence:
    return Evidence(
        rank=1,
        evidence_id=eid,
        doc_id=doc_id,
        page_id=f"{doc_id}_P{page:04d}",
        page_number=page,
        unit_type=unit_type,
        score=1.0,
        text=text,
        source="unit_test",
    )


# ---------------------------------------------------------------------------
# 1. Structured Generation & JSON Repair (10 mandatory cases)
# ---------------------------------------------------------------------------

def test_parse_generation_valid_json() -> None:
    raw = json.dumps({
        "answer": "Cao trình đáy cống Hàm Giang là -3 m.",
        "citations": [{"doc_id": "IRR_CTL_2024_9a520097", "page_number": 56, "evidence_id": "E1"}],
        "abstained": False,
        "abstention_reason": "",
        "evidence_supported": True,
    }, ensure_ascii=False)
    res = parse_generation(raw)
    assert res.parse_error == ""
    assert res.answer == "Cao trình đáy cống Hàm Giang là -3 m."
    assert len(res.citations) == 1
    assert res.citations[0]["evidence_id"] == "E1"


def test_parse_generation_missing_closing_brace_preserves_numbers() -> None:
    raw = '{"answer": "Cao trình đáy là -3 m và bề rộng 5 m.", "citations": [{"doc_id": "D1", "page_number": 56, "evidence_id": "E1"}], "abstained": false, "evidence_supported": true'
    res = parse_generation(raw)
    assert res.parse_error == ""
    assert "-3 m" in res.answer and "5 m" in res.answer
    assert res.citations[0]["evidence_id"] == "E1"


def test_parse_generation_markdown_code_fence() -> None:
    raw = '```json\n{"answer": "Mực nước là 2,73 m.", "citations": [{"doc_id": "D2", "page_number": 1, "evidence_id": "E2"}], "abstained": false, "evidence_supported": true}\n```'
    res = parse_generation(raw)
    assert res.parse_error == ""
    assert res.answer == "Mực nước là 2,73 m."
    assert res.citations[0]["page_number"] == 1


def test_parse_generation_trailing_comma_repaired() -> None:
    raw = '{"answer": "Đợt 1 gồm 5 ngày.", "citations": [{"doc_id": "D3", "page_number": 1, "evidence_id": "E3"},], "abstained": false,}'
    res = parse_generation(raw)
    assert res.parse_error == ""
    assert res.answer == "Đợt 1 gồm 5 ngày."
    assert len(res.citations) == 1


def test_parse_generation_missing_citations_field() -> None:
    raw = '{"answer": "Thông tin thiếu trường citations.", "abstained": false}'
    res = parse_generation(raw)
    assert "citations is not an array" in res.parse_error
    assert res.citations == []


def test_parse_generation_wrong_field_types() -> None:
    raw = '{"answer": "Sai kiểu dữ liệu", "citations": "not_a_list", "abstained": false}'
    res = parse_generation(raw)
    assert "citations is not an array" in res.parse_error
    assert res.citations == []


def test_parse_generation_model_abstained() -> None:
    raw = '{"answer": "Không đủ bằng chứng trong ngữ cảnh được cung cấp để trả lời đáng tin cậy.", "citations": [], "abstained": true, "abstention_reason": "NO_EVIDENCE", "evidence_supported": false}'
    res = parse_generation(raw)
    assert res.parse_error == ""
    assert res.abstained is True


def test_parse_generation_empty_output() -> None:
    res = parse_generation("")
    assert res.parse_error != ""


def test_guard_rejects_nonexistent_citation_id() -> None:
    ev = _ev("REAL_E1", "IRR_CTL_2024_9a520097", 56, "Cống Hàm Giang có cao trình đáy -3 m.")
    ctx = build_context([ev], budget_tokens=2000)
    gen = GenerationResult(
        answer="Cống Hàm Giang có cao trình đáy -3 m.",
        citations=[{"doc_id": "IRR_CTL_2024_9a520097", "page_number": 56, "evidence_id": "FAKE_ID_999"}],
        abstained=False,
        abstention_reason="",
        evidence_supported=True,
        parse_error="",
        raw_response="",
    )
    out, meta = enforce_citation_grounding(gen, ctx)
    assert out.abstained is True
    assert meta["action"] == "ABSTAIN"
    assert meta["reason"] == "NO_EXACT_CONTEXT_CITATION"


def test_guard_rejects_valid_json_with_wrong_claim() -> None:
    ev = _ev("REAL_E1", "IRR_CTL_2024_9a520097", 56, "Bảng thông số cống Hàm Giang: bề rộng 5 m, cao trình đáy -3 m", unit_type="TABLE_CELL")
    ctx = build_context([ev], budget_tokens=2000)
    gen = GenerationResult(
        answer="Cống Hàm Giang có bề rộng 5 m và cao trình đáy -5 m.",
        citations=[{"doc_id": "IRR_CTL_2024_9a520097", "page_number": 56, "evidence_id": "REAL_E1"}],
        abstained=False,
        abstention_reason="",
        evidence_supported=True,
        parse_error="",
        raw_response="",
    )
    out, meta = enforce_citation_grounding(gen, ctx)
    assert out.abstained is True
    assert meta["action"] == "ABSTAIN"


# ---------------------------------------------------------------------------
# 2. Paired Positive/Negative Citation Guard Tests
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("claim,expected_action", [
    ("Có, khu vực cuối nguồn hệ thống Hàm Giang có nguy cơ ô nhiễm cao.", "PASS"),
    ("Theo báo cáo, khu vực cuối nguồn hệ thống Hàm Giang có nguy cơ ô nhiễm cao.", "PASS"),
    ("Khu vực cuối nguồn hệ thống Hàm Giang không có nguy cơ ô nhiễm cao.", "ABSTAIN"),
])
def test_guard_s02_paired_polarity(claim: str, expected_action: str) -> None:
    ev = _ev(
        "REG_IRR_CTL_2024_9a520097_P0039_B016",
        "IRR_CTL_2024_9a520097",
        39,
        "Khảo sát, đánh giá CLN khu vực cuối nguồn hệ thống Hàm Giang có nguy cơ ô nhiễm cao",
    )
    ctx = build_context([ev], budget_tokens=2000)
    gen = GenerationResult(
        answer=claim,
        citations=[{"doc_id": ev.doc_id, "page_number": ev.page_number, "evidence_id": ev.evidence_id}],
        abstained=False,
        abstention_reason="",
        evidence_supported=True,
        parse_error="",
        raw_response="",
    )
    _, meta = enforce_citation_grounding(gen, ctx)
    assert meta["action"] == expected_action


@pytest.mark.parametrize("claim,expected_action", [
    ("Cống Hàm Giang có bề rộng 5 m và cao trình đáy -3 m.", "PASS"),
    ("Cống Hàm Giang có bề rộng 8 m và cao trình đáy -3 m.", "ABSTAIN"),
    ("Cống Hàm Giang có bề rộng 5 km và cao trình đáy -3 m.", "ABSTAIN"),
    ("Cống Trà Cú có bề rộng 5 m và cao trình đáy -3 m.", "ABSTAIN"),
])
def test_guard_ham_giang_paired_table(claim: str, expected_action: str) -> None:
    ev = _ev(
        "TAB_IRR_CTL_2024_9a520097_P0056_01_R005_C005",
        "IRR_CTL_2024_9a520097",
        56,
        "Bảng thông số cống Hàm Giang: bề rộng 5 m, cao trình đáy -3 m",
        unit_type="TABLE_CELL",
    )
    ctx = build_context([ev], budget_tokens=2000)
    gen = GenerationResult(
        answer=claim,
        citations=[{"doc_id": ev.doc_id, "page_number": ev.page_number, "evidence_id": ev.evidence_id}],
        abstained=False,
        abstention_reason="",
        evidence_supported=True,
        parse_error="",
        raw_response="",
    )
    _, meta = enforce_citation_grounding(gen, ctx)
    assert meta["action"] == expected_action


# ---------------------------------------------------------------------------
# 3. Document Navigation & Underspecified Query Detection
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("query,expected_nav", [
    ("Quy hoạch nguồn nước hệ thống Bắc Nam Hà năm 2021", True),
    ("Dự thảo quy trình vận hành hệ thống thủy lợi Cái Lớn Cái Bé năm 2024", True),
    ("Quyết định 740/QĐ-TTg quy trình vận hành liên hồ chứa trên lưu vực sông Hồng", True),
    ("Báo cáo tổng kết tài nguyên nước mùa lũ năm 2021 lưu vực sông Mê Công", True),
    ("tim quyet dinh 740 quy trinh van hanh lien ho chua song Hong", True),
    ("mở báo cáo Nam Măng Thít năm 2024", True),
    ("Quy trình vận hành hệ thống thủy lợi Bắc Nam Hà năm 2025 quy định mùa khô và mùa mưa từ tháng nào?", False),
    ("Chỉ thị 02/CT-BNNMT năm 2025 về bảo đảm an toàn công trình đê điều thủy lợi mùa mưa lũ yêu cầu gì?", False),
    ("Mực nước lớn nhất dự báo của trạm An Long ngày 04/10/2026 là bao nhiêu?", False),
])
def test_document_navigation_intent_detection(query: str, expected_nav: bool) -> None:
    assert RAGInferenceService.detect_document_navigation_intent(query) is expected_nav


def test_underspecified_query_detection_and_unaccented_classification() -> None:
    assert RAGInferenceService.detect_underspecified_query("cao trình đáy cống là bao nhiêu") is not None
    assert RAGInferenceService.detect_underspecified_query("mực nước dự báo hôm nay") is not None
    assert RAGInferenceService.detect_underspecified_query("Cao trình đáy cống Hàm Giang là bao nhiêu?") is None
    assert classify_question_type("cao trinh day cong Ham Giang bao nhieu") == "NUMERIC_TABLE"
