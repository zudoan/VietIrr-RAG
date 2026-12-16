from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from viirr_api.repository import PhaseERepository
from viirr_retrieval.structured_evidence import (
    StructuredRecord,
    build_structured_evidence_package,
    expand_inherited_headers,
    extract_records_from_table_dict,
    extract_records_from_units,
)
from viirr_retrieval.table_aware import TableAwareEvidenceResolver

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def repo() -> PhaseERepository:
    return PhaseERepository(ROOT)


def test_inherited_multi_level_headers() -> None:
    headers = [
        "Trạm",
        "Mực nước lớn nhất thực đo (m) — 01/10",
        "02/10",
        "03/10",
        "Mực nước lớn nhất dự báo (m) — 04/10",
        "05/10",
        "Xu thế",
    ]
    expanded = expand_inherited_headers(headers)
    assert expanded[2] == "Mực nước lớn nhất thực đo (m) — 02/10"
    assert expanded[3] == "Mực nước lớn nhất thực đo (m) — 03/10"
    assert expanded[5] == "Mực nước lớn nhất dự báo (m) — 05/10"
    assert expanded[6] == "Xu thế"


def test_nam_dinh_rainfall_frequencies_from_v4page(repo: PhaseERepository) -> None:
    # V4_IWRP_2021_3031564c has no tables.jsonl entry; parsed deterministically from V4PAGE
    assert not any(
        c["doc_id"] == "V4_IWRP_2021_3031564c" for c in repo.cell_by_id.values()
    )
    for freq, expected_val in [("25%", "430"), ("50%", "349"), ("75%", "284"), ("90%", "238")]:
        q = f"Lượng mưa vụ Đông Xuân ứng với tần suất {freq} tại Nam Định là bao nhiêu mm?"
        pkg = repo.resolve_structured_evidence(q)
        assert pkg.status == "RESOLVED"
        assert pkg.entity == "Nam Định"
        assert len(pkg.records) == 1
        rec = pkg.records[0]
        assert rec.value == expected_val
        assert rec.unit == "mm"
        assert rec.canonical_cell_id == "REG_V4_IWRP_2021_3031564c_P0004_V4PAGE"
        assert rec.source_kind == "v4page_table_block"
        assert pkg.direct_answer_eligible is True
        assert expected_val in (pkg.direct_answer_text or "")


def test_tan_hung_and_long_xuyen_all_3_alarm_levels_same_row(repo: PhaseERepository) -> None:
    for station, expected_vals, expected_row in [
        ("Tân Hưng", ["2,20", "2,80", "3,50"], 4),
        ("Long Xuyên", ["1,90", "2,20", "2,50"], 19),
    ]:
        q = f"Theo bản tin ĐBSCL ngày 04/10/2026, mực nước báo động I, II, III tại trạm {station} là bao nhiêu mét?"
        pkg = repo.resolve_structured_evidence(q)
        assert pkg.status == "RESOLVED"
        assert pkg.entity == station
        assert len(pkg.records) == 3
        assert {r.row_index for r in pkg.records} == {expected_row}
        assert {r.table_id for r in pkg.records} == {"TAB_IRR_SIWRP_2026_cd19368f_P0001_01"} or len({r.table_id for r in pkg.records}) == 1
        assert [r.value for r in pkg.records] == expected_vals
        assert all(r.unit == "m" for r in pkg.records)
        assert all(r.canonical_cell_id in repo.cell_by_id for r in pkg.records)


def test_table_aware_resolver_returns_all_3_alarm_cells_same_row(repo: PhaseERepository) -> None:
    table_unit = repo.unit_by_id["TAB_IRR_SIWRP_2026_cd19368f_P0001_01"]
    resolver = TableAwareEvidenceResolver([table_unit])
    q = "Theo bản tin ĐBSCL ngày 04/10/2026, mực nước báo động I, II, III tại trạm Tân Hưng là bao nhiêu mét?"
    resolved = resolver.resolve(q, [{"page_id": table_unit["page_id"]}], max_facts=5)
    assert len(resolved) >= 3
    params = [r["parameter"] for r in resolved[:3]]
    assert set(params) == {"BĐ I", "BĐ II", "BĐ III"}
    assert len({r["row_id"] for r in resolved[:3]}) == 1


def test_ham_giang_two_attributes_same_row(repo: PhaseERepository) -> None:
    q = "Cho biết bề rộng và cao trình đáy của cống Hàm Giang?"
    pkg = repo.resolve_structured_evidence(q)
    assert pkg.status == "RESOLVED"
    assert pkg.entity == "Hàm Giang"
    assert len(pkg.records) == 2
    assert [r.value for r in pkg.records] == ["5", "-3"]
    assert {r.row_index for r in pkg.records} == {5}
    assert all(r.canonical_cell_id in repo.cell_by_id for r in pkg.records)


