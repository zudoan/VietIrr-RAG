from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from viirr_api.permissions import (
    MANIFEST_COLUMNS,
    PUBLIC_APPROVED,
    RESTRICTED,
    UNKNOWN_PENDING_REVIEW,
    CorpusPermissionPolicy,
    classify_manifest_entry,
    write_permissions_manifest_csv,
)
from viirr_api.r6_service import RAGInferenceService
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
PAGES_V4_PATH = ROOT / "outputs" / "V4_EXPERIMENT" / "index" / "pages_v4.jsonl"
TARGET_QD740_PAGE_IDS = {
    "PAGE_IRR_CP_2019_ee0bca33_0004",
    "PAGE_IRR_CP_2019_ee0bca33_0005",
}


def _make_manifest_row(
    doc_id: str,
    *,
    verification_status: str = PUBLIC_APPROVED,
    allow_public_qa: bool = True,
    allow_public_excerpt: bool = True,
    allow_public_pdf: bool = True,
    allow_public_metadata: bool = True,
) -> dict[str, Any]:
    return {
        "doc_id": doc_id,
        "title": f"Test Document {doc_id}",
        "publisher": "Test Publisher",
        "category": "Quy trình vận hành",
        "year": "2019",
        "source_url": "https://example.gov.vn/doc.pdf",
        "local_path": "data/raw_pdfs/test.pdf",
        "allow_public_qa": allow_public_qa,
        "allow_public_excerpt": allow_public_excerpt,
        "allow_public_pdf": allow_public_pdf,
        "allow_public_metadata": allow_public_metadata,
        "official_source_url": "https://example.gov.vn/doc.pdf",
        "approval_evidence": "OFFICIAL_PUBLIC_DOWNLOAD",
        "verification_status": verification_status,
        "last_verified": "2026-12-16",
        "manifest_version": "v2.0",
    }


@pytest.fixture(scope="module")
def qd740_spec_pages() -> list[dict[str, Any]]:
    assert PAGES_V4_PATH.is_file(), f"Missing canonical pages file: {PAGES_V4_PATH}"
    pages: list[dict[str, Any]] = []
    with PAGES_V4_PATH.open("r", encoding="utf-8") as handle:
        for line in handle:
            if (
                "PAGE_IRR_CP_2019_ee0bca33_0004" not in line
                and "PAGE_IRR_CP_2019_ee0bca33_0005" not in line
            ):
                continue
            row = json.loads(line)
            if row.get("page_id") in TARGET_QD740_PAGE_IDS:
                pages.append(row)
    pages.sort(key=lambda p: int(p["page_number"]))
    assert [p["page_id"] for p in pages] == [
        "PAGE_IRR_CP_2019_ee0bca33_0004",
        "PAGE_IRR_CP_2019_ee0bca33_0005",
    ]
    return pages


@pytest.fixture(scope="module")
def qd740_spec_records(qd740_spec_pages: list[dict[str, Any]]):
    records = extract_records_from_units(qd740_spec_pages)
    assert records, "Expected spec-list records from QĐ 740 pages 4-5"
    return records


@pytest.fixture(scope="module")
def qd740_page_context(qd740_spec_pages: list[dict[str, Any]]):
    evidences = [
        Evidence(
            rank=idx + 1,
            evidence_id=str(page["page_id"]),
            doc_id=str(page["doc_id"]),
            page_id=str(page["page_id"]),
            page_number=int(page["page_number"]),
            unit_type="V4PAGE",
            score=1.0,
            text=str(page["raw_text"]),
            source="pages_v4.jsonl",
        )
        for idx, page in enumerate(qd740_spec_pages)
    ]
    return build_context(evidences)


# =============================================================================
# 1. Permissions & Security
# =============================================================================


@pytest.mark.parametrize("restriction_marker", ["RESTRICTED", "NO_REDISTRIBUTION"])
def test_explicit_restriction_beats_allowlist(
    tmp_path: Path, restriction_marker: str
) -> None:
    pdf_rel = "data/raw_pdfs/conflict_doc.pdf"
    pdf_abs = tmp_path / pdf_rel
    pdf_abs.parent.mkdir(parents=True, exist_ok=True)
    pdf_abs.write_bytes(b"%PDF-1.4\n%%EOF\n")

    entry = {
        "doc_id": "IRR_TEST_2025_conflict",
        "source_title": "Tài liệu xung đột phân quyền",
        "publisher": "Test",
        "local_path": pdf_rel,
        "redistribution": restriction_marker,
    }
    classified = classify_manifest_entry(
        entry,
        root=tmp_path,
        allowlist={"IRR_TEST_2025_conflict"},
    )
    assert classified["verification_status"] == UNKNOWN_PENDING_REVIEW
    assert classified["allow_public_qa"] is False
    assert classified["allow_public_excerpt"] is False
    assert classified["allow_public_pdf"] is False
    assert classified["allow_public_metadata"] is False
    assert "CONFLICT" in classified["approval_evidence"]


