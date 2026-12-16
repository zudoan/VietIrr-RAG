from __future__ import annotations

from pathlib import Path

from viirr_api.permissions import CorpusPermissionPolicy
from viirr_api.r6_service import RAGInferenceService
from viirr_rag.pipeline import (
    Evidence,
    GenerationResult,
    build_context,
    enforce_citation_grounding,
)
from viirr_retrieval.structured_evidence import (
    StructuredRecord,
    build_structured_evidence_package,
)

ROOT = Path(__file__).resolve().parents[1]


def test_corpus_permission_policy_counts_and_fail_closed() -> None:
    policy = CorpusPermissionPolicy(ROOT)
    counts = policy.summary_counts()
    assert counts["total"] == 93
    assert counts["PUBLIC_APPROVED"] == 55
    assert counts["UNKNOWN_PENDING_REVIEW"] == 38
    assert policy.can_public_qa("IRR_CP_2019_ee0bca33") is True
    assert policy.can_public_pdf("IRR_CP_2019_ee0bca33") is True
    assert policy.can_public_qa("IRR_GOV_2015_b1eee844") is False
    assert policy.can_public_excerpt("IRR_GOV_2015_b1eee844") is False
    assert policy.can_public_pdf("IRR_GOV_2015_b1eee844") is False


def test_guard_rejects_wrong_water_level_subattribute_107m() -> None:
    ev = Evidence(
        rank=1,
        evidence_id="REG_IRR_CP_2019_ee0bca33_P0006_B012",
        doc_id="IRR_CP_2019_ee0bca33",
        page_id="IRR_CP_2019_ee0bca33_P0006",
        page_number=6,
        unit_type="TEXT_REGION",
        score=1.0,
        text="Hồ Hòa Bình được sử dụng dung tích hồ đến cao trình 107 m để cắt lũ.",
        source="test",
    )
    ctx = build_context([ev])
    gen = GenerationResult(
        answer="Mực nước chết của hồ Hòa Bình theo quy trình 740 là 107 m.",
        citations=[{"doc_id": ev.doc_id, "page_number": 6, "evidence_id": ev.evidence_id}],
        abstained=False,
        abstention_reason="",
        evidence_supported=True,
        parse_error="",
        raw_response="{}",
    )
    res, audit = enforce_citation_grounding(gen, ctx)
    assert res.abstained is True
    assert audit["action"] == "ABSTAIN"


def test_guard_rejects_wrong_flow_unit_billion_m3_per_day() -> None:
    ev = Evidence(
        rank=1,
        evidence_id="REG_IRR_CP_2019_ee0bca33_P0027_B007",
        doc_id="IRR_CP_2019_ee0bca33",
        page_id="IRR_CP_2019_ee0bca33_P0027",
        page_number=27,
        unit_type="TEXT_REGION",
        score=1.0,
        text="Lũ dạng 1996 chu kỳ 500 năm tại Sơn La có Qmax(m3/s) = 31863 m3/s, W20 ngày(tỷ m3) = 21,44.",
        source="test",
    )
    ctx = build_context([ev])
    gen = GenerationResult(
        answer="Lưu lượng xả lũ lớn nhất hồ Sơn La năm 1996 là 31863 tỷ m3/ngày.",
        citations=[{"doc_id": ev.doc_id, "page_number": 27, "evidence_id": ev.evidence_id}],
        abstained=False,
        abstention_reason="",
        evidence_supported=True,
        parse_error="",
        raw_response="{}",
    )
    res, audit = enforce_citation_grounding(gen, ctx)
    assert res.abstained is True
    assert audit["action"] == "ABSTAIN"


def test_structured_package_flags_return_period_ambiguity() -> None:
    r300 = StructuredRecord(
        entity="Sơn La",
        attribute="Qmax (m3/s)",
        column_condition="lũ dạng năm 1996, chu kỳ 300 năm",
        value="30300",
        numeric_value=30300.0,
        unit="m3/s",
        time_scope="lũ dạng năm 1996, chu kỳ 300 năm",
        doc_id="IRR_CP_2019_ee0bca33",
        page_id="IRR_CP_2019_ee0bca33_P0027",
        page_number=27,
        table_id="T1",
        row_index=1,
        col_index=1,
        canonical_cell_id="C1",
        source_kind="table_cell",
        provenance_status="VERIFIED_TABLE_CELL",
        raw_snippet="Sơn La Qmax",
    )
    r500 = StructuredRecord(
        entity="Sơn La",
        attribute="Qmax (m3/s)",
        column_condition="lũ dạng năm 1996, chu kỳ 500 năm",
        value="31863",
        numeric_value=31863.0,
        unit="m3/s",
        time_scope="lũ dạng năm 1996, chu kỳ 500 năm",
        doc_id="IRR_CP_2019_ee0bca33",
        page_id="IRR_CP_2019_ee0bca33_P0027",
        page_number=27,
        table_id="T2",
        row_index=1,
        col_index=1,
        canonical_cell_id="C2",
        source_kind="table_cell",
        provenance_status="VERIFIED_TABLE_CELL",
        raw_snippet="Sơn La Qmax",
    )
    pkg = build_structured_evidence_package(
        "luu luong xa lu lon nhat ho Son La 1996",
        [r300, r500],
    )
    assert pkg.status == "CONFLICT"
    assert str(pkg.conflict_details).startswith("CONDITION_AMBIGUITY:")


def test_doc_navigation_does_not_return_bac_nam_ha_for_ham_giang() -> None:
    svc = RAGInferenceService(ROOT)
    results = svc._search_documents_for_navigation(
        "Mở tài liệu quy trình vận hành cống Hàm Giang",
        public_mode=True,
    )
    assert all("Bắc Nam Hà" not in str(r.get("title", "")) for r in results)
