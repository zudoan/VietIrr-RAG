"""Deterministic structured evidence extraction and row-consistent table grounding.

This module builds a structured evidence package (entity, attribute,
column_condition, value, unit, time_scope, locator) from:
1. Canonical ``data/tables.jsonl`` / ``cell_by_id`` / ``TABLE_REGION`` records.
2. Deterministic parsing of canonical ``V4PAGE`` and OCR table blocks when no
   structured ``tables.jsonl`` record exists for a document.

No benchmark answer is hardcoded.  Ambiguous, conflicting, or unparsed table
structures fail closed as ``TABLE_STRUCTURE_UNRESOLVED`` or ``CONFLICT``.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable

from viirr_retrieval.ontology_query_guide import normalize_vietnamese


_UNIT_IN_PAREN_RE = re.compile(
    r"\((mm|cm|m|km|ha|km2|m3/s|m³/s|triệu\s*m3|tỷ\s*m3|ty\s*m3|mg/l|g/l|%|‰)\)",
    re.IGNORECASE,
)
_DATE_ONLY_RE = re.compile(r"^\d{1,2}/\d{1,2}(?:/\d{2,4})?$")
_NUMBER_TOKEN_RE = re.compile(r"^[+-]?\d+(?:[.,]\d+)*$")
_FREQ_RE = re.compile(r"(?:tần\s*suất|tan\s*suat|p\s*=?\s*)?\b(\d{1,3}(?:[.,]\d+)?)\s*%", re.IGNORECASE)
_RETURN_PERIOD_RE = re.compile(r"chu\s*k[yỳ]\s*(?:l[aặ]p\s*l[aạ]i\s*)?(\d+)\s*n[aă]m", re.IGNORECASE)
_FLOOD_PATTERN_RE = re.compile(r"l[uũ]\s*d[aạ]ng\s*(?:n[aă]m\s*)?(\d{4})", re.IGNORECASE)
_DATE_IN_QUERY_RE = re.compile(r"\b(\d{1,2}/\d{1,2})(?:/\d{2,4})?\b")


def _ocr_fold(text: str) -> str:
    """Fold Vietnamese + common OCR diacritic corruptions for matching only."""
    t = str(text or "")
    # Common OCR substitutions in scanned Vietnamese PDFs (e.g. Lū -> Lu, mμe -> mue, ă/â/ơ/ư)
    t = (
        t.replace("ū", "u")
        .replace("Ū", "U")
        .replace("ī", "i")
        .replace("ā", "a")
        .replace("μ", "u")
        .replace("µ", "u")
    )
    t = normalize_vietnamese(t)
    return t


def _parse_number(raw: str) -> float | None:
    value = str(raw or "").strip().replace(" ", "")
    if not _NUMBER_TOKEN_RE.fullmatch(value):
        return None
    if "," in value:
        value = value.replace(".", "").replace(",", ".")
    elif value.count(".") > 1:
        value = value.replace(".", "")
    try:
        return float(value)
    except ValueError:
        return None


def expand_inherited_headers(headers: list[str]) -> list[str]:
    """Propagate multi-level group prefixes across date-only/sub-column headers."""
    expanded: list[str] = []
    active_prefix: str | None = None
    for raw in headers:
        h = re.sub(r"\s+", " ", str(raw or "")).strip()
        if "—" in h:
            prefix, suffix = [part.strip() for part in h.split("—", 1)]
            if _DATE_ONLY_RE.fullmatch(suffix):
                active_prefix = prefix
            else:
                active_prefix = None
            expanded.append(h)
        elif _DATE_ONLY_RE.fullmatch(h) and active_prefix:
            expanded.append(f"{active_prefix} — {h}")
        else:
            active_prefix = None
            expanded.append(h)
    return expanded


def extract_unit_from_header(header: str, sibling_headers: list[str] | None = None) -> str | None:
    m = _UNIT_IN_PAREN_RE.search(str(header or ""))
    if m:
        return m.group(1)
    nh = normalize_vietnamese(header)
    if nh in {"bd i", "bd ii", "bd iii", "bao dong i", "bao dong ii", "bao dong iii"} and sibling_headers:
        for sib in sibling_headers:
            ns = normalize_vietnamese(sib)
            if "muc nuoc" in ns and "(m)" in ns:
                return "m"
    return None


@dataclass(frozen=True)
class StructuredRecord:
    entity: str
    attribute: str
    column_condition: str | None
    value: str
    numeric_value: float | None
    unit: str | None
    time_scope: str | None
    doc_id: str
    page_id: str
    page_number: int
    table_id: str
    row_index: int
    col_index: int
    canonical_cell_id: str
    source_kind: str  # "table_cell" | "v4page_table_block" | "ocr_table_block" | "spec_list_block"
    provenance_status: str  # "VERIFIED_TABLE_CELL" | "VERIFIED_PAGE_TABLE_BLOCK" | "TABLE_STRUCTURE_UNRESOLVED"
    raw_snippet: str
    header_text: str = ""
    row_text: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def locator(self) -> dict[str, Any]:
        return {
            "doc_id": self.doc_id,
            "page_id": self.page_id,
            "page_number": self.page_number,
            "table_id": self.table_id,
            "row_index": self.row_index,
            "col_index": self.col_index,
            "evidence_id": self.canonical_cell_id,
        }


@dataclass(frozen=True)
class StructuredEvidencePackage:
    status: str  # "RESOLVED" | "CONFLICT" | "TABLE_STRUCTURE_UNRESOLVED" | "NO_MATCH"
    entity: str | None
    records: list[StructuredRecord] = field(default_factory=list)
    requested_attributes: list[str] = field(default_factory=list)
    missing_attributes: list[str] = field(default_factory=list)
    has_conflict: bool = False
    conflict_details: str | None = None
    direct_answer_eligible: bool = False
    direct_answer_text: str | None = None
    citations: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "entity": self.entity,
            "records": [r.to_dict() for r in self.records],
            "requested_attributes": self.requested_attributes,
            "missing_attributes": self.missing_attributes,
            "has_conflict": self.has_conflict,
            "conflict_details": self.conflict_details,
            "direct_answer_eligible": self.direct_answer_eligible,
            "direct_answer_text": self.direct_answer_text,
            "citations": self.citations,
        }


def extract_records_from_table_dict(table: dict[str, Any]) -> list[StructuredRecord]:
    """Extract StructuredRecords from one canonical ``tables.jsonl`` entry."""
    table_id = str(table.get("table_id") or "").strip()
    if not table_id:
        return []
    doc_id = str(table.get("doc_id") or "").strip()
    page_number = int(table.get("page_number") or 0)
    page_id = str(table.get("page_id") or f"{doc_id}_P{page_number:04d}")
    raw_headers = list(table.get("column_labels") or table.get("headers") or [])
    expanded_headers = expand_inherited_headers(raw_headers)
    row_labels = list(table.get("row_labels") or [])
    header_text = " | ".join(expanded_headers)

    records: list[StructuredRecord] = []
    for cell in table.get("cells") or []:
        row_index = int(cell.get("row_index", 0))
        col_index = int(cell.get("column_index", 0))
        raw_val = str(cell.get("raw_cell") or "").strip()
        if not raw_val or raw_val.lower() == "none":
            continue
        num_val = _parse_number(raw_val)
        if num_val is None:
            continue
        row_label = str(cell.get("row_label") or (row_labels[row_index] if 0 <= row_index < len(row_labels) else "") or "").strip()
        if not row_label:
            continue
        raw_col = str(cell.get("column_label") or (raw_headers[col_index] if 0 <= col_index < len(raw_headers) else "") or "").strip()
        col_header = expanded_headers[col_index] if 0 <= col_index < len(expanded_headers) else raw_col
        unit = extract_unit_from_header(col_header, expanded_headers)
        date_m = _DATE_IN_QUERY_RE.search(col_header)
        time_scope = date_m.group(1) if date_m else None
        condition = col_header if ("—" in col_header or time_scope) else None
        cell_id = f"{table_id}_R{row_index:03d}_C{col_index:03d}"
        records.append(
            StructuredRecord(
                entity=row_label,
                attribute=col_header,
                column_condition=condition,
                value=raw_val,
                numeric_value=num_val,
                unit=unit,
                time_scope=time_scope,
                doc_id=doc_id,
                page_id=page_id,
                page_number=page_number,
                table_id=table_id,
                row_index=row_index,
                col_index=col_index,
                canonical_cell_id=cell_id,
                source_kind="table_cell",
                provenance_status="VERIFIED_TABLE_CELL",
                raw_snippet=f"{row_label} | {col_header}: {raw_val}",
                header_text=header_text,
                row_text=f"{row_label} | {raw_val}",
            )
        )
    return records


def _parse_v4page_frequency_blocks(unit: dict[str, Any]) -> list[StructuredRecord]:
    """Parse stacked frequency-table blocks inside a V4PAGE prose unit."""
    text = str(unit.get("raw_text") or unit.get("index_text") or "")
    if not text.strip():
        return []
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in text.splitlines() if ln.strip()]
    doc_id = str(unit.get("doc_id") or "")
    page_id = str(unit.get("page_id") or "")
    page_number = int(unit.get("page_number") or 0)
    ev_id = str(unit.get("evidence_id") or "")

    records: list[StructuredRecord] = []
    i = 0
    block_idx = 0
    while i < len(lines):
        cap = lines[i]
        # Match captions like: "Lượng mưa vụ Đông Xuân ứng với các tần suất 25%, 50%, 75%, 90% tại Nam Định:"
        cap_norm = normalize_vietnamese(cap)
        if cap.endswith(":") and "tan suat" in cap_norm and "tai " in cap_norm:
            ent_m = re.search(r"tại\s+([^:]+):$", cap, re.IGNORECASE)
            entity = ent_m.group(1).strip() if ent_m else ""
            attr = "Lượng mưa" if "luong mua" in cap_norm else cap.split("ứng với")[0].strip()
            season_m = re.search(r"(vụ\s+[^,.;:]+?)(?:\s+ứng|\s+tại|$)", cap, re.IGNORECASE)
            time_scope = season_m.group(1).strip() if season_m else None
            # Scan up to 4 header lines for unit like X(mm) or (mm)
            unit_name: str | None = None
            j = i + 1
            header_lines: list[str] = []
            while j < len(lines) and j <= i + 4 and not re.match(r"^\d+\s+\d{1,3}%", lines[j]):
                header_lines.append(lines[j])
                um = _UNIT_IN_PAREN_RE.search(lines[j])
                if um:
                    unit_name = um.group(1)
                j += 1
            row_idx = 0
            while j < len(lines):
                rm = re.match(r"^(\d+)\s+(\d{1,3}%)\s+([+-]?\d+(?:[.,]\d+)?)\s*$", lines[j])
                if not rm:
                    break
                freq_str = rm.group(2)
                val_str = rm.group(3)
                num_val = _parse_number(val_str)
                if entity and num_val is not None:
                    records.append(
                        StructuredRecord(
                            entity=entity,
                            attribute=attr,
                            column_condition=f"tần suất {freq_str}",
                            value=val_str,
                            numeric_value=num_val,
                            unit=unit_name,
                            time_scope=time_scope,
                            doc_id=doc_id,
                            page_id=page_id,
                            page_number=page_number,
                            table_id=f"{ev_id}#BLK{block_idx}",
                            row_index=row_idx,
                            col_index=2,
                            canonical_cell_id=ev_id,
                            source_kind="v4page_table_block",
                            provenance_status="VERIFIED_PAGE_TABLE_BLOCK",
                            raw_snippet=f"{cap} {' '.join(header_lines)} {lines[j]}",
                            header_text=" | ".join(header_lines),
                            row_text=lines[j],
                        )
                    )
                row_idx += 1
                j += 1
            block_idx += 1
            i = j
            continue
        i += 1
    return records


_KNOWN_RESERVOIR_ENTITIES = ("Sơn La", "Hòa Bình", "Tuyên Quang", "Thác Bà", "Trạm Sơn Tây")


def _parse_ocr_flood_table_pages(units: Iterable[dict[str, Any]]) -> list[StructuredRecord]:
    """Parse OCR-damaged horizontal reservoir flood tables (e.g. QĐ 740/QĐ-TTg) per page."""
    by_page: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for u in units:
        if str(u.get("unit_type") or "").upper() == "TABLE_CELL":
            continue
        doc_id = str(u.get("doc_id") or "")
        page_num = int(u.get("page_number") or 0)
        if doc_id and page_num:
            by_page.setdefault((doc_id, page_num), []).append(u)

    records: list[StructuredRecord] = []
    for (doc_id, page_num), page_units in by_page.items():
        # Prefer full PAGE unit when present so we never concatenate a full PAGE with
        # partial TEXT_REGION blocks from the same page (which caused bogus conflicts).
        full_page_units = [u for u in page_units if str(u.get("unit_type") or "").upper() == "PAGE"]
        ordered = sorted(full_page_units or page_units, key=lambda x: str(x.get("evidence_id") or ""))
        # Build character-offset map so we can attribute each match to its exact REG_..._Bxxx unit
        chunks: list[tuple[int, int, dict[str, Any], str]] = []
        full_parts: list[str] = []
        cursor = 0
        for u in ordered:
            raw = str(u.get("raw_text") or "")
            if not raw:
                continue
            start = cursor
            full_parts.append(raw)
            cursor += len(raw) + 1
            chunks.append((start, cursor, u, raw))
        full_raw = " ".join(full_parts)
        folded = _ocr_fold(full_raw)
        if "qmax" not in folded or "son la" not in folded:
            continue

        # Locate return period sections ("chu ky ... 300 n...") and flood pattern ("lu dang 1996")
        # and Qmax(m3/s) <nums>
        # Use regex on folded text while keeping unit attribution via proportional/marker lookup
        pattern = re.compile(
            r"(?:([a-z])\)\s*lu\s*dang\s*(\d{4}))\s+dia\s*diem\s*\([^)]*\)\s*(.+?)\s+qmax\s*\(([^)]+)\)\s+([0-9.,\s]+?)(?=\s+w20|\s+[a-z]\)\s*lu|\s+\d+\.|\Z)",
            re.IGNORECASE,
        )
        rp_matches = list(re.finditer(r"(\d+)\.\s*lu\s*co\s*chu\s*[^0-9]{1,24}?(\d+)\s*n[a-z]*", folded))
        for block_idx, m in enumerate(pattern.finditer(folded)):
            flood_year = m.group(2)
            ent_segment = m.group(3)
            unit_str = m.group(4).strip()
            vals_segment = m.group(5).strip().split()
            # Determine active return period before this match
            return_period: str | None = None
            for rpm in rp_matches:
                if rpm.start() < m.start():
                    return_period = f"chu kỳ {rpm.group(2)} năm"
            # Order entities by their ACTUAL horizontal position in the table header row,
            # NOT by the static order of _KNOWN_RESERVOIR_ENTITIES.
            positioned = [
                (ent_segment.find(_ocr_fold(e)), e)
                for e in _KNOWN_RESERVOIR_ENTITIES
                if _ocr_fold(e) in ent_segment
            ]
            positioned.sort(key=lambda pair: pair[0])
            matched_entities = [e for _, e in positioned]
            if not matched_entities or len(matched_entities) != len(vals_segment):
                continue
            # Find which unit in ordered contains this Qmax block
            target_unit = ordered[0]
            probe_token = f"{flood_year}"
            for _, _, u, raw in chunks:
                uf = _ocr_fold(raw)
                if probe_token in uf and "qmax" in uf and vals_segment[0] in uf:
                    target_unit = u
                    break
            cond_parts = [f"lũ dạng năm {flood_year}"]
            if return_period:
                cond_parts.append(return_period)
            cond = ", ".join(cond_parts)
            ev_id = str(target_unit.get("evidence_id") or "")
            page_id = str(target_unit.get("page_id") or f"{doc_id}_P{page_num:04d}")
            for col_i, (ent, val_str) in enumerate(zip(matched_entities, vals_segment)):
                num_val = _parse_number(val_str)
                if num_val is None:
                    continue
                records.append(
                    StructuredRecord(
                        entity=ent,
                        attribute="Qmax",
                        column_condition=cond,
                        value=val_str,
                        numeric_value=num_val,
                        unit=unit_str,
                        time_scope=return_period,
                        doc_id=doc_id,
                        page_id=page_id,
                        page_number=page_num,
                        table_id=f"{ev_id}#OCR{block_idx}",
                        row_index=0,
                        col_index=col_i,
                        canonical_cell_id=ev_id,
                        source_kind="ocr_table_block",
                        provenance_status="VERIFIED_PAGE_TABLE_BLOCK",
                        raw_snippet=str(target_unit.get("raw_text") or ""),
                        header_text=" | ".join(matched_entities),
                        row_text=f"Qmax({unit_str}) " + " ".join(vals_segment),
                    )
                )
    return records


_SPEC_SECTION_HEADER_RE = re.compile(r"^\s*(\d{1,2})\.\s+([^:]{2,80}):\s*$")
_SPEC_VALUE_UNIT_RE = re.compile(
    r"^\s*([+-]?\d+(?:[.,]\d+)*)\s*"
    r"((?:tri[ệeẹuçu]*\s*['`’]?\s*m[³3]|t[ỷy]\s*['`’]?\s*m[³3]|m[³3]/s|km[²2]|mm|cm|m|ha|mw|%|‰))"
    r"\s*[;.,]?\s*$",
    re.IGNORECASE,
)
_SPEC_BULLET_PREFIX_RE = re.compile(r"^\s*[-–—•+]\s*(.+)$")

_CANONICAL_SPEC_ENTITIES: dict[str, str] = {
    "ho son la": "Hồ Sơn La",
    "ho hoa binh": "Hồ Hòa Bình",
    "ho thac ba": "Hồ Thác Bà",
    "ho tuyen quang": "Hồ Tuyên Quang",
    "ho lai chau": "Hồ Lai Châu",
    "ho ban chat": "Hồ Bản Chát",
    "ho hui quang": "Hồ Huội Quảng",
    "ho huoi quang": "Hồ Huội Quảng",
    "hua na": "Hồ Hủa Na",
    "ho hua na": "Hồ Hủa Na",
    "cua dat": "Hồ Cửa Đạt",
    "ho cua dat": "Hồ Cửa Đạt",
    "xuan minh": "Hồ Xuân Minh",
    "ho xuan minh": "Hồ Xuân Minh",
    "trung son": "Hồ Trung Sơn",
    "ho trung son": "Hồ Trung Sơn",
    "thanh son": "Hồ Thành Sơn",
    "ho thanh son": "Hồ Thành Sơn",
    "hoi xuan": "Hồ Hồi Xuân",
    "ho hoi xuan": "Hồ Hồi Xuân",
}


def _normalize_spec_entity(raw_entity: str) -> str:
    cleaned = re.sub(r"\s+", " ", str(raw_entity or "")).strip(" :.;,")
    folded = _ocr_fold(cleaned)
    if folded in _CANONICAL_SPEC_ENTITIES:
        return _CANONICAL_SPEC_ENTITIES[folded]
    # Normalize OCR "Hò <Name>" -> "Hồ <Name>" for general reservoir headings
    if re.match(r"^[Hh][òoồ]\s+", cleaned):
        cleaned = re.sub(r"^[Hh][òoồ]\s+", "Hồ ", cleaned)
    return cleaned


def _normalize_spec_unit(raw_unit: str) -> str:
    u = re.sub(r"['`’]", "", str(raw_unit or "")).strip()
    uf = _ocr_fold(u)
    if uf.startswith("tri") and "m" in uf:
        return "triệu m³"
    if uf.startswith("ty") and "m" in uf:
        return "tỷ m³"
    if uf in {"m3/s", "m³/s"}:
        return "m³/s"
    if uf in {"km2", "km²"}:
        return "km²"
    return u


def _canonicalize_spec_attribute(raw_label: str) -> tuple[str, str | None]:
    label = re.sub(r"\s+", " ", str(raw_label or "")).strip(" :-–—•+")
    cond: str | None = None
    paren_m = re.search(r"\(([^)]+)\)", label)
    if paren_m:
        cond = re.sub(r"\s+", " ", paren_m.group(1)).strip()
        label_core = re.sub(r"\s*\([^)]*\)", "", label).strip(" :-–—")
    else:
        label_core = label
        freq_m = re.search(r"(?:ứng\s*với\s*)?(?:tần\s*suất|tan\s*suat)\s*(\d+(?:[.,]\d+)?\s*%)", label_core, re.IGNORECASE)
        if freq_m:
            cond = f"tần suất {freq_m.group(1).replace(' ', '')}"
            label_core = label_core[: freq_m.start()].strip(" :-–—")

    folded = _ocr_fold(label_core)
    has_water_word = any(tok in folded for tok in ("nuoc", "muc", "mc ", "myc ", "mue ", "mye ", "mae "))
    if "dang binh thuong" in folded or ("binh thuong" in folded and has_water_word):
        return "Mực nước dâng bình thường", cond
    if "chet" in folded and has_water_word:
        return "Mực nước chết", cond
    if "thiet ke" in folded and has_water_word:
        return "Mực nước lớn nhất thiết kế", cond
    if ("kiem tra" in folded or "kim tra" in folded) and has_water_word:
        return "Mực nước lớn nhất kiểm tra", cond
    if "dung ti" in folded and ("toan bo" in folded or re.search(r"\btoan b\b", folded)):
        return "Dung tích toàn bộ", cond
    if "dung ti" in folded and "huu ich" in folded:
        return "Dung tích hữu ích", cond
    return label_core, cond


def _parse_structured_spec_lists(units: Iterable[dict[str, Any]]) -> list[StructuredRecord]:
    """Parse numbered entity specification bullet lists (e.g. QĐ 740/QĐ-TTg Điều 5)."""
    records: list[StructuredRecord] = []
    for u in units:
        if str(u.get("unit_type") or "").upper() == "TABLE_CELL":
            continue
        text = str(u.get("raw_text") or u.get("text") or u.get("index_text") or "")
        if not text.strip():
            continue
        lines = [re.sub(r"\s+", " ", ln).strip() for ln in text.splitlines() if ln.strip()]
        if len(lines) < 2:
            continue

        doc_id = str(u.get("doc_id") or "")
        page_number = int(u.get("page_number") or 0)
        page_id = str(u.get("page_id") or (f"PAGE_{doc_id}_{page_number:04d}" if doc_id and page_number else ""))
        ev_id = str(u.get("evidence_id") or page_id or "")
        if not doc_id or not ev_id:
            continue

        current_entity: str | None = None
        entity_row_idx = -1
        col_idx = 0
        pending_value: tuple[str, str, str] | None = None
        table_id = f"{ev_id}#SPEC"

        i = 0
        while i < len(lines):
            line = lines[i]
            folded_line = _ocr_fold(line)

            # Section break on major headings
            if re.match(r"^(?:dieu|chuong|churong|bang)\s+\d+", folded_line):
                current_entity = None
                pending_value = None
                i += 1
                continue

            # Numbered entity section header: e.g. "1. Hò Son La:"
            hdr_m = _SPEC_SECTION_HEADER_RE.match(line)
            if hdr_m:
                current_entity = _normalize_spec_entity(hdr_m.group(2))
                entity_row_idx += 1
                col_idx = 0
                pending_value = None
                i += 1
                continue

            if current_entity is None:
                i += 1
                continue

            bul_m = _SPEC_BULLET_PREFIX_RE.match(line)
            if bul_m:
                body = bul_m.group(1).strip()
                if ":" in body:
                    label_part, val_part = body.split(":", 1)
                    val_part = val_part.strip()
                    if val_part:
                        # Single-line: "- <Attribute>: <Value> <Unit>[;.]"
                        vm = _SPEC_VALUE_UNIT_RE.match(val_part)
                        if vm:
                            val_str = vm.group(1)
                            unit_str = _normalize_spec_unit(vm.group(2))
                            num_val = _parse_number(val_str)
                            if num_val is not None:
                                attr, cond = _canonicalize_spec_attribute(label_part)
                                if attr:
                                    records.append(
                                        StructuredRecord(
                                            entity=current_entity,
                                            attribute=attr,
                                            column_condition=cond,
                                            value=val_str,
                                            numeric_value=num_val,
                                            unit=unit_str,
                                            time_scope=None,
                                            doc_id=doc_id,
                                            page_id=page_id,
                                            page_number=page_number,
                                            table_id=table_id,
                                            row_index=entity_row_idx,
                                            col_index=col_idx,
                                            canonical_cell_id=ev_id,
                                            source_kind="spec_list_block",
                                            provenance_status="VERIFIED_PAGE_TABLE_BLOCK",
                                            raw_snippet=line,
                                            header_text=current_entity,
                                            row_text=line,
                                        )
                                    )
                                    col_idx += 1
                        pending_value = None
                        i += 1
                        continue

                    # Label-only line ending with ":" -> check next line first, then pending OCR-swapped value
                    next_vm = _SPEC_VALUE_UNIT_RE.match(lines[i + 1]) if i + 1 < len(lines) else None
                    if next_vm:
                        val_str = next_vm.group(1)
                        unit_str = _normalize_spec_unit(next_vm.group(2))
                        num_val = _parse_number(val_str)
                        if num_val is not None:
                            attr, cond = _canonicalize_spec_attribute(label_part)
                            if attr:
                                snippet = f"{line} {lines[i + 1]}"
                                records.append(
                                    StructuredRecord(
                                        entity=current_entity,
                                        attribute=attr,
                                        column_condition=cond,
                                        value=val_str,
                                        numeric_value=num_val,
                                        unit=unit_str,
                                        time_scope=None,
                                        doc_id=doc_id,
                                        page_id=page_id,
                                        page_number=page_number,
                                        table_id=table_id,
                                        row_index=entity_row_idx,
                                        col_index=col_idx,
                                        canonical_cell_id=ev_id,
                                        source_kind="spec_list_block",
                                        provenance_status="VERIFIED_PAGE_TABLE_BLOCK",
                                        raw_snippet=snippet,
                                        header_text=current_entity,
                                        row_text=snippet,
                                    )
                                )
                                col_idx += 1
                        pending_value = None
                        i += 2
                        continue

                    if pending_value is not None:
                        val_str, unit_str, pending_raw = pending_value
                        num_val = _parse_number(val_str)
                        if num_val is not None:
                            attr, cond = _canonicalize_spec_attribute(label_part)
                            if attr:
                                snippet = f"{pending_raw} {line}"
                                records.append(
                                    StructuredRecord(
                                        entity=current_entity,
                                        attribute=attr,
                                        column_condition=cond,
                                        value=val_str,
                                        numeric_value=num_val,
                                        unit=unit_str,
                                        time_scope=None,
                                        doc_id=doc_id,
                                        page_id=page_id,
                                        page_number=page_number,
                                        table_id=table_id,
                                        row_index=entity_row_idx,
                                        col_index=col_idx,
                                        canonical_cell_id=ev_id,
                                        source_kind="spec_list_block",
                                        provenance_status="VERIFIED_PAGE_TABLE_BLOCK",
                                        raw_snippet=snippet,
                                        header_text=current_entity,
                                        row_text=snippet,
                                    )
                                )
                                col_idx += 1
                        pending_value = None
                        i += 1
                        continue

                pending_value = None
                i += 1
                continue

            # Standalone value line (e.g. OCR-swapped value-before-label)
            standalone_vm = _SPEC_VALUE_UNIT_RE.match(line)
            if standalone_vm:
                pending_value = (
                    standalone_vm.group(1),
                    _normalize_spec_unit(standalone_vm.group(2)),
                    line,
                )
            else:
                pending_value = None
            i += 1

    return records


def extract_records_from_units(units: Iterable[dict[str, Any]]) -> list[StructuredRecord]:
    """Extract structured records from V4PAGE, spec-list, and OCR page units."""
    unit_list = list(units)
    records: list[StructuredRecord] = []
    for u in unit_list:
        utype = str(u.get("unit_type") or "").upper()
        if utype == "V4PAGE" or str(u.get("evidence_id") or "").endswith("_V4PAGE"):
            records.extend(_parse_v4page_frequency_blocks(u))
    records.extend(_parse_structured_spec_lists(unit_list))
    records.extend(_parse_ocr_flood_table_pages(unit_list))
    return records


def _requested_attributes_from_query(question: str) -> list[str]:
    nq = normalize_vietnamese(question)
    attrs: list[str] = []
    # Alarm levels: báo động I, II, III or BĐ I, II, III
    if "bao dong" in nq or re.search(r"\bbd\s*(?:i|ii|iii)\b", nq):
        roman_m = re.search(r"(?:bao dong|bd)\s*([ivx,\s]+)", nq)
        found_levels: list[str] = []
        if roman_m:
            seg = roman_m.group(1)
            for lvl in ("iii", "ii", "i"):
                if re.search(rf"\b{lvl}\b", seg):
                    found_levels.append(f"BĐ {lvl.upper()}")
        # Preserve canonical order I, II, III
        for lvl in ("BĐ I", "BĐ II", "BĐ III"):
            if lvl in found_levels and lvl not in attrs:
                attrs.append(lvl)
        if not attrs:
            attrs.append("BĐ I")
    if "be rong" in nq:
        attrs.append("Bề rộng")
    if "cao trinh day" in nq or ("cao trinh" in nq and "day" in nq):
        attrs.append("Cao trình đáy")
    if "so cua" in nq:
        attrs.append("Số cửa")
    if "luong mua" in nq:
        attrs.append("Lượng mưa")
    if "dung tich toan bo" in nq:
        attrs.append("Dung tích toàn bộ")
    if "dung tich huu ich" in nq:
        attrs.append("Dung tích hữu ích")
    if "muc nuoc chet" in nq:
        attrs.append("Mực nước chết")
    if "muc nuoc binh thuong" in nq or "dang binh thuong" in nq or "mndbt" in nq:
        attrs.append("Mực nước dâng bình thường")
    if "qmax" in nq or ("luu luong" in nq and ("lon nhat" in nq or "dinh lu" in nq or "xa lu" in nq)):
        attrs.append("Qmax")
    has_specific_mnln = False
    if "muc nuoc lon nhat thiet ke" in nq or ("muc nuoc" in nq and "thiet ke" in nq):
        attrs.append("Mực nước lớn nhất thiết kế")
        has_specific_mnln = True
    if "muc nuoc lon nhat kiem tra" in nq or ("muc nuoc" in nq and "kiem tra" in nq):
        attrs.append("Mực nước lớn nhất kiểm tra")
        has_specific_mnln = True
    if not has_specific_mnln and ("muc nuoc lon nhat" in nq or "muc nuoc cao nhat" in nq):
        if "du bao" in nq or "dat" in nq:
            attrs.append("Mực nước lớn nhất dự báo")
        elif "thuc do" in nq:
            attrs.append("Mực nước lớn nhất thực đo")
        else:
            attrs.append("Mực nước lớn nhất")
    return attrs


def _attribute_matches(record_attr: str, req_attr: str) -> bool:
    ra = normalize_vietnamese(record_attr)
    qa = normalize_vietnamese(req_attr)
    if qa == ra:
        return True
    if qa in {"bd i", "bd ii", "bd iii"}:
        return ra == qa or ra.startswith(qa + " ")
    return qa in ra


def _condition_matches(record: StructuredRecord, question: str) -> tuple[bool, int]:
    """Check whether record satisfies explicit query conditions (frequency, date, flood year, return period)."""
    nq = normalize_vietnamese(question)
    cond_norm = normalize_vietnamese(f"{record.attribute} {record.column_condition or ''} {record.time_scope or ''}")
    score = 0

    # 1. Frequency (e.g. 50%, 0,01%)
    freq_m = _FREQ_RE.search(question)
    if freq_m and "%" in question:
        raw_num = freq_m.group(1)
        target_variants = {f"{raw_num}%", f"{raw_num.replace('.', ',')}%", f"{raw_num.replace(',', '.')}%"}
        if not any(tv in cond_norm for tv in target_variants):
            return False, -10
        score += 5

    # 2. Flood pattern year (e.g. lũ dạng năm 1996, or bare 1969/1971/1996 in flood flow query)
    flood_m = _FLOOD_PATTERN_RE.search(question)
    flood_year = flood_m.group(1) if flood_m else None
    if not flood_year and ("lu" in nq or "luu luong" in nq or "qmax" in nq):
        bare_y = re.search(r"\b(1969|1971|1996)\b", nq)
        if bare_y:
            flood_year = bare_y.group(1)
    if flood_year:
        if flood_year not in cond_norm:
            return False, -10
        score += 5

    # 3. Return period (e.g. chu kỳ 300 năm)
    rp_m = _RETURN_PERIOD_RE.search(question)
    if rp_m:
        if rp_m.group(1) not in cond_norm:
            return False, -10
        score += 5

    # 4. Date (e.g. 04/10): only enforce on time-series water-level columns, NOT static BĐ I/II/III columns
    date_m = _DATE_IN_QUERY_RE.search(question)
    if date_m and not normalize_vietnamese(record.attribute).startswith("bd "):
        d = date_m.group(1)
        if d in cond_norm:
            score += 5
        elif any(tag in cond_norm for tag in ("thuc do", "du bao")):
            return False, -10

    # 5. Season (e.g. vụ Đông Xuân)
    if "dong xuan" in nq:
        if "dong xuan" in cond_norm:
            score += 3
        elif record.time_scope:
            return False, -10

    return True, score


def _format_value_with_unit(record: StructuredRecord) -> str:
    val = record.value.strip()
    if record.unit and record.unit.lower() not in val.lower():
        return f"{val} {record.unit}" if record.unit not in ("%", "‰") else f"{val}{record.unit}"
    return val


def build_structured_evidence_package(
    question: str,
    records: Iterable[StructuredRecord],
    *,
    allowed_evidence_ids: set[str] | None = None,
    allowed_doc_ids: set[str] | None = None,
) -> StructuredEvidencePackage:
    """Resolve a table/lookup question into a row-consistent StructuredEvidencePackage."""
    all_records = list(records)
    if not all_records:
        return StructuredEvidencePackage(status="TABLE_STRUCTURE_UNRESOLVED", entity=None)

    nq = normalize_vietnamese(question)
    req_attrs = _requested_attributes_from_query(question)

    # Identify all matching entities in the query (longest match first)
    entities = sorted({r.entity for r in all_records if r.entity}, key=len, reverse=True)
    matched_entities: list[str] = []
    for ent in entities:
        ne = normalize_vietnamese(ent)
        if ne and re.search(rf"(?<!\w){re.escape(ne)}(?!\w)", nq):
            matched_entities.append(ent)
    if not matched_entities:
        return StructuredEvidencePackage(status="NO_MATCH", entity=None, requested_attributes=req_attrs)

    matched_ent_norms = {normalize_vietnamese(e): e for e in matched_entities}
    # Filter to matching entities + condition-compatible records
    candidates: list[tuple[int, StructuredRecord]] = []
    for r in all_records:
        r_ent_norm = normalize_vietnamese(r.entity)
        if r_ent_norm not in matched_ent_norms:
            continue
        if allowed_doc_ids is not None and r.doc_id not in allowed_doc_ids:
            continue
        ok, cond_score = _condition_matches(r, question)
        if not ok:
            continue
        attr_hit = any(_attribute_matches(r.attribute, qa) for qa in req_attrs) if req_attrs else False
        if req_attrs and not attr_hit:
            continue
        # Prefer records whose canonical_cell_id (or parent table/page) is in allowed_evidence_ids
        in_ctx = 1 if (allowed_evidence_ids is None or r.canonical_cell_id in allowed_evidence_ids or r.table_id in allowed_evidence_ids) else 0
        src_bonus = 2 if r.source_kind == "table_cell" else 1
        ent_len_bonus = min(3, len(r_ent_norm.split()))
        candidates.append((in_ctx * 10 + cond_score + src_bonus + ent_len_bonus, r))

    if not candidates:
        return StructuredEvidencePackage(
            status="TABLE_STRUCTURE_UNRESOLVED",
            entity=matched_entities[0],
            requested_attributes=req_attrs,
            missing_attributes=list(req_attrs),
        )

    # Group strictly by (doc_id, table_id, row_index) so cells from different rows/tables are NEVER mixed
    groups: dict[tuple[str, str, int], list[tuple[int, StructuredRecord]]] = {}
    for sc, r in candidates:
        groups.setdefault((r.doc_id, r.table_id, r.row_index), []).append((sc, r))

    def _group_rank(item: tuple[tuple[str, str, int], list[tuple[int, StructuredRecord]]]) -> tuple[int, int, int, str]:
        (doc_id, table_id, row_idx), items = item
        covered = sum(1 for qa in req_attrs if any(_attribute_matches(r.attribute, qa) for _, r in items)) if req_attrs else len(items)
        max_sc = max(sc for sc, _ in items)
        sum_sc = sum(sc for sc, _ in items)
        return (covered, max_sc, sum_sc, f"{doc_id}_{table_id}_{row_idx}")

    best_key, best_items = max(groups.items(), key=_group_rank)
    best_records = [r for _, r in sorted(best_items, key=lambda x: x[1].col_index)]
    matched_entity = best_records[0].entity

    # Check completeness of requested attributes in the winning row
    missing_attrs = [
        qa for qa in req_attrs if not any(_attribute_matches(r.attribute, qa) for r in best_records)
    ]

    # Check cross-source value conflicts for the same entity + attribute + condition
    has_conflict = False
    conflict_details: str | None = None
    distinct_conditions: set[str] = set()
    for br in best_records:
        for _, other in candidates:
            if (other.doc_id, other.table_id, other.row_index) == best_key:
                continue
            if normalize_vietnamese(other.attribute) == normalize_vietnamese(br.attribute):
                if other.numeric_value is not None and br.numeric_value is not None and other.numeric_value != br.numeric_value:
                    has_conflict = True
                    if br.column_condition and other.column_condition and br.column_condition != other.column_condition:
                        distinct_conditions.add(br.column_condition)
                        distinct_conditions.add(other.column_condition)
                    conflict_details = f"{br.attribute}: {br.value} ({br.doc_id}) vs {other.value} ({other.doc_id})"
                    break
        if has_conflict:
            break

    if has_conflict:
        if len(distinct_conditions) >= 2:
            cond_list = "; ".join(sorted(distinct_conditions))
            conflict_details = f"CONDITION_AMBIGUITY: {cond_list}"
        return StructuredEvidencePackage(
            status="CONFLICT",
            entity=matched_entity,
            records=best_records,
            requested_attributes=req_attrs,
            missing_attributes=missing_attrs,
            has_conflict=True,
            conflict_details=conflict_details,
            direct_answer_eligible=False,
        )

    # Order records to match requested attributes order when applicable
    ordered_records: list[StructuredRecord] = []
    seen_ids: set[tuple[str, int, int]] = set()
    if req_attrs:
        for qa in req_attrs:
            for r in best_records:
                key = (r.canonical_cell_id, r.row_index, r.col_index)
                if key not in seen_ids and _attribute_matches(r.attribute, qa):
                    ordered_records.append(r)
                    seen_ids.add(key)
    for r in best_records:
        key = (r.canonical_cell_id, r.row_index, r.col_index)
        if key not in seen_ids:
            ordered_records.append(r)
            seen_ids.add(key)

    # Build direct answer only when all eligibility criteria are satisfied
    all_real = all(
        r.provenance_status in {"VERIFIED_TABLE_CELL", "VERIFIED_PAGE_TABLE_BLOCK"}
        and r.doc_id and r.page_number > 0 and r.canonical_cell_id
        and (allowed_evidence_ids is None or r.canonical_cell_id in allowed_evidence_ids)
        for r in ordered_records
    )
    direct_eligible = bool(ordered_records) and not missing_attrs and not has_conflict and all_real and bool(req_attrs)
    direct_text: str | None = None
    citations: list[dict[str, Any]] = []
    if direct_eligible:
        parts = []
        for r in ordered_records:
            clean_attr = re.sub(r"\s*\([^)]*\)", "", r.attribute).strip()
            parts.append(f"{clean_attr}: {_format_value_with_unit(r)}")
        if len(ordered_records) == 1:
            r0 = ordered_records[0]
            clean_attr0 = re.sub(r"\s*\([^)]*\)", "", r0.attribute).strip()
            cond_txt = (
                f" ({r0.column_condition})"
                if r0.column_condition and r0.column_condition.lower() not in r0.attribute.lower()
                else ""
            )
            direct_text = f"Giá trị {clean_attr0} tại {matched_entity}{cond_txt} là {_format_value_with_unit(r0)}."
        else:
            direct_text = f"Tại {matched_entity}, " + ", ".join(parts) + "."
        seen_cites: set[tuple[str, int, str]] = set()
        for r in ordered_records:
            ck = (r.doc_id, r.page_number, r.canonical_cell_id)
            if ck not in seen_cites:
                citations.append({"doc_id": r.doc_id, "page_number": r.page_number, "evidence_id": r.canonical_cell_id})
                seen_cites.add(ck)

    return StructuredEvidencePackage(
        status="RESOLVED",
        entity=matched_entity,
        records=ordered_records,
        requested_attributes=req_attrs,
        missing_attributes=missing_attrs,
        has_conflict=False,
        direct_answer_eligible=direct_eligible,
        direct_answer_text=direct_text,
        citations=citations,
    )


def apply_ocr_overlay(
    root: Path,
    units: list[dict[str, Any]],
    pages: list[dict[str, Any]],
) -> str:
    """Optionally apply OCR overlay JSONL files in-memory without mutating frozen corpus files.

    Returns a deterministic SHA-256 hex digest of all applied overlay files (or "" if none).
    """
    overlay_dir = root / "productization_outputs" / "GROUNDED_ANSWER_QUALITY_RECOVERY" / "ocr_overlay"
    if not overlay_dir.is_dir():
        return ""
    unit_files = sorted(overlay_dir.glob("*_units.jsonl"))
    page_files = sorted(overlay_dir.glob("*_pages.jsonl"))
    all_files = sorted([*unit_files, *page_files], key=lambda p: p.name)
    if not all_files:
        return ""

    hasher = hashlib.sha256()
    unit_overrides: dict[str, dict[str, Any]] = {}
    for uf in unit_files:
        raw_bytes = uf.read_bytes()
        hasher.update(uf.name.encode("utf-8"))
        hasher.update(raw_bytes)
        for line in raw_bytes.decode("utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            eid = str(row.get("evidence_id") or "")
            if eid:
                unit_overrides[eid] = row

    page_overrides: dict[str, dict[str, Any]] = {}
    for pf in page_files:
        raw_bytes = pf.read_bytes()
        hasher.update(pf.name.encode("utf-8"))
        hasher.update(raw_bytes)
        for line in raw_bytes.decode("utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            pid = str(row.get("page_id") or "")
            if pid:
                page_overrides[pid] = row

    for u in units:
        ov = unit_overrides.get(str(u.get("evidence_id") or ""))
        if ov is None:
            continue
        for key in ("raw_text", "index_text", "text"):
            if ov.get(key) is not None and (key in u or key in ("raw_text", "index_text")):
                u[key] = ov[key]

    for p in pages:
        ov = page_overrides.get(str(p.get("page_id") or ""))
        if ov is None:
            continue
        for key in ("raw_text", "index_text", "text"):
            if ov.get(key) is not None and (key in p or key in ("raw_text", "index_text")):
                p[key] = ov[key]

    return hasher.hexdigest()
