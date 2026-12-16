"""Layout-aware document intelligence and table/spec reconstruction for Corpus V5.

Key design invariants:
1. Never use a hardcoded entity list to zip values in horizontal tables.
   Column headers are extracted directly from the table header row in the exact
   order they appear (`col_0, col_1, ..., col_k`), and every data row is aligned
   strictly by column index. Any column-count mismatch is flagged as
   ``COLUMN_COUNT_MISMATCH`` instead of silently shifting values.
2. Condition scope (``return_period``, ``flood_pattern``, ``section_id``) is
   strictly reset whenever a new numbered section or subtable starts.
3. Vietnamese thousands/decimal formatting (e.g. ``9.862,00`` -> ``9862.0``,
   ``5.587`` -> ``5587.0``, ``24,59`` -> ``24.59``) is handled deterministically.
4. Native PyMuPDF (``fitz``) extraction is optional so this module imports
   cleanly in both system Python (with ``fitz``) and ``.venv_b2`` (without).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

try:
    import fitz  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - optional in .venv_b2
    fitz = None


# ---------------------------------------------------------------------------
# Text folding & Vietnamese numeric parsing
# ---------------------------------------------------------------------------

def fold_vietnamese_ocr(text: str) -> str:
    """Lowercase and strip Vietnamese diacritics + common OCR character artifacts."""
    t = str(text or "")
    t = (
        t.replace("đ", "d")
        .replace("Đ", "D")
        .replace("ū", "u")
        .replace("Ū", "U")
        .replace("ī", "i")
        .replace("ā", "a")
        .replace("ō", "o")
        .replace("ē", "e")
        .replace("μ", "u")
        .replace("µ", "u")
        .replace("ç", "c")
        .replace("ş", "s")
        .replace("ğ", "g")
    )
    decomposed = unicodedata.normalize("NFD", t)
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    stripped = unicodedata.normalize("NFC", stripped).lower()
    return re.sub(r"\s+", " ", stripped).strip()


_NUMBER_TOKEN_RE = re.compile(r"^[+-]?\d+(?:[.,]\d+)*$")
_VI_THOUSANDS_ONLY_RE = re.compile(r"^[+-]?\d{1,3}(?:\.\d{3})+$")
_UNIT_IN_PAREN_RE = re.compile(
    r"\((mm|cm|m|km|ha|km2|km²|m3/s|m³/s|tri[ệe]u\s*m[3³]|t[ỷy]\s*m[3³]|mg/l|g/l|%|‰)\)",
    re.IGNORECASE,
)
_DATE_ONLY_RE = re.compile(r"^\d{1,2}/\d{1,2}(?:/\d{2,4})?$")
_DATE_IN_TEXT_RE = re.compile(r"\b(\d{1,2}/\d{1,2})(?:/\d{2,4})?\b")


def parse_vietnamese_number(
    raw: str,
    *,
    prefer_vi_thousands: bool = True,
) -> float | None:
    """Parse Vietnamese/standard numeric strings into float.

    Examples:
      - ``"9.862,00"`` -> ``9862.0``
      - ``"19,71"`` -> ``19.71``
      - ``"5.587"`` (with ``prefer_vi_thousands=True``) -> ``5587.0``
      - ``".105,0"`` (leading OCR dot) -> ``105.0``
      - ``"24.59"`` -> ``24.59``
    """
    value = str(raw or "").strip().replace(" ", "")
    if not value:
        return None
    # Strip stray leading OCR period before a digit (e.g. ".105,0")
    if value.startswith(".") and len(value) > 1 and value[1].isdigit():
        value = value[1:]
    # Strip trailing punctuation
    value = value.rstrip(";:")
    if not _NUMBER_TOKEN_RE.fullmatch(value):
        return None
    if "," in value:
        # Vietnamese format: '.' thousands, ',' decimal
        normalized = value.replace(".", "").replace(",", ".")
    elif value.count(".") > 1:
        # Multiple dots -> thousands separators (e.g. 1.234.567)
        normalized = value.replace(".", "")
    elif prefer_vi_thousands and _VI_THOUSANDS_ONLY_RE.fullmatch(value):
        # Single dot followed by exactly 3 digits in Vietnamese legal/table text (e.g. 5.587 -> 5587)
        normalized = value.replace(".", "")
    else:
        normalized = value
    try:
        return float(normalized)
    except ValueError:
        return None


def normalize_unit_string(raw_unit: str | None) -> str:
    """Normalize raw unit strings (including OCR artifacts) to canonical forms."""
    u = re.sub(r"['`’]", "", str(raw_unit or "")).strip()
    if not u:
        return ""
    uf = fold_vietnamese_ocr(u).replace(" ", "")
    if ("tri" in uf or "trieu" in uf) and "m" in uf:
        return "triệu m³"
    if ("ty" in uf or "tỷ" in u.lower()) and "m" in uf:
        return "tỷ m³"
    if uf in {"m3/s", "m³/s", "m3s", "m³/s."}:
        return "m³/s"
    if uf in {"km2", "km²"}:
        return "km²"
    if uf in {"m3", "m³"}:
        return "m³"
    if uf in {"m", "cm", "mm", "km", "ha", "%", "‰", "mw", "mg/l", "g/l"}:
        return uf if uf != "mw" else "MW"
    return u


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class ExtractedCell:
    """One reconstructed cell/fact before knowledge-store canonicalization."""

    entity_raw: str
    attribute_raw: str
    raw_value: str
    normalized_value: float | None
    raw_unit: str
    normalized_unit: str
    conditions: dict[str, Any] = field(default_factory=dict)
    time_scope: str | None = None
    document_id: str = ""
    page_id: str = ""
    page_number: int = 0
    section_id: str = ""
    table_id: str = ""
    row_id: str = ""
    column_id: str = ""
    row_index: int = 0
    col_index: int = 0
    canonical_evidence_id: str = ""
    source_bbox: list[float] | None = None
    extraction_method: str = ""
    extraction_confidence: float = 0.0
    raw_snippet: str = ""
    structure_valid: bool = True
    validation_notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ReconstructedTable:
    """Layout-reconstructed table with structure validation metadata."""

    table_id: str
    document_id: str
    page_id: str
    page_number: int
    section_id: str
    table_kind: str  # "flood_table" | "spec_list" | "frequency_block" | "canonical_table"
    column_headers: list[str]
    row_labels: list[str]
    conditions: dict[str, Any] = field(default_factory=dict)
    cells: list[ExtractedCell] = field(default_factory=list)
    alignment_valid: bool = True
    expected_cell_count: int = 0
    extracted_cell_count: int = 0
    issues: list[str] = field(default_factory=list)
    extraction_method: str = ""

    def to_validation_dict(self) -> dict[str, Any]:
        return {
            "table_id": self.table_id,
            "document_id": self.document_id,
            "page_id": self.page_id,
            "page_number": self.page_number,
            "section_id": self.section_id,
            "table_kind": self.table_kind,
            "column_headers": self.column_headers,
            "row_labels": self.row_labels,
            "conditions": self.conditions,
            "alignment_valid": self.alignment_valid,
            "expected_cell_count": self.expected_cell_count,
            "extracted_cell_count": self.extracted_cell_count,
            "issues": self.issues,
            "extraction_method": self.extraction_method,
        }


# ---------------------------------------------------------------------------
# 1. Layout-aware horizontal flood table reconstructor (NO hardcoded entity zip)
# ---------------------------------------------------------------------------

_SECTION_RP_START_RE = re.compile(r"^(\d+)\.\s*l[uũ]\s*c[oó]\s*chu", re.IGNORECASE)
_RP_YEARS_RE = re.compile(r"(\d{2,5})\s*n[aăe]?m\b", re.IGNORECASE)
_SUBTABLE_FLOOD_RE = re.compile(
    r"^([a-z])\)\s*l[uũ]\s*d[aạ]ng\s*(?:n[aă]m\s*)?(\d{4})\b",
    re.IGNORECASE,
)
_HEADER_ANCHOR_RE = re.compile(
    r"^(?:dia\s*diem|t[eê]n\s*h[oò]|h[oò]\s*ch[uứ]a)\b",
    re.IGNORECASE,
)
_METRIC_ROW_QMAX_RE = re.compile(r"^q\s*max\s*\(([^)]+)\)\s*(.*)$", re.IGNORECASE)
_METRIC_ROW_W20_RE = re.compile(r"^w\s*20\s*(?:ng[aà]y)?\s*\(([^)]+)\)\s*(.*)$", re.IGNORECASE)
_GENERIC_METRIC_ROW_RE = re.compile(
    r"^([a-zA-Z0-9\s/]+?)\s*\((m3/s|m³/s|ty\s*m3|tỷ\s*m3|trieu\s*m3|triệu\s*m3|m|mm|cm|%)\)\s*(.*)$",
    re.IGNORECASE,
)


def _clean_page_lines(page_dict: dict[str, Any]) -> list[str]:
    text = str(
        page_dict.get("raw_text")
        or page_dict.get("text")
        or page_dict.get("normalized_text")
        or page_dict.get("index_text")
        or ""
    )
    return [re.sub(r"\s+", " ", ln).strip() for ln in text.splitlines() if ln.strip()]


def _is_numeric_line(line: str) -> bool:
    tokens = line.split()
    if not tokens:
        return False
    return all(parse_vietnamese_number(tok) is not None for tok in tokens)


def _parse_metric_row_label(line: str) -> tuple[str, str, str] | None:
    """Detect a metric row header line like 'Qmax(m3/s)' or 'W20 ngay(ty m3)'.

    Returns ``(metric_label, raw_unit, trailing_text)`` or ``None``.
    """
    folded = fold_vietnamese_ocr(line)
    m_q = _METRIC_ROW_QMAX_RE.match(folded)
    if m_q:
        return "Qmax", m_q.group(1).strip(), m_q.group(2).strip()
    m_w = _METRIC_ROW_W20_RE.match(folded)
    if m_w:
        return "W20 ngày", m_w.group(1).strip(), m_w.group(2).strip()
    m_g = _GENERIC_METRIC_ROW_RE.match(folded)
    if m_g and not _HEADER_ANCHOR_RE.match(folded):
        return m_g.group(1).strip(), m_g.group(2).strip(), m_g.group(3).strip()
    return None


def reconstruct_flood_tables_from_page(
    page_dict: dict[str, Any],
) -> list[ReconstructedTable]:
    """Reconstruct multi-column horizontal flood tables from a page without hardcoded entity lists.

    Extracts the ACTUAL column headers in the exact order they appear after the
    table header anchor (e.g. ``Dia diem (Ho)``), preserves column indices,
    strictly resets ``return_period`` and ``flood_pattern`` on every new section
    or subtable heading, and aligns each data row (``Qmax``, ``W20``, etc.) by
    exact column index (flagging ``COLUMN_COUNT_MISMATCH`` if counts disagree).
    """
    lines = _clean_page_lines(page_dict)
    if not lines:
        return []

    doc_id = str(page_dict.get("doc_id") or page_dict.get("document_id") or "")
    page_num = int(page_dict.get("page_number") or 0)
    page_id = str(
        page_dict.get("page_id")
        or (f"PAGE_{doc_id}_{page_num:04d}" if doc_id and page_num else "")
    )
    ev_id = str(page_dict.get("evidence_id") or page_id)
    ocr_conf = float(page_dict.get("ocr_mean_confidence") or 0.90)
    if ocr_conf > 1.0:
        ocr_conf = round(ocr_conf / 100.0, 4)

    tables: list[ReconstructedTable] = []
    active_return_period: str | None = None
    active_return_period_years: int | None = None
    active_flood_pattern: str | None = None
    active_flood_year: int | None = None
    active_section_num: str | None = None
    active_subtable_letter: str | None = None

    i = 0
    subtable_counter = 0
    while i < len(lines):
        line = lines[i]
        folded = fold_vietnamese_ocr(line)

        # 1. Numbered return-period section heading (e.g. "1. Lu co chu\nlplai 300 nm." or "2. Lu co chu ky lp lai 500 nm.")
        sec_m = _SECTION_RP_START_RE.match(folded)
        if sec_m:
            # STRICT SCOPE RESET on new numbered section
            active_section_num = sec_m.group(1)
            active_flood_pattern = None
            active_flood_year = None
            active_subtable_letter = None
            active_return_period = None
            active_return_period_years = None

            rp_m = _RP_YEARS_RE.search(folded)
            if not rp_m and i + 1 < len(lines):
                next_folded = fold_vietnamese_ocr(lines[i + 1])
                rp_m = _RP_YEARS_RE.search(next_folded)
                if rp_m:
                    i += 1
            if rp_m:
                active_return_period_years = int(rp_m.group(1))
                active_return_period = f"chu kỳ {active_return_period_years} năm"
            i += 1
            continue

        # 2. Subtable flood-pattern heading (e.g. "a) Lu dang 1969")
        sub_m = _SUBTABLE_FLOOD_RE.match(folded)
        if sub_m:
            # STRICT SCOPE RESET on new subtable
            active_subtable_letter = sub_m.group(1).lower()
            active_flood_year = int(sub_m.group(2))
            active_flood_pattern = f"lũ dạng năm {active_flood_year}"
            i += 1
            continue

        # 3. Table header anchor (e.g. "Dia diem (Ho)" / "Dia diem (H)")
        if _HEADER_ANCHOR_RE.match(folded):
            header_anchor_line = line
            i += 1
            # Extract ACTUAL column headers in exact appearance order until a metric row or section break
            col_headers: list[str] = []
            while i < len(lines):
                cand = lines[i]
                cand_f = fold_vietnamese_ocr(cand)
                if (
                    _parse_metric_row_label(cand) is not None
                    or _SECTION_RP_START_RE.match(cand_f)
                    or _SUBTABLE_FLOOD_RE.match(cand_f)
                    or _HEADER_ANCHOR_RE.match(cand_f)
                    or _is_numeric_line(cand)
                ):
                    break
                col_headers.append(cand)
                i += 1

            if not col_headers:
                continue

            subtable_counter += 1
            sec_parts = ["PL1"]
            if active_section_num:
                sec_parts.append(f"S{active_section_num}")
            if active_subtable_letter:
                sec_parts.append(active_subtable_letter.upper())
            section_id = "_".join(sec_parts)
            table_id = f"{page_id}#FLOOD_T{subtable_counter:02d}"

            conditions: dict[str, Any] = {}
            if active_return_period:
                conditions["return_period"] = active_return_period
            if active_return_period_years is not None:
                conditions["return_period_years"] = active_return_period_years
            if active_flood_pattern:
                conditions["flood_pattern"] = active_flood_pattern
            if active_flood_year is not None:
                conditions["flood_year"] = active_flood_year

            rec_table = ReconstructedTable(
                table_id=table_id,
                document_id=doc_id,
                page_id=page_id,
                page_number=page_num,
                section_id=section_id,
                table_kind="flood_table",
                column_headers=list(col_headers),
                row_labels=[],
                conditions=dict(conditions),
                extraction_method="v5_layout_flood_table_reconstructor",
            )

            # Parse each metric row belonging to this subtable
            row_idx = 0
            while i < len(lines):
                row_line = lines[i]
                row_f = fold_vietnamese_ocr(row_line)
                if (
                    _SECTION_RP_START_RE.match(row_f)
                    or _SUBTABLE_FLOOD_RE.match(row_f)
                    or _HEADER_ANCHOR_RE.match(row_f)
                ):
                    break
                metric_parsed = _parse_metric_row_label(row_line)
                if metric_parsed is None:
                    break
                metric_label, raw_unit, trailing = metric_parsed
                norm_unit = normalize_unit_string(raw_unit)
                rec_table.row_labels.append(f"{metric_label} ({raw_unit})")
                i += 1

                # Collect value tokens for this metric row (either inline trailing or stacked lines)
                raw_values: list[str] = []
                if trailing:
                    for tok in trailing.split():
                        if parse_vietnamese_number(tok) is not None:
                            raw_values.append(tok)
                while i < len(lines):
                    val_line = lines[i]
                    val_f = fold_vietnamese_ocr(val_line)
                    if (
                        _parse_metric_row_label(val_line) is not None
                        or _SECTION_RP_START_RE.match(val_f)
                        or _SUBTABLE_FLOOD_RE.match(val_f)
                        or _HEADER_ANCHOR_RE.match(val_f)
                    ):
                        break
                    if _is_numeric_line(val_line):
                        raw_values.extend(val_line.split())
                        i += 1
                    else:
                        break

                rec_table.expected_cell_count += len(col_headers)

                # STRICT COLUMN-COUNT ALIGNMENT CHECK: never silently zip mismatched columns!
                if len(raw_values) != len(col_headers):
                    rec_table.alignment_valid = False
                    rec_table.issues.append(
                        f"COLUMN_COUNT_MISMATCH at row '{metric_label}': "
                        f"headers={len(col_headers)} vs values={len(raw_values)}"
                    )
                    row_idx += 1
                    continue

                # Determine whether '.' is Vietnamese thousands separator for this row
                is_discharge_row = norm_unit == "m³/s" or metric_label.lower() == "qmax"
                row_id = f"R{row_idx:02d}_{fold_vietnamese_ocr(metric_label).replace(' ', '_')}"

                for col_idx, (col_hdr, val_str) in enumerate(zip(col_headers, raw_values)):
                    num_val = parse_vietnamese_number(
                        val_str,
                        prefer_vi_thousands=is_discharge_row,
                    )
                    col_id = f"C{col_idx:02d}"
                    snippet = (
                        f"{active_return_period or ''} | {active_flood_pattern or ''} | "
                        f"{header_anchor_line}: {col_hdr} | {metric_label}({raw_unit}): {val_str}"
                    ).strip(" |")
                    cell = ExtractedCell(
                        entity_raw=col_hdr,
                        attribute_raw=metric_label,
                        raw_value=val_str,
                        normalized_value=num_val,
                        raw_unit=raw_unit,
                        normalized_unit=norm_unit,
                        conditions=dict(conditions),
                        time_scope=active_return_period,
                        document_id=doc_id,
                        page_id=page_id,
                        page_number=page_num,
                        section_id=section_id,
                        table_id=table_id,
                        row_id=row_id,
                        column_id=col_id,
                        row_index=row_idx,
                        col_index=col_idx,
                        canonical_evidence_id=ev_id,
                        source_bbox=None,
                        extraction_method="v5_layout_flood_table_reconstructor",
                        extraction_confidence=round(min(0.99, max(0.75, ocr_conf)), 4),
                        raw_snippet=snippet,
                        structure_valid=(num_val is not None),
                    )
                    rec_table.cells.append(cell)
                    rec_table.extracted_cell_count += 1

                row_idx += 1

            if rec_table.row_labels:
                tables.append(rec_table)
            continue

        i += 1

    return tables


# ---------------------------------------------------------------------------
# 2. Technical specification list reconstructor (Điều 4 / Điều 5 across docs)
# ---------------------------------------------------------------------------

_SPEC_SECTION_HEADER_RE = re.compile(r"^\s*(\d{1,2})\.\s+([^:]{2,90}):\s*$")
_SPEC_VALUE_UNIT_RE = re.compile(
    r"^\s*([+-]?\.?\d+(?:[.,]\d+)*)\s*"
    r"((?:tri[ệeẹuçu]*\s*['`’]?\s*m[³3]|t[ỷy]\s*['`’]?\s*m[³3]|m[³3]/s|km[²2]|mm|cm|m|ha|mw|%|‰))"
    r"\s*[;.,]?\s*$",
    re.IGNORECASE,
)
_SPEC_BULLET_PREFIX_RE = re.compile(r"^\s*[-–—•+]\s*(.+)$")
_MAJOR_HEADING_RE = re.compile(
    r"^(?:dieu|chuong|churong|bang|bng|phu\s*luc)\s+[0-9ivx]+",
    re.IGNORECASE,
)
_ARTICLE_NUM_RE = re.compile(r"^(?:dieu)\s+(\d+)", re.IGNORECASE)


def _canonicalize_spec_label(raw_label: str) -> tuple[str, dict[str, Any]]:
    """Extract canonical Vietnamese attribute label and structured conditions."""
    label = re.sub(r"\s+", " ", str(raw_label or "")).strip(" :-–—•+")
    conditions: dict[str, Any] = {}

    paren_m = re.search(r"\(([^)]+)\)", label)
    if paren_m:
        cond_raw = re.sub(r"\s+", " ", paren_m.group(1)).strip()
        conditions["design_condition"] = cond_raw
        label_core = re.sub(r"\s*\([^)]*\)", "", label).strip(" :-–—")
    else:
        label_core = label
        freq_m = re.search(
            r"(?:ứng\s*với\s*|ung\s*voi\s*)?(?:tần\s*suất|tan\s*suat|tàn\s*suát)\s*(\d+(?:[.,]\d+)?\s*%)",
            label_core,
            re.IGNORECASE,
        )
        if freq_m:
            freq_val = freq_m.group(1).replace(" ", "")
            conditions["frequency"] = freq_val
            conditions["design_condition"] = f"tần suất {freq_val}"
            label_core = label_core[: freq_m.start()].strip(" :-–—")

    folded = fold_vietnamese_ocr(label_core)
    has_water_word = any(
        tok in folded
        for tok in ("nuoc", "muc", "mc ", "myc ", "mue ", "mye ", "mae ", "mac ", "mqe ", "mge ")
    )
    if "dang binh thuong" in folded or ("binh thuong" in folded and has_water_word):
        return "Mực nước dâng bình thường", conditions
    if "chet" in folded and has_water_word:
        if "phat dien" in folded or "phat din" in folded:
            conditions["sub_type"] = "phát điện"
            return "Mực nước chết phát điện", conditions
        return "Mực nước chết", conditions
    if ("thiet ke" in folded or "thit ke" in folded) and has_water_word:
        return "Mực nước lớn nhất thiết kế", conditions
    if ("kiem tra" in folded or "kim tra" in folded) and has_water_word:
        return "Mực nước lớn nhất kiểm tra", conditions
    if has_water_word and ("lu" in folded or "1u" in folded or "iu" in folded) and conditions:
        return "Mực nước lũ", conditions
    if "dung ti" in folded and ("toan bo" in folded or re.search(r"\btoan\s*b\b", folded)):
        return "Dung tích toàn bộ", conditions
    if "dung ti" in folded and ("huu ich" in folded or "hu ich" in folded):
        return "Dung tích hữu ích", conditions
    if "dung ti" in folded and "chet" in folded:
        return "Dung tích chết", conditions
    return label_core, conditions


def _is_valid_spec_entity_header(candidate: str) -> bool:
    """Filter out prose sentences that happen to start with '1. ...:'."""
    f = fold_vietnamese_ocr(candidate)
    if len(candidate) > 60 or len(candidate.split()) > 8:
        return False
    # Reject generic legal prose headings like "Trong mua lu", "Trong mua can", "Doi voi ..."
    prose_prefixes = (
        "trong mua",
        "thoi gian",
        "nguyen tac",
        "tham quyen",
        "doi voi",
        "khi ",
        "truong hop",
        "cac tinh huong",
        "mua lu",
        "mua can",
    )
    if any(f.startswith(p) for p in prose_prefixes):
        return False
    return True


def reconstruct_spec_lists_from_page(
    page_dict: dict[str, Any],
    *,
    carry_entity: str | None = None,
    carry_section_id: str | None = None,
) -> tuple[list[ReconstructedTable], str | None, str | None]:
    """Reconstruct numbered technical specification bullet lists from one page.

    Returns ``(tables, trailing_entity, trailing_section_id)`` so callers
    processing multi-page articles (e.g. QĐ 740 p5->p6 or QĐ 214 p5->p6) can
    carry the active entity across page breaks without losing trailing specs.
    """
    lines = _clean_page_lines(page_dict)
    if len(lines) < 2:
        return [], carry_entity, carry_section_id

    doc_id = str(page_dict.get("doc_id") or page_dict.get("document_id") or "")
    page_num = int(page_dict.get("page_number") or 0)
    page_id = str(
        page_dict.get("page_id")
        or (f"PAGE_{doc_id}_{page_num:04d}" if doc_id and page_num else "")
    )
    ev_id = str(page_dict.get("evidence_id") or page_id)
    ocr_conf = float(page_dict.get("ocr_mean_confidence") or 0.90)
    if ocr_conf > 1.0:
        ocr_conf = round(ocr_conf / 100.0, 4)

    current_entity: str | None = carry_entity
    current_section_id: str = carry_section_id or "SPEC"
    entity_row_idx = 0 if carry_entity else -1
    col_idx = 0
    pending_value: tuple[str, str, str] | None = None
    table_id = f"{page_id}#SPEC"

    cells: list[ExtractedCell] = []
    seen_entities: list[str] = []
    seen_attrs: list[str] = []

    def _emit(
        entity_raw: str,
        label_part: str,
        val_str: str,
        raw_unit: str,
        snippet: str,
    ) -> None:
        nonlocal col_idx
        num_val = parse_vietnamese_number(val_str, prefer_vi_thousands=True)
        if num_val is None:
            return
        attr_name, conds = _canonicalize_spec_label(label_part)
        if not attr_name:
            return
        norm_unit = normalize_unit_string(raw_unit)
        if entity_raw not in seen_entities:
            seen_entities.append(entity_raw)
        if attr_name not in seen_attrs:
            seen_attrs.append(attr_name)
        cells.append(
            ExtractedCell(
                entity_raw=entity_raw,
                attribute_raw=attr_name,
                raw_value=val_str,
                normalized_value=num_val,
                raw_unit=raw_unit.strip(),
                normalized_unit=norm_unit,
                conditions=conds,
                time_scope=None,
                document_id=doc_id,
                page_id=page_id,
                page_number=page_num,
                section_id=current_section_id,
                table_id=table_id,
                row_id=f"R{max(0, entity_row_idx):02d}",
                column_id=f"C{col_idx:02d}",
                row_index=max(0, entity_row_idx),
                col_index=col_idx,
                canonical_evidence_id=ev_id,
                source_bbox=None,
                extraction_method="v5_spec_list_reconstructor",
                extraction_confidence=round(min(0.99, max(0.75, ocr_conf)), 4),
                raw_snippet=snippet,
                structure_valid=True,
            )
        )
        col_idx += 1

    i = 0
    while i < len(lines):
        line = lines[i]
        folded = fold_vietnamese_ocr(line)

        # Major section break resets active entity
        if _MAJOR_HEADING_RE.match(folded):
            art_m = _ARTICLE_NUM_RE.match(folded)
            if art_m:
                current_section_id = f"DIEU_{art_m.group(1)}"
            else:
                current_section_id = "SPEC"
            current_entity = None
            pending_value = None
            i += 1
            continue

        # Numbered entity header: e.g. "1. Hò Son La:"
        hdr_m = _SPEC_SECTION_HEADER_RE.match(line)
        if hdr_m:
            cand_ent = hdr_m.group(2).strip(" :.;,")
            if _is_valid_spec_entity_header(cand_ent):
                current_entity = cand_ent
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
                    vm = _SPEC_VALUE_UNIT_RE.match(val_part)
                    if vm:
                        _emit(current_entity, label_part, vm.group(1), vm.group(2), line)
                    pending_value = None
                    i += 1
                    continue

                # Label-only line ending with ":" -> check next line first, then pending OCR-swapped value
                next_vm = _SPEC_VALUE_UNIT_RE.match(lines[i + 1]) if i + 1 < len(lines) else None
                if next_vm:
                    _emit(
                        current_entity,
                        label_part,
                        next_vm.group(1),
                        next_vm.group(2),
                        f"{line} {lines[i + 1]}",
                    )
                    pending_value = None
                    i += 2
                    continue

                if pending_value is not None:
                    val_str, raw_unit, pending_raw = pending_value
                    _emit(
                        current_entity,
                        label_part,
                        val_str,
                        raw_unit,
                        f"{pending_raw} {line}",
                    )
                    pending_value = None
                    i += 1
                    continue

            pending_value = None
            i += 1
            continue

        # Standalone value line (OCR-swapped value before bullet label, e.g. QĐ 740 Tuyên Quang / Lai Châu)
        standalone_vm = _SPEC_VALUE_UNIT_RE.match(line)
        if standalone_vm:
            pending_value = (standalone_vm.group(1), standalone_vm.group(2), line)
        else:
            # Ignore lone page numbers at bottom of page so they don't clear carry_entity
            if not re.fullmatch(r"\d{1,3}\.?", line):
                pending_value = None
        i += 1

    if not cells:
        return [], current_entity, current_section_id

    rec_table = ReconstructedTable(
        table_id=table_id,
        document_id=doc_id,
        page_id=page_id,
        page_number=page_num,
        section_id=current_section_id,
        table_kind="spec_list",
        column_headers=seen_attrs,
        row_labels=seen_entities,
        conditions={},
        cells=cells,
        alignment_valid=True,
        expected_cell_count=len(cells),
        extracted_cell_count=len(cells),
        extraction_method="v5_spec_list_reconstructor",
    )
    return [rec_table], current_entity, current_section_id


def reconstruct_spec_lists_from_pages(
    pages: Sequence[dict[str, Any]],
) -> list[ReconstructedTable]:
    """Reconstruct spec lists across an ordered sequence of pages from the same document."""
    ordered = sorted(pages, key=lambda p: int(p.get("page_number") or 0))
    all_tables: list[ReconstructedTable] = []
    carry_entity: str | None = None
    carry_section_id: str | None = None
    prev_page_num: int | None = None

    for page in ordered:
        pnum = int(page.get("page_number") or 0)
        if prev_page_num is not None and pnum != prev_page_num + 1:
            carry_entity = None
            carry_section_id = None
        tables, carry_entity, carry_section_id = reconstruct_spec_lists_from_page(
            page,
            carry_entity=carry_entity,
            carry_section_id=carry_section_id,
        )
        all_tables.extend(tables)
        prev_page_num = pnum

    return all_tables


# ---------------------------------------------------------------------------
# 3. Stacked frequency-table blocks (V4PAGE prose tables) & canonical tables.jsonl
# ---------------------------------------------------------------------------

def reconstruct_frequency_blocks_from_page(
    page_dict: dict[str, Any],
) -> list[ReconstructedTable]:
    """Reconstruct stacked frequency-table blocks inside digital-born V4 pages."""
    lines = _clean_page_lines(page_dict)
    if not lines:
        return []
    doc_id = str(page_dict.get("doc_id") or page_dict.get("document_id") or "")
    page_num = int(page_dict.get("page_number") or 0)
    page_id = str(
        page_dict.get("page_id")
        or (f"PAGE_{doc_id}_{page_num:04d}" if doc_id and page_num else "")
    )
    ev_id = str(page_dict.get("evidence_id") or page_id)

    tables: list[ReconstructedTable] = []
    i = 0
    blk_idx = 0
    while i < len(lines):
        cap = lines[i]
        cap_f = fold_vietnamese_ocr(cap)
        if cap.endswith(":") and "tan suat" in cap_f and "tai " in cap_f:
            ent_m = re.search(r"tại\s+([^:]+):$", cap, re.IGNORECASE)
            entity = ent_m.group(1).strip() if ent_m else ""
            attr = "Lượng mưa" if "luong mua" in cap_f else cap.split("ứng với")[0].strip()
            season_m = re.search(r"(vụ\s+[^,.;:]+?)(?:\s+ứng|\s+tại|$)", cap, re.IGNORECASE)
            time_scope = season_m.group(1).strip() if season_m else None

            raw_unit = ""
            j = i + 1
            header_lines: list[str] = []
            while j < len(lines) and j <= i + 4 and not re.match(r"^\d+\s+\d{1,3}%", lines[j]):
                header_lines.append(lines[j])
                um = _UNIT_IN_PAREN_RE.search(lines[j])
                if um:
                    raw_unit = um.group(1)
                j += 1

            cells: list[ExtractedCell] = []
            row_labels: list[str] = []
            row_idx = 0
            table_id = f"{page_id}#FREQ_B{blk_idx:02d}"
            while j < len(lines):
                rm = re.match(r"^(\d+)\s+(\d{1,3}%)\s+([+-]?\d+(?:[.,]\d+)?)\s*$", lines[j])
                if not rm:
                    break
                freq_str = rm.group(2)
                val_str = rm.group(3)
                num_val = parse_vietnamese_number(val_str, prefer_vi_thousands=False)
                if entity and num_val is not None:
                    row_labels.append(freq_str)
                    cells.append(
                        ExtractedCell(
                            entity_raw=entity,
                            attribute_raw=attr,
                            raw_value=val_str,
                            normalized_value=num_val,
                            raw_unit=raw_unit,
                            normalized_unit=normalize_unit_string(raw_unit),
                            conditions={"frequency": freq_str, "design_condition": f"tần suất {freq_str}"},
                            time_scope=time_scope,
                            document_id=doc_id,
                            page_id=page_id,
                            page_number=page_num,
                            section_id=f"FREQ_{blk_idx:02d}",
                            table_id=table_id,
                            row_id=f"R{row_idx:02d}",
                            column_id="C02",
                            row_index=row_idx,
                            col_index=2,
                            canonical_evidence_id=ev_id,
                            source_bbox=None,
                            extraction_method="v5_frequency_block_reconstructor",
                            extraction_confidence=0.95,
                            raw_snippet=f"{cap} {' '.join(header_lines)} {lines[j]}",
                            structure_valid=True,
                        )
                    )
                row_idx += 1
                j += 1

            if cells:
                tables.append(
                    ReconstructedTable(
                        table_id=table_id,
                        document_id=doc_id,
                        page_id=page_id,
                        page_number=page_num,
                        section_id=f"FREQ_{blk_idx:02d}",
                        table_kind="frequency_block",
                        column_headers=["TT", "Tần suất", f"{attr} ({raw_unit})"],
                        row_labels=row_labels,
                        conditions={"time_scope": time_scope} if time_scope else {},
                        cells=cells,
                        alignment_valid=True,
                        expected_cell_count=len(cells),
                        extracted_cell_count=len(cells),
                        extraction_method="v5_frequency_block_reconstructor",
                    )
                )
                blk_idx += 1
            i = j
            continue
        i += 1

    return tables


def _expand_inherited_headers(headers: list[str]) -> list[str]:
    expanded: list[str] = []
    active_prefix: str | None = None
    for raw in headers:
        h = re.sub(r"\s+", " ", str(raw or "")).strip()
        if "—" in h:
            prefix, suffix = [part.strip() for part in h.split("—", 1)]
            active_prefix = prefix if _DATE_ONLY_RE.fullmatch(suffix) else None
            expanded.append(h)
        elif _DATE_ONLY_RE.fullmatch(h) and active_prefix:
            expanded.append(f"{active_prefix} — {h}")
        else:
            active_prefix = None
            expanded.append(h)
    return expanded


def _extract_unit_from_header(header: str, sibling_headers: list[str] | None = None) -> str:
    m = _UNIT_IN_PAREN_RE.search(str(header or ""))
    if m:
        return m.group(1)
    nh = fold_vietnamese_ocr(header)
    if nh in {"bd i", "bd ii", "bd iii", "bao dong i", "bao dong ii", "bao dong iii"} and sibling_headers:
        for sib in sibling_headers:
            ns = fold_vietnamese_ocr(sib)
            if "muc nuoc" in ns and "(m)" in ns:
                return "m"
    return ""


def reconstruct_canonical_table_records(table_dict: dict[str, Any]) -> ReconstructedTable | None:
    """Convert one canonical ``data/tables.jsonl`` entry into a V5 ReconstructedTable."""
    table_id = str(table_dict.get("table_id") or "").strip()
    if not table_id:
        return None
    doc_id = str(table_dict.get("doc_id") or "").strip()
    page_num = int(table_dict.get("page_number") or 0)
    page_id = str(table_dict.get("page_id") or f"PAGE_{doc_id}_{page_num:04d}")
    raw_headers = list(table_dict.get("column_labels") or table_dict.get("headers") or [])
    expanded_headers = _expand_inherited_headers(raw_headers)
    row_labels = list(table_dict.get("row_labels") or [])
    bbox = table_dict.get("bbox")
    struct_qual = str(table_dict.get("structural_quality") or "").upper()

    cells: list[ExtractedCell] = []
    issues: list[str] = []
    if struct_qual and struct_qual not in {"GOOD", "HIGH", "PASS", "VALID"}:
        issues.append(f"STRUCTURAL_QUALITY_{struct_qual}")

    for cell in table_dict.get("cells") or []:
        r_idx = int(cell.get("row_index", 0))
        c_idx = int(cell.get("column_index", 0))
        raw_val = str(cell.get("raw_cell") or "").strip()
        if not raw_val or raw_val.lower() == "none":
            continue
        num_val = parse_vietnamese_number(raw_val, prefer_vi_thousands=False)
        if num_val is None:
            continue
        r_label = str(
            cell.get("row_label")
            or (row_labels[r_idx] if 0 <= r_idx < len(row_labels) else "")
            or ""
        ).strip()
        if not r_label:
            continue
        raw_col = str(
            cell.get("column_label")
            or (raw_headers[c_idx] if 0 <= c_idx < len(raw_headers) else "")
            or ""
        ).strip()
        col_hdr = expanded_headers[c_idx] if 0 <= c_idx < len(expanded_headers) else raw_col
        raw_unit = _extract_unit_from_header(col_hdr, expanded_headers)
        date_m = _DATE_IN_TEXT_RE.search(col_hdr)
        time_scope = date_m.group(1) if date_m else None
        conds: dict[str, Any] = {}
        if "—" in col_hdr or time_scope:
            conds["column_condition"] = col_hdr
        cells.append(
            ExtractedCell(
                entity_raw=r_label,
                attribute_raw=col_hdr,
                raw_value=raw_val,
                normalized_value=num_val,
                raw_unit=raw_unit,
                normalized_unit=normalize_unit_string(raw_unit),
                conditions=conds,
                time_scope=time_scope,
                document_id=doc_id,
                page_id=page_id,
                page_number=page_num,
                section_id=table_id,
                table_id=table_id,
                row_id=f"R{r_idx:03d}",
                column_id=f"C{c_idx:03d}",
                row_index=r_idx,
                col_index=c_idx,
                canonical_evidence_id=f"{table_id}_R{r_idx:03d}_C{c_idx:03d}",
                source_bbox=list(bbox) if isinstance(bbox, (list, tuple)) and len(bbox) == 4 else None,
                extraction_method="v5_canonical_table_cell",
                extraction_confidence=0.96 if not issues else 0.80,
                raw_snippet=f"{r_label} | {col_hdr}: {raw_val}",
                structure_valid=(not issues),
            )
        )

    return ReconstructedTable(
        table_id=table_id,
        document_id=doc_id,
        page_id=page_id,
        page_number=page_num,
        section_id=table_id,
        table_kind="canonical_table",
        column_headers=expanded_headers,
        row_labels=row_labels,
        conditions={},
        cells=cells,
        alignment_valid=(len(issues) == 0),
        expected_cell_count=len(cells),
        extracted_cell_count=len(cells),
        issues=issues,
        extraction_method="v5_canonical_table_cell",
    )


# ---------------------------------------------------------------------------
# 4. Native PyMuPDF (fitz) page extractor helper (for Phase B bake-off)
# ---------------------------------------------------------------------------

def extract_pdf_page_native(
    pdf_path: str | Path,
    page_number: int,
) -> dict[str, Any]:
    """Extract text blocks, bounding boxes, image coverage, and native tables via PyMuPDF.

    ``page_number`` is 1-based.
    """
    if fitz is None:
        raise RuntimeError(
            "PyMuPDF (fitz) is not installed in this Python environment. "
            "Run with system Python for native PDF extraction."
        )
    path = Path(pdf_path)
    if not path.exists():
        raise FileNotFoundError(f"PDF not found: {path}")

    with fitz.open(str(path)) as doc:
        if page_number < 1 or page_number > len(doc):
            raise IndexError(f"Page {page_number} out of range (1..{len(doc)}) for {path}")
        page = doc[page_number - 1]
        rect = page.rect
        page_area = max(1.0, float(rect.width * rect.height))

        text = page.get_text("text") or ""
        raw_blocks = page.get_text("blocks") or []
        blocks: list[dict[str, Any]] = []
        image_area = 0.0
        for b in raw_blocks:
            x0, y0, x1, y1, b_text, b_no, b_type = b[:7]
            bbox = [round(float(x0), 2), round(float(y0), 2), round(float(x1), 2), round(float(y1), 2)]
            if b_type == 1:  # image block
                image_area += max(0.0, (x1 - x0) * (y1 - y0))
            blocks.append(
                {
                    "block_no": int(b_no),
                    "block_type": "image" if b_type == 1 else "text",
                    "bbox": bbox,
                    "text": str(b_text or "").strip() if b_type == 0 else "",
                }
            )

        images = page.get_images(full=True) or []
        image_coverage = round(min(1.0, image_area / page_area), 4)
        # Also check full-page image drawings if raw_blocks didn't count them
        if images and image_coverage == 0.0 and len(text.strip()) < 30:
            image_coverage = 1.0

        native_tables: list[dict[str, Any]] = []
        if hasattr(page, "find_tables"):
            try:
                tf = page.find_tables()
                for t_idx, tbl in enumerate(tf.tables or []):
                    extracted = tbl.extract() or []
                    native_tables.append(
                        {
                            "table_index": t_idx,
                            "bbox": [round(float(v), 2) for v in tbl.bbox],
                            "row_count": len(extracted),
                            "col_count": max((len(r) for r in extracted), default=0),
                            "rows": extracted,
                        }
                    )
            except Exception:
                pass

        return {
            "pdf_path": str(path),
            "page_number": page_number,
            "width": round(float(rect.width), 2),
            "height": round(float(rect.height), 2),
            "text": text,
            "char_count": len(text.strip()),
            "word_count": len(text.split()),
            "block_count": len(blocks),
            "text_block_count": sum(1 for b in blocks if b["block_type"] == "text"),
            "image_count": len(images),
            "image_coverage_ratio": image_coverage,
            "is_scanned_likely": (len(text.strip()) < 40 and (len(images) > 0 or image_coverage > 0.5)),
            "table_count": len(native_tables),
            "tables": native_tables,
            "blocks": blocks,
            "extractor": "pymupdf_native",
        }


def extract_pdf_native(
    pdf_path: str | Path,
    page_numbers: Iterable[int] | None = None,
) -> list[dict[str, Any]]:
    """Extract native PyMuPDF data for selected (or all) 1-based pages of a PDF."""
    if fitz is None:
        raise RuntimeError("PyMuPDF (fitz) is not installed in this Python environment.")
    path = Path(pdf_path)
    with fitz.open(str(path)) as doc:
        total = len(doc)
    targets = list(page_numbers) if page_numbers is not None else list(range(1, total + 1))
    return [extract_pdf_page_native(path, pnum) for pnum in targets if 1 <= pnum <= total]