def test_explicit_restriction_without_allowlist_marks_restricted(tmp_path: Path) -> None:
    entry = {
        "doc_id": "IRR_TEST_2025_restricted",
        "source_title": "Tài liệu hạn chế",
        "redistribution": "RESTRICTED",
    }
    classified = classify_manifest_entry(entry, root=tmp_path, allowlist=set())
    assert classified["verification_status"] == RESTRICTED
    assert classified["allow_public_qa"] is False
    assert classified["allow_public_excerpt"] is False
    assert classified["allow_public_pdf"] is False
    assert classified["allow_public_metadata"] is False


def test_permission_policy_fails_closed_on_missing_manifest(tmp_path: Path) -> None:
    missing_csv = tmp_path / "does_not_exist.csv"
    policy = CorpusPermissionPolicy(tmp_path, manifest_csv=missing_csv)
    assert policy.failed_closed is True
    assert policy.can_public_qa("IRR_CP_2019_ee0bca33") is False
    assert policy.can_public_excerpt("IRR_CP_2019_ee0bca33") is False
    assert policy.can_public_pdf("IRR_CP_2019_ee0bca33") is False
    assert policy.can_public_metadata("IRR_CP_2019_ee0bca33") is False


@pytest.mark.parametrize(
    "malformed_content",
    [
        "",
        "doc_id,title\nIRR_CP_2019_ee0bca33,Missing required columns\n",
        ",".join(MANIFEST_COLUMNS) + "\nIRR_CP_2019_ee0bca33,OnlyTwoColumns\n",
        ",".join(MANIFEST_COLUMNS)
        + "\n"
        + ",".join(
            [
                "IRR_CP_2019_ee0bca33",
                "Title",
                "Pub",
                "Cat",
                "2019",
                "https://example.com",
                "a.pdf",
                "MAYBE_TRUE",  # invalid boolean
                "true",
                "true",
                "true",
                "https://example.com",
                "ev",
                "PUBLIC_APPROVED",
                "2026-12-16",
                "v2.0",
            ]
        )
        + "\n",
    ],
)
def test_permission_policy_fails_closed_on_malformed_manifest(
    tmp_path: Path, malformed_content: str
) -> None:
    bad_csv = tmp_path / "malformed_manifest.csv"
    bad_csv.write_text(malformed_content, encoding="utf-8")
    policy = CorpusPermissionPolicy(tmp_path, manifest_csv=bad_csv)
    assert policy.failed_closed is True
    assert policy.can_public_qa("IRR_CP_2019_ee0bca33") is False
    assert policy.can_public_excerpt("IRR_CP_2019_ee0bca33") is False
    assert policy.can_public_pdf("IRR_CP_2019_ee0bca33") is False


def test_permission_policy_fails_closed_on_duplicate_doc_id(tmp_path: Path) -> None:
    dup_csv = tmp_path / "duplicate_manifest.csv"
    write_permissions_manifest_csv(
        dup_csv,
        [
            _make_manifest_row("IRR_CP_2019_ee0bca33"),
            _make_manifest_row("IRR_CP_2019_ee0bca33"),
        ],
    )
    policy = CorpusPermissionPolicy(tmp_path, manifest_csv=dup_csv)
    assert policy.failed_closed is True
    assert policy.source == "failed_closed_duplicate"
    assert policy.can_public_qa("IRR_CP_2019_ee0bca33") is False
    assert policy.can_public_excerpt("IRR_CP_2019_ee0bca33") is False
    assert policy.can_public_pdf("IRR_CP_2019_ee0bca33") is False


def test_blanket_referenced_qa_env_var_permanently_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VIETIRR_PUBLIC_ALLOW_REFERENCED_QA", "true")
    svc_default = RAGInferenceService(ROOT)
    assert svc_default.allow_referenced_qa is False

    svc_explicit = RAGInferenceService(ROOT, allow_referenced_qa=True)
    assert svc_explicit.allow_referenced_qa is False


# =============================================================================
# 2. Structured Spec-List Extraction (Điều 5 QĐ 740, pages 4–5)
# =============================================================================