def test_an_long_forecast_04_10(repo: PhaseERepository) -> None:
    q = "Mực nước lớn nhất dự báo của trạm An Long ngày 04/10/2026 là bao nhiêu?"
    # Across all bulletins, different issue dates have different 04/10 forecasts -> CONFLICT
    pkg_all = repo.resolve_structured_evidence(q)
    assert pkg_all.status == "CONFLICT"
    assert pkg_all.direct_answer_eligible is False

    # Scoped to the 04/10 bulletin -> RESOLVED to 2,73 m
    pkg = repo.resolve_structured_evidence(q, allowed_doc_ids={"IRR_SIWRP_2026_cd19368f"})
    assert pkg.status == "RESOLVED"
    assert pkg.entity == "An Long"
    assert len(pkg.records) == 1
    assert pkg.records[0].value == "2,73"
    assert pkg.records[0].unit == "m"
    assert pkg.records[0].canonical_cell_id == "TAB_IRR_SIWRP_2026_cd19368f_P0001_01_R012_C012"


def test_son_la_qmax_1996_300yr_from_ocr_units(repo: PhaseERepository) -> None:
    q = "Theo Quyết định 740/QĐ-TTg, đối với lũ dạng năm 1996 chu kỳ lặp lại 300 năm, lưu lượng Qmax tại hồ Sơn La là bao nhiêu m3/s?"
    pkg = repo.resolve_structured_evidence(q)
    assert pkg.status == "RESOLVED"
    assert pkg.entity == "Sơn La"
    assert len(pkg.records) == 1
    assert pkg.records[0].value == "30300"
    assert pkg.records[0].unit == "m3/s"
    assert pkg.records[0].canonical_cell_id == "REG_IRR_CP_2019_ee0bca33_P0027_B006"


# --- Paired negative tests ---

def test_negative_wrong_row_and_station_isolation(repo: PhaseERepository) -> None:
    # Tân Hưng must never receive Long Xuyên's values (1,90/2,20/2,50) or An Long's row
    pkg = repo.resolve_structured_evidence("Mực nước báo động I, II, III tại trạm Tân Hưng là bao nhiêu?")
    assert all(r.entity == "Tân Hưng" for r in pkg.records)
    assert "1,90" not in [r.value for r in pkg.records]


def test_negative_wrong_column_or_frequency(repo: PhaseERepository) -> None:
    # Asking for 50% must NOT return 25% (430) or 90% (238); asking for 33% must not guess
    pkg_50 = repo.resolve_structured_evidence("Lượng mưa vụ Đông Xuân ứng với tần suất 50% tại Nam Định là bao nhiêu mm?")
    assert pkg_50.records[0].value == "349"
    pkg_33 = repo.resolve_structured_evidence("Lượng mưa vụ Đông Xuân ứng với tần suất 33% tại Nam Định là bao nhiêu mm?")
    assert pkg_33.status == "TABLE_STRUCTURE_UNRESOLVED"
    assert pkg_33.direct_answer_eligible is False


def test_negative_wrong_year_and_return_period(repo: PhaseERepository) -> None:
    # Asking for flood year 1999 (not in table) must fail closed, not return 1996's 30300
    pkg = repo.resolve_structured_evidence(
        "Đối với lũ dạng năm 1999 chu kỳ lặp lại 300 năm, lưu lượng Qmax tại hồ Sơn La là bao nhiêu m3/s?"
    )
    assert pkg.status == "TABLE_STRUCTURE_UNRESOLVED"
    assert pkg.direct_answer_eligible is False


def test_negative_wrong_unit_and_sign_check() -> None:
    # Synthetic conflict & sign check: -3 m vs +3 m across sources triggers CONFLICT, not direct answer
    rec_neg = StructuredRecord(
        entity="Hàm Giang", attribute="Cao trình đáy (m)", column_condition=None,
        value="-3", numeric_value=-3.0, unit="m", time_scope=None,
        doc_id="DOC_A", page_id="DOC_A_P0056", page_number=56,
        table_id="TAB_A", row_index=5, col_index=5,
        canonical_cell_id="TAB_A_R005_C005", source_kind="table_cell",
        provenance_status="VERIFIED_TABLE_CELL", raw_snippet="Hàm Giang | -3",
    )
    rec_pos = StructuredRecord(
        entity="Hàm Giang", attribute="Cao trình đáy (m)", column_condition=None,
        value="3", numeric_value=3.0, unit="m", time_scope=None,
        doc_id="DOC_B", page_id="DOC_B_P0056", page_number=56,
        table_id="TAB_B", row_index=5, col_index=5,
        canonical_cell_id="TAB_B_R005_C005", source_kind="table_cell",
        provenance_status="VERIFIED_TABLE_CELL", raw_snippet="Hàm Giang | 3",
    )
    pkg = build_structured_evidence_package("Cao trình đáy cống Hàm Giang là bao nhiêu m?", [rec_neg, rec_pos])
    assert pkg.status == "CONFLICT"
    assert pkg.has_conflict is True
    assert pkg.direct_answer_eligible is False


