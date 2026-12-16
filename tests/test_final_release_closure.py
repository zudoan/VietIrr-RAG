from __future__ import annotations

import json
from pathlib import Path

from viirr_api.permissions import CorpusPermissionPolicy
from viirr_rag.pipeline import (
    Evidence,
    GenerationResult,
    build_context,
    enforce_citation_grounding,
)
from viirr_retrieval.structured_evidence import (
    build_structured_evidence_package,
    extract_records_from_units,
)

ROOT = Path(__file__).resolve().parents[1]
PAGES_V4 = ROOT / "outputs" / "V4_EXPERIMENT" / "index" / "pages_v4.jsonl"


def _load_page(page_id: str) -> dict:
    for line in PAGES_V4.read_text(encoding="utf-8-sig").splitlines():
        if page_id in line:
            row = json.loads(line)
            if row.get("page_id") == page_id:
                return row
    raise AssertionError(f"Missing {page_id}")


def test_permissions_v2_1_legal_decisions_approved_and_reports_pending() -> None:
    policy = CorpusPermissionPolicy(ROOT)
    assert policy.failed_closed is False
    assert policy.validation_errors == []
    counts = policy.summary_counts()
    assert counts["total"] == 93
    assert counts["PUBLIC_APPROVED"] == 55
    assert counts["UNKNOWN_PENDING_REVIEW"] == 38
    # Newly approved QĐ-TTg & ministerial legal docs
    for doc_id in (
        "IRR_CP_2018_b4331af5",
        "IRR_CP_2019_4886b4cb",
        "IRR_CP_2025_2d3e4a1e",
        "IRR_CTL_2024_4182a0d7",
    ):
        assert policy.can_public_qa(doc_id) is True
        assert policy.can_public_pdf(doc_id) is True
    # Non-legal technical report remains fail-closed
    assert policy.can_public_qa("IRR_CTL_2024_9a520097") is False
    assert policy.can_public_pdf("IRR_CTL_2024_9a520097") is False


def test_s11_flood_table_300yr_vs_500yr_binding_and_adversarial_guard() -> None:
    p27 = _load_page("PAGE_IRR_CP_2019_ee0bca33_0027")
    p27_unit = {**p27, "evidence_id": p27["page_id"], "unit_type": "PAGE"}
    recs = extract_records_from_units([p27_unit])

    pkg300 = build_structured_evidence_package(
        "Qmax tại Sơn La ứng với lũ dạng năm 1996 chu kỳ 300 năm là bao nhiêu?",
        recs,
    )
    assert pkg300.status == "RESOLVED"
    assert pkg300.direct_answer_eligible is True
    assert "30300" in (pkg300.direct_answer_text or "")

    pkg500 = build_structured_evidence_package(
        "Qmax tại Sơn La ứng với lũ dạng năm 1996 chu kỳ 500 năm là bao nhiêu?",
        recs,
    )
    assert pkg500.status == "RESOLVED"
    assert pkg500.direct_answer_eligible is True
    assert "31863" in (pkg500.direct_answer_text or "")

    ev = Evidence(
        rank=1,
        evidence_id=p27["page_id"],
        doc_id=p27["doc_id"],
        page_id=p27["page_id"],
        page_number=27,
        unit_type="PAGE",
        score=1.0,
        text=p27["raw_text"],
        source="test",
    )
    ctx = build_context([ev])

    # Both correct 300-yr (30300) and 500-yr (31863) direct answers must PASS Guard!
    for pkg in (pkg300, pkg500):
        ok_gen = GenerationResult(
            answer=pkg.direct_answer_text or "",
            citations=pkg.citations,
            abstained=False,
            abstention_reason="",
            evidence_supported=True,
            parse_error="",
            raw_response="{}",
        )
        guarded_ok, audit_ok = enforce_citation_grounding(ok_gen, ctx)
        assert guarded_ok.abstained is False, f"Correct flood Qmax rejected: {audit_ok}"

    # Adversarial: 30300 (300-year) falsely claimed as 500-year must be REJECTED by Guard!
    wrong_gen = GenerationResult(
        answer="Qmax tại Sơn La ứng với lũ dạng năm 1996 chu kỳ 500 năm là 30300 m3/s.",
        citations=[{"doc_id": p27["doc_id"], "page_number": 27, "evidence_id": p27["page_id"]}],
        abstained=False,
        abstention_reason="",
        evidence_supported=True,
        parse_error="",
        raw_response="{}",
    )
    guarded_wrong, _ = enforce_citation_grounding(wrong_gen, ctx)
    assert guarded_wrong.abstained is True


def test_s06_and_s07_capacity_spec_extraction_and_guard() -> None:
    p4 = _load_page("PAGE_IRR_CP_2019_ee0bca33_0004")
    p4_unit = {**p4, "evidence_id": p4["page_id"], "unit_type": "PAGE"}
    recs = extract_records_from_units([p4_unit])
    ev = Evidence(
        rank=1,
        evidence_id=p4["page_id"],
        doc_id=p4["doc_id"],
        page_id=p4["page_id"],
        page_number=4,
        unit_type="PAGE",
        score=1.0,
        text=p4["raw_text"],
        source="test",
    )
    ctx = build_context([ev])

    for q, expected_val in (
        ("Dung tích toàn bộ của hồ Hòa Bình theo Quyết định 740 là bao nhiêu?", "9.862,00"),
        ("Dung tích hữu ích của hồ Sơn La là bao nhiêu?", "6.504,00"),
    ):
        pkg = build_structured_evidence_package(q, recs)
        assert pkg.status == "RESOLVED"
        assert pkg.direct_answer_eligible is True
        assert expected_val in (pkg.direct_answer_text or "")
        gen = GenerationResult(
            answer=pkg.direct_answer_text or "",
            citations=pkg.citations,
            abstained=False,
            abstention_reason="",
            evidence_supported=True,
            parse_error="",
            raw_response="{}",
        )
        guarded, audit = enforce_citation_grounding(gen, ctx)
        assert guarded.abstained is False, f"Capacity direct answer rejected: {audit}"


def test_n13_long_v4page_text_claim_passes_clause_dice_guard() -> None:
    filler = "Nội dung quy định vận hành công trình đầu mối và các trạm bơm tưới tiêu trong hệ thống thủy lợi. " * 35
    ev = Evidence(
        rank=1,
        evidence_id="REG_V4_CTTL_2025_77c60f84_P0002_V4PAGE",
        doc_id="V4_CTTL_2025_77c60f84",
        page_id="PAGE_V4_CTTL_2025_77c60f84_0002",
        page_number=2,
        unit_type="V4PAGE",
        score=1.0,
        text=filler + "Hệ thống công trình thủy lợi Bắc Nam Hà thuộc phạm vi hai tỉnh Nam Định và Hà Nam.",
        source="test",
    )
    ctx = build_context([ev])
    gen = GenerationResult(
        answer="Hệ thống công trình thủy lợi Bắc Nam Hà thuộc phạm vi hai tỉnh Nam Định và Hà Nam.",
        citations=[{"doc_id": ev.doc_id, "page_number": 2, "evidence_id": ev.evidence_id}],
        abstained=False,
        abstention_reason="",
        evidence_supported=True,
        parse_error="",
        raw_response="{}",
    )
    guarded, audit = enforce_citation_grounding(gen, ctx)
    assert guarded.abstained is False, f"Long V4PAGE text claim rejected: {audit}"