@pytest.mark.parametrize(
    ("question", "expected_entity", "expected_val_unit"),
    [
        (
            "Theo Quyết định 740/QĐ-TTg, mực nước chết của hồ Hòa Bình là bao nhiêu mét?",
            "Hồ Hòa Bình",
            "80,00 m",
        ),
        (
            "Theo Quyết định 740/QĐ-TTg, mực nước dâng bình thường của hồ Hòa Bình là bao nhiêu mét?",
            "Hồ Hòa Bình",
            "117,00 m",
        ),
        (
            "Theo Quyết định 740/QĐ-TTg, mực nước lớn nhất kiểm tra của hồ Hòa Bình là bao nhiêu mét?",
            "Hồ Hòa Bình",
            "122,00 m",
        ),
        (
            "Theo Quyết định 740/QĐ-TTg, mực nước dâng bình thường của hồ Sơn La là bao nhiêu mét?",
            "Hồ Sơn La",
            "215,00 m",
        ),
        (
            "Theo Quyết định 740/QĐ-TTg, mực nước chết của hồ Sơn La là bao nhiêu mét?",
            "Hồ Sơn La",
            "175,00 m",
        ),
        (
            "Theo Quyết định 740/QĐ-TTg, mực nước dâng bình thường của hồ Lai Châu là bao nhiêu mét?",
            "Hồ Lai Châu",
            "295,00 m",
        ),
        (
            "Theo Quyết định 740/QĐ-TTg, mực nước chết của hồ Tuyên Quang là bao nhiêu mét?",
            "Hồ Tuyên Quang",
            "90,00 m",
        ),
        (
            "Theo Quyết định 740/QĐ-TTg, mực nước chết của hồ Thác Bà là bao nhiêu mét?",
            "Hồ Thác Bà",
            "46,00 m",
        ),
    ],
)
def test_qd740_spec_list_extraction_and_citation_guard(
    qd740_spec_records: list[Any],
    qd740_page_context: Any,
    question: str,
    expected_entity: str,
    expected_val_unit: str,
) -> None:
    pkg = build_structured_evidence_package(question, qd740_spec_records)
    assert pkg.status == "RESOLVED"
    assert pkg.entity == expected_entity
    assert pkg.direct_answer_eligible is True
    assert pkg.direct_answer_text is not None
    assert expected_val_unit in pkg.direct_answer_text
    assert len(pkg.citations) >= 1
    assert all(c["evidence_id"] in TARGET_QD740_PAGE_IDS for c in pkg.citations)

    # Every direct structured answer must ALSO pass enforce_citation_grounding
    gen = GenerationResult(
        answer=pkg.direct_answer_text,
        citations=pkg.citations,
        abstained=False,
        abstention_reason="",
        evidence_supported=True,
        parse_error="",
        raw_response=json.dumps(
            {
                "answer": pkg.direct_answer_text,
                "citations": pkg.citations,
                "abstained": False,
                "evidence_supported": True,
            },
            ensure_ascii=False,
        ),
    )
    guarded, audit = enforce_citation_grounding(gen, qd740_page_context)
    assert guarded.abstained is False, (
        f"Direct structured answer failed citation guard: {audit}"
    )
    assert audit["action"] == "PASS"
    assert expected_val_unit in guarded.answer
    assert len(guarded.citations) >= 1


# =============================================================================
# 3. Adversarial Citation Guard Tests
# =============================================================================


def test_guard_rejects_right_number_wrong_reservoir_son_la_80m() -> None:
    ev = Evidence(
        rank=1,
        evidence_id="PAGE_IRR_CP_2019_ee0bca33_0004",
        doc_id="IRR_CP_2019_ee0bca33",
        page_id="PAGE_IRR_CP_2019_ee0bca33_0004",
        page_number=4,
        unit_type="TEXT_REGION",
        score=1.0,
        text="2. Hồ Hòa Bình: - Mực nước dâng bình thường: 117,00 m; - Mực nước chết: 80,00 m.",
        source="adversarial_test",
    )
    ctx = build_context([ev])
    gen = GenerationResult(
        answer="Mực nước chết của hồ Sơn La là 80 m.",
        citations=[{"doc_id": ev.doc_id, "page_number": 4, "evidence_id": ev.evidence_id}],
        abstained=False,
        abstention_reason="",
        evidence_supported=True,
        parse_error="",
        raw_response="{}",
    )
    res, audit = enforce_citation_grounding(gen, ctx)
    assert res.abstained is True
    assert audit["action"] == "ABSTAIN"