def test_negative_fabricated_cell_id_and_parent_table_not_granting_cells(repo: PhaseERepository) -> None:
    table_unit = repo.unit_by_id["TAB_IRR_CTL_2024_9a520097_P0056_01"]
    resolver = TableAwareEvidenceResolver([table_unit])
    fake_cell = {
        "evidence_id": "TAB_IRR_CTL_2024_9a520097_P0056_01_R005_C999",
        "doc_id": "IRR_CTL_2024_9a520097",
        "page_id": table_unit["page_id"],
        "page_number": 56,
        "table_id": "TAB_IRR_CTL_2024_9a520097_P0056_01",
    }
    ok, status, _ = resolver.validate_cell(fake_cell, table_unit)
    assert ok is False
    assert "IDENTITY_INVALID" in status

    # Parent table ID alone must NOT satisfy allowed_evidence_ids for a cell
    records = extract_records_from_table_dict(
        next(
            json.loads(line)
            for line in (ROOT / "data" / "tables.jsonl").read_text(encoding="utf-8").splitlines()
            if "TAB_IRR_CTL_2024_9a520097_P0056_01" in line
        )
    )
    pkg = build_structured_evidence_package(
        "Cao trình đáy cống Hàm Giang là bao nhiêu m?",
        records,
        allowed_evidence_ids={"TAB_IRR_CTL_2024_9a520097_P0056_01"},  # parent only, no cell ID
    )
    assert pkg.direct_answer_eligible is False


def test_negative_unresolved_unstructured_text() -> None:
    pkg = build_structured_evidence_package("Lượng mưa tại Trạm X là bao nhiêu mm?", [])
    assert pkg.status == "TABLE_STRUCTURE_UNRESOLVED"
    assert pkg.direct_answer_eligible is False


def test_r6_service_direct_structured_answer_passes_through_guard(repo: PhaseERepository, tmp_path: Path) -> None:
    """Non-live test: stubbed retriever + provider verifying direct structured path + Guard."""
    from types import SimpleNamespace
    from viirr_api.conversation_store import ConversationStore
    from viirr_api.r6_service import RAGInferenceService

    table_unit = repo.unit_by_id["TAB_IRR_SIWRP_2026_cd19368f_P0001_01"]
    resolver = TableAwareEvidenceResolver([table_unit])
    q = "Theo bản tin ĐBSCL ngày 04/10/2026, mực nước báo động I, II, III tại trạm Tân Hưng là bao nhiêu mét?"
    resolved_cells = resolver.resolve(q, [{"page_id": table_unit["page_id"]}], max_facts=5)

    class _StubRetriever:
        units = [table_unit]
        table_resolver = resolver

        def retrieve_candidates(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
            return [{"page_id": table_unit["page_id"], "doc_id": table_unit["doc_id"], "page_number": 1, "score": 1.0}]

        def rerank_candidates(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
            return [{"page_id": table_unit["page_id"], "doc_id": table_unit["doc_id"], "page_number": 1, "rerank_score": 1.0}]

        def allocate_budget_b_evidence(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
            return resolved_cells[:3]

    class _FailIfCalledProvider:
        def generate(self, messages: Any) -> Any:
            raise AssertionError("Provider should not be called when direct structured answer passes Guard")

    svc = RAGInferenceService(ROOT)
    svc.conversation_store = ConversationStore(tmp_path / "conv.sqlite")
    svc._retriever = _StubRetriever()
    svc._provider = _FailIfCalledProvider()
    svc._manifest = {table_unit["doc_id"]: {"source_title": "Bản tin ĐBSCL", "redistribution_status": "PUBLIC"}}

    res = svc.ask(q, public_mode=False)
    assert res["response_type"] == "ANSWER"
    assert res["abstained"] is False
    assert all(val in res["answer"] for val in ("2,20", "2,80", "3,50"))
    assert len(res["citations"]) == 3
    assert res["generation_model"] == "structured_evidence"


def test_ocr_overlay_loaded_in_repository(repo: PhaseERepository) -> None:
    assert repo.ocr_overlay_sha256
    u11 = repo.unit_by_id["REG_IRR_CTL_2024_4182a0d7_P0001_B011"]
    assert "Đợt 1: Từ 0 giờ 00’ ngày 12/1 đến 24 giờ 00’ ngày 16/1/2025" in u11["raw_text"]


def test_augment_candidates_recovers_v1_txt_12_page9(repo: PhaseERepository) -> None:
    from viirr_api.r6_service import RAGInferenceService

    q = "Theo Quy trình vận hành Bắc Nam Hà năm 2025, khi nào nguồn nước được xem là không bảo đảm yêu cầu dùng nước trong mùa khô?"
    svc = RAGInferenceService(ROOT)

    class _MinRetriever:
        units = repo.units
        pages = repo.pages

    svc._retriever = _MinRetriever()
    augmented = svc._augment_candidates(q, [])
    page_ids = [c["page_id"] for c in augmented]
    assert "PAGE_V4_CTTL_2025_77c60f84_0009" in page_ids


