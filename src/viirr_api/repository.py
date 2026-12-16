"""Read-only access to the active V4 corpus artifacts and live BM25 index."""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from viirr_retrieval.bm25 import BM25Retriever
from viirr_retrieval.io_utils import read_jsonl, sha256
from viirr_retrieval.structured_evidence import (
    StructuredEvidencePackage,
    StructuredRecord,
    apply_ocr_overlay,
    build_structured_evidence_package,
    expand_inherited_headers,
    extract_records_from_table_dict,
    extract_records_from_units,
    extract_unit_from_header,
)

from .settings import ROOT


_MOJIBAKE_MARKERS = ("Ã", "Ä", "Æ", "Â", "â€", "á»", "áº")


def _mojibake_score(value: str) -> int:
    return sum(value.count(marker) for marker in _MOJIBAKE_MARKERS)


def repair_text(value: Any) -> Any:
    if not isinstance(value, str) or not any(marker in value for marker in _MOJIBAKE_MARKERS):
        return value
    best = value
    for _ in range(2):
        candidates = [best]
        for encoding in ("cp1252", "latin1"):
            try:
                candidates.append(best.encode(encoding).decode("utf-8"))
            except (UnicodeEncodeError, UnicodeDecodeError):
                pass
        candidate = min(candidates, key=lambda item: (_mojibake_score(item), -len(item)))
        if _mojibake_score(candidate) >= _mojibake_score(best):
            break
        best = candidate
    return best


def read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _infer_doc_type(title: str, doc_id: str) -> str:
    lower = title.casefold()
    if "quy trình" in lower:
        return "Quy trình vận hành"
    if "quy hoạch" in lower:
        return "Quy hoạch nguồn nước"
    if "chỉ thị" in lower or "quy chuẩn" in lower:
        return "Chỉ thị / Quy chuẩn kỹ thuật"
    if "báo cáo" in lower:
        return "Báo cáo kỹ thuật"
    if "bản tin" in lower:
        return "Bản tin thủy văn"
    return "Tài liệu V4" if doc_id.startswith("V4_") else "Không xác định"


_COL_UNIT_RE = re.compile(
    r"\((mm|cm|m|km|ha|km2|m3/s|m³/s|triệu\s*m3|mg/l|g/l|%|‰)\)",
    re.IGNORECASE,
)
_PLAIN_NUM_RE = re.compile(r"^[+-]?\d+(?:[.,]\d+)*$")


def _format_canonical_cell_text(row_label: str, column_label: str, value_text: str) -> str:
    val_display = value_text
    if value_text and column_label and _PLAIN_NUM_RE.fullmatch(value_text.strip()):
        m = _COL_UNIT_RE.search(column_label)
        if m:
            unit = m.group(1)
            val_display = f"{value_text.strip()} {unit}" if unit not in ("%", "‰") else f"{value_text.strip()}{unit}"
    parts: list[str] = []
    if row_label:
        parts.append(row_label)
    if column_label and val_display:
        parts.append(f"{column_label}: {val_display}")
    elif column_label:
        parts.append(column_label)
    elif val_display:
        parts.append(val_display)
    return " | ".join(parts)


def _index_table_cells(tables_path: Path) -> tuple[int | None, dict[str, dict[str, Any]]]:
    """Load structured tables and index every real cell as TAB_..._R{row}_C{col}."""
    if not tables_path.is_file():
        return None, {}
    tables = read_jsonl(tables_path)
    cell_by_id: dict[str, dict[str, Any]] = {}
    for table in tables:
        table_id = str(table.get("table_id") or "").strip()
        if not table_id:
            continue
        doc_id = str(table.get("doc_id") or "").strip()
        page_number = int(table.get("page_number") or 0)
        page_id = str(table.get("page_id") or f"{doc_id}_P{page_number:04d}")
        headers = table.get("headers") or []
        column_labels = table.get("column_labels") or []
        expanded_headers = expand_inherited_headers(list(column_labels or headers))
        row_labels = table.get("row_labels") or []
        for cell in table.get("cells") or []:
            row_index = int(cell.get("row_index", 0))
            col_index = int(cell.get("column_index", 0))
            raw_row_label = cell.get("row_label")
            if not raw_row_label and 0 <= row_index < len(row_labels):
                raw_row_label = row_labels[row_index]
            raw_col_label = cell.get("column_label")
            if not raw_col_label and 0 <= col_index < len(column_labels):
                raw_col_label = column_labels[col_index]
            if not raw_col_label and 0 <= col_index < len(headers):
                raw_col_label = headers[col_index]
            row_label = str(raw_row_label or "").strip()
            column_label = str(raw_col_label or "").strip()
            inherited_header = expanded_headers[col_index] if 0 <= col_index < len(expanded_headers) else column_label
            unit_name = extract_unit_from_header(inherited_header, expanded_headers)
            value_text = str(cell.get("raw_cell") or "").strip()
            cell_id = f"{table_id}_R{row_index}_C{col_index}"
            cell_record = {
                "cell_id": cell_id,
                "doc_id": doc_id,
                "page_id": page_id,
                "page_number": page_number,
                "table_id": table_id,
                "row_index": row_index,
                "col_index": col_index,
                "row_label": row_label,
                "column_label": column_label,
                "inherited_header": inherited_header,
                "unit": unit_name,
                "value_text": value_text,
                "canonical_cell_text": _format_canonical_cell_text(row_label, column_label, value_text),
            }
            cell_by_id[cell_id] = cell_record
            padded_id = f"{table_id}_R{row_index:03d}_C{col_index:03d}"
            if padded_id != cell_id:
                cell_by_id[padded_id] = cell_record
    return len(tables), cell_by_id


