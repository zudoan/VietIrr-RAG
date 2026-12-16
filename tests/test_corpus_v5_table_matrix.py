"""Independent QA Test Suite — Corpus V5 Full Table Matrix & Adversarial Verifier.

Covers:
1. Full 60-cell Table Matrix on QĐ 740 Phụ lục I (PAGE_IRR_CP_2019_ee0bca33_0027):
   5 stations x 3 flood patterns (1969, 1971, 1996) x 2 return periods (300, 500) x 2 attributes (Qmax, W20).
2. Adversarial Swap & Corruption Tests:
   - Swapped entity/column -> Citation Guard rejects (abstained=True).
   - Swapped return period -> Citation Guard rejects (abstained=True).
   - Swapped flood pattern -> Citation Guard rejects (abstained=True).
   - Swapped Qmax vs W20 -> Citation Guard rejects (abstained=True).
   - Positive control -> Citation Guard accepts (abstained=False).
   - Reordered columns in synthetic table -> reconstructor aligns to actual header order.
   - Missing cell in synthetic table (4 values for 5 headers) -> reconstructor flags COLUMN_COUNT_MISMATCH.
3. Cross-document Spec-List Matrix:
   - QĐ 740 Điều 5 (all 7 reservoirs, including cross-page Hồ Huội Quảng).
   - Sông Mã QĐ 214 (IRR_CP_2018_b4331af5, including Hồ Cửa Đạt 1450.0 triệu m³ and cross-page Hồ Hồi Xuân).
   - Ambiguous entity ("Bá Thước" -> AMBIGUOUS_ENTITY).

Also emits one JSONL record per test case to:
  productization_outputs/CORPUS_V5_DOCUMENT_INTELLIGENCE/table_matrix_test_results.jsonl
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from viirr_rag.pipeline import (
    Evidence,
    build_context,
    enforce_citation_grounding,
    parse_generation,
)
from viirr_v5.document_intelligence import reconstruct_flood_tables_from_page
from viirr_v5.knowledge_store import StructuredKnowledgeStore


ROOT = Path(__file__).resolve().parents[1]
STORE_JSONL = ROOT / "data/corpus_v5/structured_records_v5.jsonl"
STORE_SQLITE = ROOT / "data/corpus_v5/knowledge_store_v5.sqlite"
PAGES_JSONL = ROOT / "data/processed/pages.jsonl"
RESULTS_JSONL = (
    ROOT
    / "productization_outputs/CORPUS_V5_DOCUMENT_INTELLIGENCE/table_matrix_test_results.jsonl"
)

QD740_DOC_ID = "IRR_CP_2019_ee0bca33"
QD740_PL1_PAGE_ID = "PAGE_IRR_CP_2019_ee0bca33_0027"
QD214_DOC_ID = "IRR_CP_2018_b4331af5"


# ---------------------------------------------------------------------------
# 1. Exact 60-cell Ground Truth Matrix from PAGE_IRR_CP_2019_ee0bca33_0027
#    Format: (station, return_period_years, flood_year, attribute, expected_val, expected_unit)
# ---------------------------------------------------------------------------

PL1_60_CELL_MATRIX: list[tuple[str, int, int, str, float, str]] = [
    # --- 300 năm | Lũ dạng 1969 ---
    ("Sơn La", 300, 1969, "Qmax", 22100.0, "m³/s"),
    ("Hòa Bình", 300, 1969, "Qmax", 23426.0, "m³/s"),
    ("Tuyên Quang", 300, 1969, "Qmax", 5587.0, "m³/s"),
    ("Thác Bà", 300, 1969, "Qmax", 2282.0, "m³/s"),
    ("Trạm Sơn Tây", 300, 1969, "Qmax", 44202.0, "m³/s"),
    ("Sơn La", 300, 1969, "W20", 19.71, "tỷ m³"),
    ("Hòa Bình", 300, 1969, "W20", 21.27, "tỷ m³"),
    ("Tuyên Quang", 300, 1969, "W20", 3.51, "tỷ m³"),
    ("Thác Bà", 300, 1969, "W20", 1.90, "tỷ m³"),
    ("Trạm Sơn Tây", 300, 1969, "W20", 43.06, "tỷ m³"),
    # --- 300 năm | Lũ dạng 1971 ---
    ("Sơn La", 300, 1971, "Qmax", 18200.0, "m³/s"),
    ("Hòa Bình", 300, 1971, "Qmax", 18949.0, "m³/s"),
    ("Tuyên Quang", 300, 1971, "Qmax", 7129.0, "m³/s"),
    ("Thác Bà", 300, 1971, "Qmax", 3820.0, "m³/s"),
    ("Trạm Sơn Tây", 300, 1971, "Qmax", 44184.0, "m³/s"),
    ("Sơn La", 300, 1971, "W20", 16.73, "tỷ m³"),
    ("Hòa Bình", 300, 1971, "W20", 17.50, "tỷ m³"),
    ("Tuyên Quang", 300, 1971, "W20", 4.70, "tỷ m³"),
    ("Thác Bà", 300, 1971, "W20", 2.40, "tỷ m³"),
    ("Trạm Sơn Tây", 300, 1971, "W20", 43.70, "tỷ m³"),
    # --- 300 năm | Lũ dạng 1996 ---
    ("Sơn La", 300, 1996, "Qmax", 30300.0, "m³/s"),
    ("Hòa Bình", 300, 1996, "Qmax", 32012.0, "m³/s"),
    ("Tuyên Quang", 300, 1996, "Qmax", 4957.0, "m³/s"),
    ("Thác Bà", 300, 1996, "Qmax", 2570.0, "m³/s"),
    ("Trạm Sơn Tây", 300, 1996, "Qmax", 44103.0, "m³/s"),
    ("Sơn La", 300, 1996, "W20", 19.74, "tỷ m³"),
    ("Hòa Bình", 300, 1996, "W20", 22.60, "tỷ m³"),
    ("Tuyên Quang", 300, 1996, "W20", 3.50, "tỷ m³"),
    ("Thác Bà", 300, 1996, "W20", 1.90, "tỷ m³"),
    ("Trạm Sơn Tây", 300, 1996, "W20", 43.60, "tỷ m³"),
    # --- 500 năm | Lũ dạng 1969 ---
    ("Sơn La", 500, 1969, "Qmax", 23442.0, "m³/s"),
    ("Hòa Bình", 500, 1969, "Qmax", 26000.0, "m³/s"),
    ("Tuyên Quang", 500, 1969, "Qmax", 6040.0, "m³/s"),
    ("Thác Bà", 500, 1969, "Qmax", 2420.0, "m³/s"),
    ("Trạm Sơn Tây", 500, 1969, "Qmax", 48500.0, "m³/s"),
    ("Sơn La", 500, 1969, "W20", 21.63, "tỷ m³"),
    ("Hòa Bình", 500, 1969, "W20", 23.37, "tỷ m³"),
    ("Tuyên Quang", 500, 1969, "W20", 3.76, "tỷ m³"),
    ("Thác Bà", 500, 1969, "W20", 1.98, "tỷ m³"),
    ("Trạm Sơn Tây", 500, 1969, "W20", 46.68, "tỷ m³"),
    # --- 500 năm | Lũ dạng 1971 ---
    ("Sơn La", 500, 1971, "Qmax", 19500.0, "m³/s"),
    ("Hòa Bình", 500, 1971, "Qmax", 20600.0, "m³/s"),
    ("Tuyên Quang", 500, 1971, "Qmax", 7968.0, "m³/s"),
    ("Thác Bà", 500, 1971, "Qmax", 4070.0, "m³/s"),
    ("Trạm Sơn Tây", 500, 1971, "Qmax", 48500.0, "m³/s"),
    ("Sơn La", 500, 1971, "W20", 18.04, "tỷ m³"),
    ("Hòa Bình", 500, 1971, "W20", 18.92, "tỷ m³"),
    ("Tuyên Quang", 500, 1971, "W20", 5.19, "tỷ m³"),
    ("Thác Bà", 500, 1971, "W20", 2.87, "tỷ m³"),
    ("Trạm Sơn Tây", 500, 1971, "W20", 47.63, "tỷ m³"),
    # --- 500 năm | Lũ dạng 1996 ---
    ("Sơn La", 500, 1996, "Qmax", 31863.0, "m³/s"),
    ("Hòa Bình", 500, 1996, "Qmax", 33671.0, "m³/s"),
    ("Tuyên Quang", 500, 1996, "Qmax", 5480.0, "m³/s"),
    ("Thác Bà", 500, 1996, "Qmax", 2771.0, "m³/s"),
    ("Trạm Sơn Tây", 500, 1996, "Qmax", 48500.0, "m³/s"),
    ("Sơn La", 500, 1996, "W20", 21.44, "tỷ m³"),
    ("Hòa Bình", 500, 1996, "W20", 24.59, "tỷ m³"),
    ("Tuyên Quang", 500, 1996, "W20", 3.80, "tỷ m³"),
    ("Thác Bà", 500, 1996, "W20", 2.15, "tỷ m³"),
    ("Trạm Sơn Tây", 500, 1996, "W20", 47.51, "tỷ m³"),
]


# ---------------------------------------------------------------------------
# 2. Cross-document Spec-List Ground Truth Matrix
#    Format: (case_id, doc_id, entity, attribute, expected_val, expected_unit, expected_page)
# ---------------------------------------------------------------------------

QD740_DIEU5_SPECS: list[tuple[str, str, str, str, float, str, int]] = [
    # All 7 reservoirs in QĐ 740 Điều 5 (pages 4-6, including cross-page Hồ Huội Quảng)
    ("SPEC_QD740_SON_LA_MNDBT", QD740_DOC_ID, "Hồ Sơn La", "muc_nuoc_dang_binh_thuong", 215.0, "m", 4),
    ("SPEC_QD740_SON_LA_MNC", QD740_DOC_ID, "Hồ Sơn La", "muc_nuoc_chet", 175.0, "m", 4),
    ("SPEC_QD740_SON_LA_W_TB", QD740_DOC_ID, "Hồ Sơn La", "dung_tich_toan_bo", 9260.0, "triệu m³", 4),
    ("SPEC_QD740_HOA_BINH_MNDBT", QD740_DOC_ID, "Hồ Hòa Bình", "muc_nuoc_dang_binh_thuong", 117.0, "m", 4),
    ("SPEC_QD740_HOA_BINH_MNC", QD740_DOC_ID, "Hồ Hòa Bình", "muc_nuoc_chet", 80.0, "m", 4),
    ("SPEC_QD740_HOA_BINH_W_TB", QD740_DOC_ID, "Hồ Hòa Bình", "dung_tich_toan_bo", 9862.0, "triệu m³", 4),
    ("SPEC_QD740_THAC_BA_MNDBT", QD740_DOC_ID, "Hồ Thác Bà", "muc_nuoc_dang_binh_thuong", 58.0, "m", 5),
    ("SPEC_QD740_THAC_BA_W_TB", QD740_DOC_ID, "Hồ Thác Bà", "dung_tich_toan_bo", 2940.0, "triệu m³", 5),
    ("SPEC_QD740_TUYEN_QUANG_MNDBT", QD740_DOC_ID, "Hồ Tuyên Quang", "muc_nuoc_dang_binh_thuong", 120.0, "m", 5),
    ("SPEC_QD740_TUYEN_QUANG_W_TB", QD740_DOC_ID, "Hồ Tuyên Quang", "dung_tich_toan_bo", 2260.0, "triệu m³", 5),
    ("SPEC_QD740_LAI_CHAU_MNDBT", QD740_DOC_ID, "Hồ Lai Châu", "muc_nuoc_dang_binh_thuong", 295.0, "m", 5),
    ("SPEC_QD740_LAI_CHAU_W_TB", QD740_DOC_ID, "Hồ Lai Châu", "dung_tich_toan_bo", 1215.1, "triệu m³", 5),
    ("SPEC_QD740_BAN_CHAT_MNDBT", QD740_DOC_ID, "Hồ Bản Chát", "muc_nuoc_dang_binh_thuong", 475.0, "m", 5),
    ("SPEC_QD740_BAN_CHAT_W_TB", QD740_DOC_ID, "Hồ Bản Chát", "dung_tich_toan_bo", 2137.7, "triệu m³", 5),
    # Cross-page Hồ Huội Quảng (page 5 water levels + page 6 capacities)
    ("SPEC_QD740_HUOI_QUANG_MNDBT_P5", QD740_DOC_ID, "Hồ Huội Quảng", "muc_nuoc_dang_binh_thuong", 370.0, "m", 5),
    ("SPEC_QD740_HUOI_QUANG_MNC_P5", QD740_DOC_ID, "Hồ Huội Quảng", "muc_nuoc_chet", 368.0, "m", 5),
    ("SPEC_QD740_HUOI_QUANG_W_TB_P6", QD740_DOC_ID, "Hồ Huội Quảng", "dung_tich_toan_bo", 184.2, "triệu m³", 6),
    ("SPEC_QD740_HUOI_QUANG_W_HI_P6", QD740_DOC_ID, "Hồ Huội Quảng", "dung_tich_huu_ich", 16.3, "triệu m³", 6),
]

QD214_SONG_MA_SPECS: list[tuple[str, str, str, str, float, str, int]] = [
    # Sông Mã QĐ 214 (IRR_CP_2018_b4331af5), including Cửa Đạt 1450.0 triệu m³ & cross-page Hồ Hồi Xuân
    ("SPEC_QD214_CUA_DAT_W_TB", QD214_DOC_ID, "Hồ Cửa Đạt", "dung_tich_toan_bo", 1450.0, "triệu m³", 5),
    ("SPEC_QD214_CUA_DAT_W_HI", QD214_DOC_ID, "Hồ Cửa Đạt", "dung_tich_huu_ich", 793.7, "triệu m³", 5),
    ("SPEC_QD214_CUA_DAT_MNDBT", QD214_DOC_ID, "Hồ Cửa Đạt", "muc_nuoc_dang_binh_thuong", 110.0, "m", 5),
    ("SPEC_QD214_CUA_DAT_MNC", QD214_DOC_ID, "Hồ Cửa Đạt", "muc_nuoc_chet", 73.0, "m", 5),
    # Cross-page Hồ Hồi Xuân (page 5 flood levels + page 6 MNDBT/MNC/capacities)
    ("SPEC_QD214_HOI_XUAN_MNLNKT_P5", QD214_DOC_ID, "Hồ Hồi Xuân", "muc_nuoc_lon_nhat_kiem_tra", 86.05, "m", 5),
    ("SPEC_QD214_HOI_XUAN_MNLNTK_P5", QD214_DOC_ID, "Hồ Hồi Xuân", "muc_nuoc_lon_nhat_thiet_ke", 80.93, "m", 5),
    ("SPEC_QD214_HOI_XUAN_MNDBT_P6", QD214_DOC_ID, "Hồ Hồi Xuân", "muc_nuoc_dang_binh_thuong", 80.0, "m", 6),
    ("SPEC_QD214_HOI_XUAN_MNC_P6", QD214_DOC_ID, "Hồ Hồi Xuân", "muc_nuoc_chet", 78.5, "m", 6),
    ("SPEC_QD214_HOI_XUAN_W_TB_P6", QD214_DOC_ID, "Hồ Hồi Xuân", "dung_tich_toan_bo", 63.38, "triệu m³", 6),
    ("SPEC_QD214_HOI_XUAN_W_HI_P6", QD214_DOC_ID, "Hồ Hồi Xuân", "dung_tich_huu_ich", 7.73, "triệu m³", 6),
    # Additional Sông Mã reservoirs & dam
    ("SPEC_QD214_HUA_NA_W_TB", QD214_DOC_ID, "Hồ Hủa Na", "dung_tich_toan_bo", 569.35, "triệu m³", 4),
    ("SPEC_QD214_DONG_VAN_W_TB", QD214_DOC_ID, "Hồ Đồng Văn", "dung_tich_toan_bo", 5.2, "triệu m³", 4),
    ("SPEC_QD214_TRUNG_SON_W_TB", QD214_DOC_ID, "Hồ Trung Sơn", "dung_tich_toan_bo", 348.5, "triệu m³", 5),
    ("SPEC_QD214_BA_THUOC_1_W_TB", QD214_DOC_ID, "Hồ Bá Thước 1", "dung_tich_toan_bo", 16.96, "triệu m³", 6),
    ("SPEC_QD214_BA_THUOC_2_W_TB", QD214_DOC_ID, "Hồ Bá Thước 2", "dung_tich_toan_bo", 44.18, "triệu m³", 6),
    ("SPEC_QD214_CAM_THUY_1_W_TB", QD214_DOC_ID, "Hồ Cẩm Thủy 1", "dung_tich_toan_bo", 14.84, "triệu m³", 6),
    ("SPEC_QD214_BAI_THUONG_MNDBT", QD214_DOC_ID, "Đập Bái Thượng", "muc_nuoc_dang_binh_thuong", 17.2, "m", 6),
]


# ---------------------------------------------------------------------------
# Fixtures & JSONL Results Collector
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def knowledge_store() -> StructuredKnowledgeStore:
    assert STORE_SQLITE.exists(), f"Missing Corpus V5 SQLite store: {STORE_SQLITE}"
    return StructuredKnowledgeStore(jsonl_path=STORE_JSONL, sqlite_path=STORE_SQLITE)


@pytest.fixture(scope="module")
def pl1_page_context():
    """Build Citation Guard context from real PAGE_IRR_CP_2019_ee0bca33_0027 text."""
    page_text = None
    with PAGES_JSONL.open("r", encoding="utf-8") as fh:
        for line in fh:
            d = json.loads(line)
            if d.get("page_id") == QD740_PL1_PAGE_ID:
                page_text = d.get("raw_text") or d.get("text") or d.get("normalized_text")
                break
    assert page_text, f"Could not load source text for {QD740_PL1_PAGE_ID}"
    ev = Evidence(
        rank=1,
        evidence_id=QD740_PL1_PAGE_ID,
        doc_id=QD740_DOC_ID,
        page_id=QD740_PL1_PAGE_ID,
        page_number=27,
        unit_type="PAGE",
        score=1.0,
        text=page_text,
        source="corpus_v5_qa",
    )
    return build_context([ev], budget_tokens=4000)


@pytest.fixture(scope="module")
def results_recorder():
    """Collect one JSONL record per test case and flush to RESULTS_JSONL on module teardown."""
    records: list[dict[str, Any]] = []
    yield records
    RESULTS_JSONL.parent.mkdir(parents=True, exist_ok=True)
    with RESULTS_JSONL.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------------------
# Test Group 1: Full 60-cell Table Matrix on QĐ 740 Phụ lục I
# ---------------------------------------------------------------------------

assert len(PL1_60_CELL_MATRIX) == 60, f"Expected 60 cells, got {len(PL1_60_CELL_MATRIX)}"


@pytest.mark.parametrize(
    "station,return_period_years,flood_year,attribute,expected_value,expected_unit",
    PL1_60_CELL_MATRIX,
    ids=[
        f"PL1_{rp}yr_{fy}_{attr}_{st.replace(' ', '_')}"
        for st, rp, fy, attr, _, _ in PL1_60_CELL_MATRIX
    ],
)
def test_pl1_60_cell_matrix_lookup(
    knowledge_store: StructuredKnowledgeStore,
    results_recorder: list[dict[str, Any]],
    station: str,
    return_period_years: int,
    flood_year: int,
    attribute: str,
    expected_value: float,
    expected_unit: str,
):
    case_id = f"PL1_{return_period_years}yr_{flood_year}_{attribute}_{station.replace(' ', '_')}"
    res = knowledge_store.lookup(
        entity=station,
        attribute=attribute,
        conditions={
            "return_period_years": return_period_years,
            "flood_year": flood_year,
        },
        allowed_doc_ids=[QD740_DOC_ID],
    )

    rec = res.records[0] if res.records else None
    passed = (
        res.status == "RESOLVED"
        and len(res.records) == 1
        and rec is not None
        and rec.normalized_value is not None
        and abs(rec.normalized_value - expected_value) < 1e-6
        and rec.normalized_unit == expected_unit
        and rec.canonical_evidence_id == QD740_PL1_PAGE_ID
        and rec.page_number == 27
    )

    results_recorder.append(
        {
            "case_id": case_id,
            "category": "pl1_60_cell_matrix",
            "document_id": QD740_DOC_ID,
            "page_id": QD740_PL1_PAGE_ID,
            "entity": station,
            "attribute": attribute,
            "conditions": {
                "return_period_years": return_period_years,
                "flood_year": flood_year,
            },
            "expected_value": expected_value,
            "expected_unit": expected_unit,
            "actual_status": res.status,
            "actual_value": rec.normalized_value if rec else None,
            "actual_unit": rec.normalized_unit if rec else None,
            "actual_record_id": rec.record_id if rec else None,
            "validation_status": rec.validation_status if rec else None,
            "passed": passed,
        }
    )

    assert res.status == "RESOLVED", f"{case_id}: expected RESOLVED, got {res.status}"
    assert len(res.records) == 1, f"{case_id}: expected 1 record, got {len(res.records)}"
    assert rec is not None
    assert rec.normalized_value == pytest.approx(expected_value, abs=1e-6), (
        f"{case_id}: expected {expected_value}, got {rec.normalized_value}"
    )
    assert rec.normalized_unit == expected_unit, (
        f"{case_id}: expected unit {expected_unit!r}, got {rec.normalized_unit!r}"
    )
    assert rec.canonical_evidence_id == QD740_PL1_PAGE_ID
    assert rec.page_number == 27


# ---------------------------------------------------------------------------
# Test Group 2: Adversarial Swap & Corruption Tests
# ---------------------------------------------------------------------------

ADVERSARIAL_CITATION_GUARD_CASES: list[tuple[str, str, bool, str]] = [
    (
        "ADV_SWAP_ENTITY_COLUMN",
        "Tại hồ Hòa Bình, Qmax (lũ dạng năm 1996, chu kỳ 500 năm) là 31863 m3/s.",
        True,
        "Swapped entity/column: Hòa Bình 1996 500-yr claimed as Sơn La's 31863 m3/s",
    ),
    (
        "ADV_SWAP_RETURN_PERIOD",
        "Tại hồ Sơn La, Qmax (lũ dạng năm 1996, chu kỳ 500 năm) là 30300 m3/s.",
        True,
        "Swapped return period: Sơn La 1996 500-yr claimed as 300-yr's 30300 m3/s",
    ),
    (
        "ADV_SWAP_FLOOD_PATTERN",
        "Tại hồ Sơn La, Qmax (lũ dạng năm 1996, chu kỳ 300 năm) là 22100 m3/s.",
        True,
        "Swapped flood pattern: Sơn La 1996 300-yr claimed as 1969's 22100 m3/s",
    ),
    (
        "ADV_SWAP_QMAX_VS_W20",
        "Tại hồ Sơn La, Qmax (lũ dạng năm 1996, chu kỳ 300 năm) là 19,74 tỷ m3.",
        True,
        "Swapped attribute: Qmax claimed with W20 value 19,74 tỷ m3",
    ),
    (
        "POS_CONTROL_HOA_BINH_1996_500_QMAX",
        "Tại hồ Hòa Bình, Qmax (lũ dạng năm 1996, chu kỳ 500 năm) là 33671 m3/s.",
        False,
        "Positive control: exact Hòa Bình 1996 500-yr Qmax = 33671 m3/s must PASS",
    ),
]


@pytest.mark.parametrize(
    "case_id,answer_text,expect_abstained,description",
    ADVERSARIAL_CITATION_GUARD_CASES,
    ids=[c[0] for c in ADVERSARIAL_CITATION_GUARD_CASES],
)
def test_adversarial_citation_guard_swaps(
    pl1_page_context,
    results_recorder: list[dict[str, Any]],
    case_id: str,
    answer_text: str,
    expect_abstained: bool,
    description: str,
):
    raw_payload = json.dumps(
        {
            "answer": answer_text,
            "citations": [
                {
                    "doc_id": QD740_DOC_ID,
                    "page_number": 27,
                    "evidence_id": QD740_PL1_PAGE_ID,
                }
            ],
            "abstained": False,
            "abstention_reason": "",
            "evidence_supported": True,
        },
        ensure_ascii=False,
    )
    parsed = parse_generation(raw_payload)
    res, audit = enforce_citation_grounding(parsed, pl1_page_context)

    expected_action = "ABSTAIN" if expect_abstained else "PASS"
    passed = (res.abstained is expect_abstained) and (audit.get("action") == expected_action)

    results_recorder.append(
        {
            "case_id": case_id,
            "category": "adversarial_citation_guard",
            "document_id": QD740_DOC_ID,
            "page_id": QD740_PL1_PAGE_ID,
            "description": description,
            "answer_text": answer_text,
            "expected_abstained": expect_abstained,
            "actual_abstained": res.abstained,
            "audit_action": audit.get("action"),
            "audit_reason": audit.get("reason"),
            "passed": passed,
        }
    )

    assert res.abstained is expect_abstained, (
        f"{case_id}: expected abstained={expect_abstained}, got {res.abstained} (audit={audit})"
    )
    assert audit.get("action") == expected_action


def test_adversarial_reordered_columns_synthetic(results_recorder: list[dict[str, Any]]):
    """Reordered columns (Hòa Bình BEFORE Sơn La) must align to ACTUAL header order, not a fixed list."""
    synthetic_page = {
        "doc_id": "SYNTH_DOC_REORDER",
        "page_id": "PAGE_SYNTH_DOC_REORDER_0001",
        "page_number": 1,
        "raw_text": "\n".join(
            [
                "2. Lũ có chu kỳ lặp lại 500 năm.",
                "c) Lũ dạng 1996",
                "Địa điểm (Hồ)",
                "Hòa Bình",
                "Sơn La",
                "Tuyên Quang",
                "Qmax(m3/s)",
                "33671",
                "31863",
                "5480",
                "W20 ngày(tỷ m3)",
                "24,59",
                "21,44",
                "3,80",
            ]
        ),
    }

    tables = reconstruct_flood_tables_from_page(synthetic_page)
    assert len(tables) == 1
    tbl = tables[0]

    by_key = {(c.entity_raw, c.attribute_raw): (c.normalized_value, c.col_index) for c in tbl.cells}
    passed = (
        tbl.alignment_valid is True
        and tbl.column_headers == ["Hòa Bình", "Sơn La", "Tuyên Quang"]
        and by_key.get(("Hòa Bình", "Qmax")) == (33671.0, 0)
        and by_key.get(("Sơn La", "Qmax")) == (31863.0, 1)
        and by_key.get(("Tuyên Quang", "Qmax")) == (5480.0, 2)
        and by_key.get(("Hòa Bình", "W20 ngày")) == (24.59, 0)
        and by_key.get(("Sơn La", "W20 ngày")) == (21.44, 1)
        and by_key.get(("Tuyên Quang", "W20 ngày")) == (3.80, 2)
    )

    results_recorder.append(
        {
            "case_id": "ADV_SYNTHETIC_REORDERED_COLUMNS",
            "category": "adversarial_table_reconstructor",
            "description": "Hòa Bình placed BEFORE Sơn La; reconstructor must bind by actual column index",
            "column_headers": tbl.column_headers,
            "alignment_valid": tbl.alignment_valid,
            "extracted_cells": {f"{k[0]}|{k[1]}": v[0] for k, v in by_key.items()},
            "passed": passed,
        }
    )

    assert tbl.alignment_valid is True
    assert tbl.column_headers == ["Hòa Bình", "Sơn La", "Tuyên Quang"]
    assert by_key[("Hòa Bình", "Qmax")] == (33671.0, 0)
    assert by_key[("Sơn La", "Qmax")] == (31863.0, 1)
    assert by_key[("Tuyên Quang", "Qmax")] == (5480.0, 2)
    assert by_key[("Hòa Bình", "W20 ngày")] == (24.59, 0)
    assert by_key[("Sơn La", "W20 ngày")] == (21.44, 1)
    assert by_key[("Tuyên Quang", "W20 ngày")] == (3.80, 2)


def test_adversarial_missing_cell_column_count_mismatch(results_recorder: list[dict[str, Any]]):
    """Missing cell (4 values for 5 headers) must flag COLUMN_COUNT_MISMATCH instead of silently shifting."""
    synthetic_page = {
        "doc_id": "SYNTH_DOC_MISSING_CELL",
        "page_id": "PAGE_SYNTH_DOC_MISSING_CELL_0001",
        "page_number": 1,
        "raw_text": "\n".join(
            [
                "1. Lũ có chu kỳ lặp lại 300 năm.",
                "a) Lũ dạng 1969",
                "Địa điểm (Hồ)",
                "Sơn La",
                "Hòa Bình",
                "Tuyên Quang",
                "Thác Bà",
                "Trạm Sơn Tây",
                "Qmax(m3/s)",
                "22100",
                "23426",
                "5.587",
                "44202",  # Only 4 values for 5 headers!
            ]
        ),
    }

    tables = reconstruct_flood_tables_from_page(synthetic_page)
    assert len(tables) == 1
    tbl = tables[0]

    has_mismatch_flag = any("COLUMN_COUNT_MISMATCH" in issue for issue in tbl.issues)
    passed = (tbl.alignment_valid is False) and has_mismatch_flag and (len(tbl.cells) == 0)

    results_recorder.append(
        {
            "case_id": "ADV_SYNTHETIC_MISSING_CELL_MISMATCH",
            "category": "adversarial_table_reconstructor",
            "description": "4 values for 5 headers must flag COLUMN_COUNT_MISMATCH and emit 0 shifted cells",
            "alignment_valid": tbl.alignment_valid,
            "issues": tbl.issues,
            "extracted_cell_count": len(tbl.cells),
            "passed": passed,
        }
    )

    assert tbl.alignment_valid is False
    assert has_mismatch_flag, f"Expected COLUMN_COUNT_MISMATCH in {tbl.issues}"
    assert len(tbl.cells) == 0, "Corrupted row must not silently emit shifted cells"


# ---------------------------------------------------------------------------
# Test Group 3: Cross-document Spec-List Matrix (QĐ 740 Điều 5 & Sông Mã QĐ 214)
# ---------------------------------------------------------------------------

ALL_SPEC_LIST_CASES = QD740_DIEU5_SPECS + QD214_SONG_MA_SPECS


@pytest.mark.parametrize(
    "case_id,doc_id,entity,attribute,expected_value,expected_unit,expected_page",
    ALL_SPEC_LIST_CASES,
    ids=[c[0] for c in ALL_SPEC_LIST_CASES],
)
def test_cross_document_spec_list_matrix(
    knowledge_store: StructuredKnowledgeStore,
    results_recorder: list[dict[str, Any]],
    case_id: str,
    doc_id: str,
    entity: str,
    attribute: str,
    expected_value: float,
    expected_unit: str,
    expected_page: int,
):
    res = knowledge_store.lookup(
        entity=entity,
        attribute=attribute,
        allowed_doc_ids=[doc_id],
    )
    rec = res.records[0] if res.records else None
    passed = (
        res.status == "RESOLVED"
        and rec is not None
        and rec.normalized_value is not None
        and abs(rec.normalized_value - expected_value) < 1e-6
        and rec.normalized_unit == expected_unit
        and rec.page_number == expected_page
    )

    results_recorder.append(
        {
            "case_id": case_id,
            "category": "cross_document_spec_list",
            "document_id": doc_id,
            "entity": entity,
            "attribute": attribute,
            "expected_value": expected_value,
            "expected_unit": expected_unit,
            "expected_page": expected_page,
            "actual_status": res.status,
            "actual_value": rec.normalized_value if rec else None,
            "actual_unit": rec.normalized_unit if rec else None,
            "actual_page": rec.page_number if rec else None,
            "validation_status": rec.validation_status if rec else None,
            "passed": passed,
        }
    )

    assert res.status == "RESOLVED", f"{case_id}: expected RESOLVED, got {res.status}"
    assert rec is not None
    assert rec.normalized_value == pytest.approx(expected_value, abs=1e-6)
    assert rec.normalized_unit == expected_unit
    assert rec.page_number == expected_page


def test_ambiguous_entity_ba_thuoc(
    knowledge_store: StructuredKnowledgeStore,
    results_recorder: list[dict[str, Any]],
):
    """Querying ambiguous entity 'Bá Thước' must fail closed with AMBIGUOUS_ENTITY."""
    res = knowledge_store.lookup(
        entity="Bá Thước",
        attribute="dung_tich_toan_bo",
        allowed_doc_ids=[QD214_DOC_ID],
    )
    expected_candidates = {"Hồ Bá Thước 1", "Hồ Bá Thước 2"}
    actual_candidates = set(res.entity_candidates)
    passed = (
        res.status == "AMBIGUOUS_ENTITY"
        and expected_candidates.issubset(actual_candidates)
        and len(res.records) == 0
    )

    results_recorder.append(
        {
            "case_id": "SPEC_AMBIGUOUS_ENTITY_BA_THUOC",
            "category": "ambiguity_fail_closed",
            "document_id": QD214_DOC_ID,
            "entity": "Bá Thước",
            "attribute": "dung_tich_toan_bo",
            "expected_status": "AMBIGUOUS_ENTITY",
            "actual_status": res.status,
            "entity_candidates": res.entity_candidates,
            "passed": passed,
        }
    )

    assert res.status == "AMBIGUOUS_ENTITY"
    assert expected_candidates.issubset(actual_candidates)
    assert len(res.records) == 0


def test_numbered_reservoir_entity_guard_and_cross_swap_rejection(results_recorder: list[dict[str, Any]]):
    """Numbered reservoir names (Bá Thước 1, Bá Thước 2, Cẩm Thủy 1) must pass exact Guard and reject cross-swaps."""
    pages_path = ROOT / "data" / "pages.jsonl"
    p6_text = ""
    with pages_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            row = json.loads(line)
            if row.get("page_id") == f"PAGE_{QD214_DOC_ID}_0006":
                p6_text = str(row.get("raw_text") or "")
                break
    assert p6_text, "Expected QĐ 214 page 6 in data/pages.jsonl"
    ev = Evidence(
        rank=1,
        evidence_id=f"PAGE_{QD214_DOC_ID}_0006",
        doc_id=QD214_DOC_ID,
        page_id=f"PAGE_{QD214_DOC_ID}_0006",
        page_number=6,
        unit_type="PAGE",
        score=10.0,
        text=p6_text,
        source="corpus_v5_knowledge_store",
    )
    ctx = build_context([ev], budget_tokens=4000)
    cases = [
        ("NUM_ENT_CAM_THUY_1_MNC", "Giá trị Mực nước chết tại Hồ Cẩm Thủy 1 là 25,50 m.", False),
        ("NUM_ENT_BA_THUOC_1_MNDBT", "Giá trị Mực nước dâng bình thường tại Hồ Bá Thước 1 là 54,00 m.", False),
        ("NUM_ENT_BA_THUOC_2_MNDBT", "Giá trị Mực nước dâng bình thường tại Hồ Bá Thước 2 là 41,00 m.", False),
        ("NUM_ENT_SWAP_BT1_41", "Giá trị Mực nước dâng bình thường tại Hồ Bá Thước 1 là 41,00 m.", True),
        ("NUM_ENT_SWAP_BT2_54", "Giá trị Mực nước dâng bình thường tại Hồ Bá Thước 2 là 54,00 m.", True),
    ]
    for cid, ans_txt, expect_abstained in cases:
        raw_payload = json.dumps(
            {
                "answer": ans_txt,
                "citations": [{"doc_id": QD214_DOC_ID, "page_number": 6, "evidence_id": f"PAGE_{QD214_DOC_ID}_0006"}],
                "abstained": False,
                "abstention_reason": "",
                "evidence_supported": True,
            },
            ensure_ascii=False,
        )
        parsed = parse_generation(raw_payload)
        res, audit = enforce_citation_grounding(parsed, ctx)
        passed = res.abstained is expect_abstained
        results_recorder.append(
            {
                "case_id": cid,
                "category": "numbered_entity_guard",
                "document_id": QD214_DOC_ID,
                "expected_abstained": expect_abstained,
                "actual_abstained": res.abstained,
                "audit_action": audit.get("action"),
                "audit_reason": audit.get("reason"),
                "passed": passed,
            }
        )
        assert res.abstained is expect_abstained, f"{cid}: audit={audit}"