def test_guard_rejects_right_number_wrong_attribute_dead_level_vs_mndbt_117m() -> None:
    ev = Evidence(
        rank=1,
        evidence_id="PAGE_IRR_CP_2019_ee0bca33_0004",
        doc_id="IRR_CP_2019_ee0bca33",
        page_id="PAGE_IRR_CP_2019_ee0bca33_0004",
        page_number=4,
        unit_type="TEXT_REGION",
        score=1.0,
        text="2. Hồ Hòa Bình: - Mực nước dâng bình thường: 117,00 m.",
        source="adversarial_test",
    )
    ctx = build_context([ev])
    gen = GenerationResult(
        answer="Mực nước chết của hồ Hòa Bình là 117 m.",
        citations=[{"doc_id": ev.doc_id, "page_number": 4, "evidence_id": ev.evidence_id}],
        abstained=False,
        abstention_reason="",
        evidence_supported=True,
        parse_error="",
        raw_response="{}",
    )
    res, audit = enforce_citation_grounding(gen, ctx)
    assert res.abstained is True
    assert audit["action"] == "ABSTAIN"


def test_guard_rejects_right_number_wrong_attribute_dead_level_vs_flood_cut_107m() -> None:
    ev = Evidence(
        rank=1,
        evidence_id="REG_IRR_CP_2019_ee0bca33_P0006_B012",
        doc_id="IRR_CP_2019_ee0bca33",
        page_id="IRR_CP_2019_ee0bca33_P0006",
        page_number=6,
        unit_type="TEXT_REGION",
        score=1.0,
        text="Hồ Hòa Bình được sử dụng dung tích hồ đến cao trình 107 m để cắt lũ.",
        source="adversarial_test",
    )
    ctx = build_context([ev])
    gen = GenerationResult(
        answer="Mực nước chết của hồ Hòa Bình là 107 m.",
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


def test_guard_rejects_wrong_sign_ham_giang_plus_3m_vs_minus_3m() -> None:
    ev = Evidence(
        rank=1,
        evidence_id="TAB_IRR_CTL_2024_9a520097_P0056_01_R005_C005",
        doc_id="IRR_CTL_2024_9a520097",
        page_id="IRR_CTL_2024_9a520097_P0056",
        page_number=56,
        unit_type="TABLE_CELL",
        score=1.0,
        text="Công trình: Cống Hàm Giang; Thông số: Cao trình đáy (m); Giá trị: -3 m.",
        source="adversarial_test",
    )
    ctx = build_context([ev])
    gen = GenerationResult(
        answer="Cao trình đáy cống Hàm Giang là 3 m.",
        citations=[{"doc_id": ev.doc_id, "page_number": 56, "evidence_id": ev.evidence_id}],
        abstained=False,
        abstention_reason="",
        evidence_supported=True,
        parse_error="",
        raw_response="{}",
    )
    res, audit = enforce_citation_grounding(gen, ctx)
    assert res.abstained is True
    assert audit["action"] == "ABSTAIN"


def test_guard_rejects_wrong_unit_31863_billion_m3_per_day_vs_m3_per_s() -> None:
    ev = Evidence(
        rank=1,
        evidence_id="REG_IRR_CP_2019_ee0bca33_P0027_B007",
        doc_id="IRR_CP_2019_ee0bca33",
        page_id="IRR_CP_2019_ee0bca33_P0027",
        page_number=27,
        unit_type="TEXT_REGION",
        score=1.0,
        text="Lũ dạng 1996 chu kỳ 500 năm tại Sơn La có Qmax(m3/s) = 31863 m3/s.",
        source="adversarial_test",
    )
    ctx = build_context([ev])
    gen = GenerationResult(
        answer="Lưu lượng xả lũ lớn nhất hồ Sơn La là 31863 tỷ m3/ngày.",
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


def test_guard_rejects_fabricated_evidence_id() -> None:
    ev = Evidence(
        rank=1,
        evidence_id="PAGE_IRR_CP_2019_ee0bca33_0004",
        doc_id="IRR_CP_2019_ee0bca33",
        page_id="PAGE_IRR_CP_2019_ee0bca33_0004",
        page_number=4,
        unit_type="TEXT_REGION",
        score=1.0,
        text="2. Hồ Hòa Bình: - Mực nước chết: 80,00 m.",
        source="adversarial_test",
    )
    ctx = build_context([ev])
    gen = GenerationResult(
        answer="Mực nước chết của hồ Hòa Bình là 80,00 m.",
        citations=[
            {
                "doc_id": ev.doc_id,
                "page_number": 4,
                "evidence_id": "FAKE_EVIDENCE_ID",
            }
        ],
        abstained=False,
        abstention_reason="",
        evidence_supported=True,
        parse_error="",
        raw_response="{}",
    )
    res, audit = enforce_citation_grounding(gen, ctx)
    assert res.abstained is True
    assert audit["action"] == "ABSTAIN"
    assert audit["reason"] == "NO_EXACT_CONTEXT_CITATION"