class PhaseERepository:
    """In-memory metadata plus the active V4_R6_FROZEN BM25 index."""

    CORPUS_VERSION = "V4_R6_FROZEN"

    def __init__(self, root: Path = ROOT) -> None:
        self.root = root.resolve()
        self.units_path = self.root / "outputs" / "V4_EXPERIMENT" / "index" / "evidence_units_v4.jsonl"
        self.pages_path = self.root / "outputs" / "V4_EXPERIMENT" / "index" / "pages_v4.jsonl"
        self.regions_path = self.root / "data" / "regions.jsonl"
        self.tables_path = self.root / "data" / "tables.jsonl"
        self.v4_manifest_path = self.root / "data" / "v4_corpus" / "metadata" / "v4_corpus_manifest.jsonl"
        self.canonical_docs_path = self.root / "data" / "documents.jsonl"
        self.stats_path = self.root / "reports" / "v3_2_final_semantic" / "dataset_stats.json"
        self.readiness_path = self.root / "reports" / "v3_2_final_semantic" / "V3_2_FINAL_SEMANTIC_READINESS.json"
        self.snapshot_path = self.root / "READINESS_COUNTS.json"
        required = (self.units_path, self.pages_path, self.v4_manifest_path, self.stats_path, self.readiness_path)
        for path in required:
            if not path.exists():
                raise FileNotFoundError(f"Required V4 corpus artifact is missing: {path}")

        self.started_at = time.time()
        self.units = read_jsonl(self.units_path)
        self.pages = read_jsonl(self.pages_path)
        self.ocr_overlay_sha256 = apply_ocr_overlay(self.root, self.units, self.pages)
        self.layout_regions_count: int | None = (
            sum(1 for line in self.regions_path.open("r", encoding="utf-8") if line.strip())
            if self.regions_path.is_file()
            else None
        )
        self.structured_tables_count, self.cell_by_id = _index_table_cells(self.tables_path)
        self.unit_by_id = {row["evidence_id"]: row for row in self.units}
        self.units_by_doc: dict[str, list[dict[str, Any]]] = {}
        for unit in self.units:
            self.units_by_doc.setdefault(unit["doc_id"], []).append(unit)
        self.pages_by_doc: dict[str, int] = {}
        for page in self.pages:
            did = str(page["doc_id"])
            self.pages_by_doc[did] = self.pages_by_doc.get(did, 0) + 1

        canonical_by_id: dict[str, dict[str, Any]] = {}
        if self.canonical_docs_path.exists():
            for row in read_jsonl(self.canonical_docs_path):
                canonical_by_id[str(row["doc_id"])] = row

        v4_manifest_rows = read_jsonl(self.v4_manifest_path)
        self.documents: list[dict[str, Any]] = []
        for entry in v4_manifest_rows:
            doc_id = str(entry["doc_id"])
            base = dict(canonical_by_id.get(doc_id, {}))
            title = base.get("title") or entry.get("source_title") or doc_id
            merged = {
                **base,
                "doc_id": doc_id,
                "title": title,
                "doc_type": base.get("doc_type") or _infer_doc_type(str(title), doc_id),
                "source_agency": base.get("source_agency") or entry.get("publisher") or "Không xác định",
                "source_url": base.get("source_url") or entry.get("source_url"),
                "local_path": entry.get("local_path") or base.get("local_path"),
                "sha256": entry.get("sha256") or base.get("sha256"),
                "page_count": self.pages_by_doc.get(doc_id, base.get("page_count")),
                "core_or_temporal": base.get("core_or_temporal") or (
                    "core_long" if entry.get("corpus_layer") == "V4_NEW_EXPANSION" else None
                ),
                "acceptance_status": base.get("acceptance_status") or entry.get("status") or "ACCEPT",
                "redistribution_status": base.get("redistribution_status") or entry.get("redistribution") or "UNCLEAR",
                "human_validated": bool(base.get("human_validated") or entry.get("source_human_validated", False)),
                "corpus_layer": entry.get("corpus_layer"),
            }
            self.documents.append(merged)

        self.document_by_id = {row["doc_id"]: row for row in self.documents}
        self.stats_data = read_json(self.stats_path)
        self.readiness = read_json(self.readiness_path)
        self.snapshot = read_json(self.snapshot_path) if self.snapshot_path.exists() else {}
        bm25_cache = (
            self.root / "outputs" / "V4_EXPERIMENT" / "cache" / f"bm25_regions_{self.ocr_overlay_sha256[:12]}.pkl"
            if self.ocr_overlay_sha256
            else self.root / "outputs" / "V4_EXPERIMENT" / "cache" / "bm25_regions.pkl"
        )
        bm25_hash = (
            f"{sha256(self.units_path)}:{self.ocr_overlay_sha256}"
            if self.ocr_overlay_sha256
            else sha256(self.units_path)
        )
        self.retriever = BM25Retriever(
            self.units,
            bm25_cache,
            bm25_hash,
        )

    def status(self) -> dict[str, Any]:
        return {
            "status": "ready",
            "service": "VietIrr Evidence API",
            "mode": "EVIDENCE_SEARCH",
            "answer_generation": False,
            "retrieval_method": "BM25_V4_CORPUS",
            "corpus_version": self.CORPUS_VERSION,
            "index_cache": "hit" if self.retriever.cache_hit else "rebuilt",
            "evidence_units": len(self.units),
            "documents": len(self.documents),
            "pages": len(self.pages),
            "uptime_seconds": round(time.time() - self.started_at, 1),
        }

    def stats(self) -> dict[str, Any]:
        qa = self.stats_data["qa"]
        negatives = self.stats_data["negatives"]
        return {
            "corpus_version": self.CORPUS_VERSION,
            "frozen": bool(self.readiness.get("DATASET_FROZEN")),
            "human_validated": bool(self.stats_data.get("human_validated")),
            "documents": len(self.documents),
            "pages": len(self.pages),
            "regions": self.layout_regions_count,
            "tables": self.structured_tables_count,
            "evidence_units": len(self.units),
            "qa_total": qa["total"],
            "qa_core": qa["core"],
            "qa_challenge": qa["challenge"],
            "source_grounded_negatives": negatives["source_grounded"],
            "retrieval_method": "BM25_V4_CORPUS",
        }

    def document_view(self, document: dict[str, Any], include_detail: bool = False) -> dict[str, Any]:
        local = (self.root / str(document.get("local_path", ""))).resolve()
        pdf_available = local.is_file() and self.root in local.parents
        view: dict[str, Any] = {
            "doc_id": document["doc_id"],
            "title": repair_text(document.get("title") or document["doc_id"]),
            "doc_type": repair_text(document.get("doc_type") or "Không xác định"),
            "source_agency": repair_text(document.get("source_agency") or "Không xác định"),
            "source_domain": document.get("source_domain"),
            "source_url": document.get("source_url"),
            "publication_date": document.get("publication_date"),
            "page_count": document.get("page_count"),
            "core_or_temporal": document.get("core_or_temporal"),
            "basin": [repair_text(item) for item in (document.get("basin") or [])],
            "province": [repair_text(item) for item in (document.get("province") or [])],
            "acceptance_status": document.get("acceptance_status"),
            "redistribution_status": document.get("redistribution_status") or "UNCLEAR",
            "pdf_available": pdf_available,
            "pdf_url": f"/api/v1/documents/{document['doc_id']}/pdf" if pdf_available else None,
        }
        if include_detail:
            units = sorted(
                self.units_by_doc.get(document["doc_id"], []),
                key=lambda row: (int(row["page_number"]), row["evidence_id"]),
            )
            view.update({
                "document_number": document.get("document_number"),
                "effective_date": document.get("effective_date"),
                "reporting_period": document.get("document_reporting_period"),
                "landing_page_url": document.get("landing_page_url"),
                "version_status": document.get("version_status"),
                "is_scanned": document.get("is_scanned"),
                "ocr_used": document.get("ocr_used"),
                "human_validated": document.get("human_validated", False),
                "evidence_count": len(units),
                "regions": [{
                    "evidence_id": unit["evidence_id"],
                    "page_number": unit["page_number"],
                    "unit_type": unit["unit_type"],
                    "text": repair_text(unit.get("raw_text") or unit.get("index_text") or ""),
                } for unit in units[:8]],
            })
        return view

    def list_documents(self, query: str = "", doc_type: str = "", page: int = 1, page_size: int = 24) -> dict[str, Any]:
        needle = query.casefold().strip()
        type_filter = doc_type.casefold().strip()
        rows = []
        for document in self.documents:
            view = self.document_view(document)
            haystack = " ".join(str(view.get(key) or "") for key in ("title", "doc_type", "source_agency", "doc_id")).casefold()
            if needle and needle not in haystack:
                continue
            if type_filter and str(view["doc_type"]).casefold() != type_filter:
                continue
            rows.append(view)
        rows.sort(key=lambda item: (item.get("publication_date") or "", item["title"]), reverse=True)
        start = (page - 1) * page_size
        types = sorted({repair_text(doc.get("doc_type") or "Không xác định") for doc in self.documents})
        return {"items": rows[start:start + page_size], "total": len(rows), "page": page, "page_size": page_size, "types": types}

    def get_document(self, doc_id: str) -> dict[str, Any] | None:
        document = self.document_by_id.get(doc_id)
        return self.document_view(document, include_detail=True) if document else None

    def pdf_path(self, doc_id: str) -> Path | None:
        document = self.document_by_id.get(doc_id)
        if not document or not document.get("local_path"):
            return None
        path = (self.root / document["local_path"]).resolve()
        if self.root not in path.parents or not path.is_file() or path.suffix.lower() != ".pdf":
            return None
        return path

    def search(self, query: str, top_k: int = 8) -> dict[str, Any]:
        query = re.sub(r"\s+", " ", query).strip()
        if len(query) < 2:
            raise ValueError("Truy vấn cần ít nhất 2 ký tự.")
        if len(query) > 500:
            raise ValueError("Truy vấn không được vượt quá 500 ký tự.")
        started = time.perf_counter()
        ranked = [result for result in self.retriever.retrieve(query, min(top_k, 20)) if result.score > 0]
        top_score = ranked[0].score if ranked else 1.0
        items = []
        for result in ranked:
            unit = self.unit_by_id[result.evidence_id]
            document = self.document_by_id.get(result.doc_id, {"doc_id": result.doc_id})
            items.append({
                **asdict(result),
                "score": round(result.score, 6),
                "relevance": round(result.score / top_score, 4),
                "text": repair_text(unit.get("raw_text") or unit.get("index_text") or ""),
                "title": repair_text(document.get("title") or result.doc_id),
                "source_agency": repair_text(document.get("source_agency") or "Không xác định"),
                "source_url": document.get("source_url"),
                "doc_type": repair_text(document.get("doc_type") or "Không xác định"),
                "redistribution_status": document.get("redistribution_status") or "UNCLEAR",
                "pdf_available": self.pdf_path(result.doc_id) is not None,
                "pdf_url": f"/api/v1/documents/{result.doc_id}/pdf#page={result.page_number}" if self.pdf_path(result.doc_id) else None,
            })
        return {
            "query": query,
            "mode": "EVIDENCE_SEARCH",
            "answer": None,
            "answer_notice": "Không có LLM trong hệ thống phục vụ; kết quả là bằng chứng truy xuất.",
            "retrieval_method": "BM25_V4_CORPUS",
            "corpus_version": self.CORPUS_VERSION,
            "result_count": len(items),
            "latency_ms": round((time.perf_counter() - started) * 1000, 2),
            "results": items,
        }

    def get_structured_records(self) -> list[StructuredRecord]:
        cached = getattr(self, "_structured_records", None)
        if cached is not None:
            return cached
        records: list[StructuredRecord] = []
        if self.tables_path.is_file():
            for table in read_jsonl(self.tables_path):
                records.extend(extract_records_from_table_dict(table))
        records.extend(extract_records_from_units(self.units))
        self._structured_records = records
        return records

    def resolve_structured_evidence(
        self,
        question: str,
        *,
        allowed_evidence_ids: set[str] | None = None,
        allowed_doc_ids: set[str] | None = None,
    ) -> StructuredEvidencePackage:
        return build_structured_evidence_package(
            question,
            self.get_structured_records(),
            allowed_evidence_ids=allowed_evidence_ids,
            allowed_doc_ids=allowed_doc_ids,
        )
