"""Structured Knowledge Store (JSONL + SQLite) for VietIRR-RAG Corpus V5.

Implements:
- Exact 25-field ``StructuredKnowledgeRecord`` schema.
- ``EntityRegistry`` with official names, no-diacritic forms, aliases, entity
  types, and ambiguity detection.
- ``AttributeNormalizer`` with strict separation of confusable hydrological
  attributes (e.g. ``muc_nuoc_chet`` vs ``muc_nuoc_dang_binh_thuong``,
  ``qmax`` vs ``tong_luong_lu_w20``, ``dung_tich_toan_bo`` vs
  ``dung_tich_huu_ich``, ``luu_luong_vao`` vs ``luu_luong_xa``).
- ``validate_record`` and conflict detection classifying records into
  ``SOURCE_VERIFIED``, ``STRUCTURE_VALIDATED``, ``UNVERIFIED``, ``CONFLICTED``,
  and ``NEEDS_REVIEW``.
- ``StructuredKnowledgeStore`` backed by JSONL and SQLite with fail-closed
  ``lookup()`` that flags ambiguity/conflicts instead of silently picking first.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from viirr_v5.document_intelligence import ExtractedCell, fold_vietnamese_ocr, normalize_unit_string


SCHEMA_FIELDS: tuple[str, ...] = (
    "record_id",
    "entity_id",
    "entity_name",
    "entity_type",
    "attribute_id",
    "attribute_name",
    "raw_value",
    "normalized_value",
    "raw_unit",
    "normalized_unit",
    "conditions",
    "time_scope",
    "effective_date",
    "document_id",
    "document_version",
    "page_number",
    "section_id",
    "table_id",
    "row_id",
    "column_id",
    "canonical_evidence_id",
    "source_bbox",
    "extraction_method",
    "extraction_confidence",
    "validation_status",
)

VALID_STATUSES: frozenset[str] = frozenset(
    {
        "SOURCE_VERIFIED",
        "STRUCTURE_VALIDATED",
        "UNVERIFIED",
        "CONFLICTED",
        "NEEDS_REVIEW",
    }
)


def _slugify(text: str) -> str:
    folded = fold_vietnamese_ocr(text)
    slug = re.sub(r"[^a-z0-9]+", "_", folded).strip("_")
    return slug or "unknown"


# ---------------------------------------------------------------------------
# Entity Registry
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class EntityEntry:
    entity_id: str
    official_name: str
    no_diacritics: str
    aliases: tuple[str, ...]
    entity_type: str  # "reservoir" | "hydrological_station" | "dam" | "river" | "province_station" | "other"


_DEFAULT_ENTITIES: tuple[EntityEntry, ...] = (
    # Red River - Thai Binh (QĐ 740/QĐ-TTg)
    EntityEntry(
        entity_id="ENT_HO_SON_LA",
        official_name="Hồ Sơn La",
        no_diacritics="ho son la",
        aliases=("son la", "ho son la", "ho chua son la", "thuy dien son la", "hò son la"),
        entity_type="reservoir",
    ),
    EntityEntry(
        entity_id="ENT_HO_HOA_BINH",
        official_name="Hồ Hòa Bình",
        no_diacritics="ho hoa binh",
        aliases=("hoa binh", "ho hoa binh", "ho hoà binh", "ho chua hoa binh", "thuy dien hoa binh", "hò hòa binh"),
        entity_type="reservoir",
    ),
    EntityEntry(
        entity_id="ENT_HO_TUYEN_QUANG",
        official_name="Hồ Tuyên Quang",
        no_diacritics="ho tuyen quang",
        aliases=("tuyen quang", "ho tuyen quang", "ho chua tuyen quang", "thuy dien tuyen quang", "hò tuyen quang"),
        entity_type="reservoir",
    ),
    EntityEntry(
        entity_id="ENT_HO_THAC_BA",
        official_name="Hồ Thác Bà",
        no_diacritics="ho thac ba",
        aliases=("thac ba", "ho thac ba", "ho chua thac ba", "thuy dien thac ba", "hò thác bà"),
        entity_type="reservoir",
    ),
    EntityEntry(
        entity_id="ENT_HO_LAI_CHAU",
        official_name="Hồ Lai Châu",
        no_diacritics="ho lai chau",
        aliases=("lai chau", "ho lai chau", "ho chua lai chau", "thuy dien lai chau", "hò lai châu"),
        entity_type="reservoir",
    ),
    EntityEntry(
        entity_id="ENT_HO_BAN_CHAT",
        official_name="Hồ Bản Chát",
        no_diacritics="ho ban chat",
        aliases=("ban chat", "ho ban chat", "ho chua ban chat", "thuy dien ban chat", "hò bån chát"),
        entity_type="reservoir",
    ),
    EntityEntry(
        entity_id="ENT_HO_HUOI_QUANG",
        official_name="Hồ Huội Quảng",
        no_diacritics="ho huoi quang",
        aliases=("huoi quang", "ho huoi quang", "hui quang", "ho hui quang", "hò hui quang"),
        entity_type="reservoir",
    ),
    EntityEntry(
        entity_id="ENT_TRAM_SON_TAY",
        official_name="Trạm Sơn Tây",
        no_diacritics="tram son tay",
        aliases=("son tay", "tram son tay", "tram thuy van son tay"),
        entity_type="hydrological_station",
    ),
    # Ma River (QĐ 214/QĐ-TTg)
    EntityEntry(
        entity_id="ENT_HO_HUA_NA",
        official_name="Hồ Hủa Na",
        no_diacritics="ho hua na",
        aliases=("hua na", "ho hua na", "thuy dien hua na"),
        entity_type="reservoir",
    ),
    EntityEntry(
        entity_id="ENT_HO_DONG_VAN",
        official_name="Hồ Đồng Văn",
        no_diacritics="ho dong van",
        aliases=("dong van", "ho dong van", "dong vn", "dông vn", "thuy dien dong van"),
        entity_type="reservoir",
    ),
    EntityEntry(
        entity_id="ENT_HO_CUA_DAT",
        official_name="Hồ Cửa Đạt",
        no_diacritics="ho cua dat",
        aliases=("cua dat", "ho cua dat", "cura dat", "ho chua cua dat"),
        entity_type="reservoir",
    ),
    EntityEntry(
        entity_id="ENT_HO_XUAN_MINH",
        official_name="Hồ Xuân Minh",
        no_diacritics="ho xuan minh",
        aliases=("xuan minh", "ho xuan minh", "thuy dien xuan minh"),
        entity_type="reservoir",
    ),
    EntityEntry(
        entity_id="ENT_HO_TRUNG_SON",
        official_name="Hồ Trung Sơn",
        no_diacritics="ho trung son",
        aliases=("trung son", "ho trung son", "thuy dien trung son"),
        entity_type="reservoir",
    ),
    EntityEntry(
        entity_id="ENT_HO_THANH_SON",
        official_name="Hồ Thành Sơn",
        no_diacritics="ho thanh son",
        aliases=("thanh son", "ho thanh son", "thuy dien thanh son"),
        entity_type="reservoir",
    ),
    EntityEntry(
        entity_id="ENT_HO_HOI_XUAN",
        official_name="Hồ Hồi Xuân",
        no_diacritics="ho hoi xuan",
        aliases=("hoi xuan", "ho hoi xuan", "hi xuan", "thuy dien hoi xuan"),
        entity_type="reservoir",
    ),
    EntityEntry(
        entity_id="ENT_HO_BA_THUOC_1",
        official_name="Hồ Bá Thước 1",
        no_diacritics="ho ba thuoc 1",
        aliases=("ba thuoc 1", "ho ba thuoc 1", "thuy dien ba thuoc 1"),
        entity_type="reservoir",
    ),
    EntityEntry(
        entity_id="ENT_HO_BA_THUOC_2",
        official_name="Hồ Bá Thước 2",
        no_diacritics="ho ba thuoc 2",
        aliases=("ba thuoc 2", "ho ba thuoc 2", "thuy dien ba thuoc 2"),
        entity_type="reservoir",
    ),
    EntityEntry(
        entity_id="ENT_HO_CAM_THUY_1",
        official_name="Hồ Cẩm Thủy 1",
        no_diacritics="ho cam thuy 1",
        aliases=("cam thuy 1", "ho cam thuy 1", "cm thuy 1", "thuy dien cam thuy 1"),
        entity_type="reservoir",
    ),
    EntityEntry(
        entity_id="ENT_DAP_BAI_THUONG",
        official_name="Đập Bái Thượng",
        no_diacritics="dap bai thuong",
        aliases=("bai thuong", "dap bai thuong", "dp bai thuong"),
        entity_type="dam",
    ),
    # Other notable stations/reservoirs in corpus
    EntityEntry(
        entity_id="ENT_HO_DAU_TIENG",
        official_name="Hồ Dầu Tiếng",
        no_diacritics="ho dau tieng",
        aliases=("dau tieng", "ho dau tieng"),
        entity_type="reservoir",
    ),
    EntityEntry(
        entity_id="ENT_HO_NUI_COC",
        official_name="Hồ Núi Cốc",
        no_diacritics="ho nui coc",
        aliases=("nui coc", "ho nui coc"),
        entity_type="reservoir",
    ),
    EntityEntry(
        entity_id="ENT_HO_DAI_LAI",
        official_name="Hồ Đại Lải",
        no_diacritics="ho dai lai",
        aliases=("dai lai", "ho dai lai"),
        entity_type="reservoir",
    ),
    EntityEntry(
        entity_id="ENT_TRAM_XUAN_KHANH",
        official_name="Trạm Xuân Khánh",
        no_diacritics="tram xuan khanh",
        aliases=("xuan khanh", "tram xuan khanh"),
        entity_type="hydrological_station",
    ),
    EntityEntry(
        entity_id="ENT_TRAM_LY_NHAN",
        official_name="Trạm Lý Nhân",
        no_diacritics="tram ly nhan",
        aliases=("ly nhan", "tram ly nhan"),
        entity_type="hydrological_station",
    ),
)


class EntityRegistry:
    """Canonical entity registry with alias resolution and ambiguity detection."""

    def __init__(self, entries: Sequence[EntityEntry] = _DEFAULT_ENTITIES) -> None:
        self._by_id: dict[str, EntityEntry] = {}
        self._alias_index: dict[str, list[EntityEntry]] = {}
        for entry in entries:
            self.register(entry)

    def register(self, entry: EntityEntry) -> None:
        self._by_id[entry.entity_id] = entry
        keys = {
            fold_vietnamese_ocr(entry.official_name),
            fold_vietnamese_ocr(entry.no_diacritics),
            *(fold_vietnamese_ocr(a) for a in entry.aliases),
        }
        for key in keys:
            if not key:
                continue
            bucket = self._alias_index.setdefault(key, [])
            if entry not in bucket:
                bucket.append(entry)

    def get(self, entity_id: str) -> EntityEntry | None:
        return self._by_id.get(entity_id)

    def all_entries(self) -> list[EntityEntry]:
        return list(self._by_id.values())

    def resolve_candidates(self, raw_query: str) -> list[EntityEntry]:
        """Return matching canonical entities for a query string (exact first, then partial)."""
        q = fold_vietnamese_ocr(raw_query)
        if not q:
            return []
        if raw_query in self._by_id:
            return [self._by_id[raw_query]]
        # 1. Exact alias hit
        if q in self._alias_index:
            return list(self._alias_index[q])
        # 2. Strip leading generic prefix ("ho ", "tram ", "dap ") and retry exact
        stripped = re.sub(r"^(?:ho chua|ho|tram thuy van|tram|dap|thuy dien)\s+", "", q).strip()
        if stripped and stripped in self._alias_index:
            return list(self._alias_index[stripped])
        # 3. Substring / token-boundary match to detect ambiguity (e.g. "Bá Thước" -> Bá Thước 1 & 2)
        matches: list[EntityEntry] = []
        pattern = re.compile(rf"(?:^|\b){re.escape(q)}(?:$|\b)")
        for entry in self._by_id.values():
            if pattern.search(entry.no_diacritics) or any(
                pattern.search(fold_vietnamese_ocr(a)) for a in entry.aliases
            ):
                matches.append(entry)
        return matches

    def is_ambiguous(self, raw_query: str) -> bool:
        return len(self.resolve_candidates(raw_query)) > 1

    def canonicalize_or_create(self, raw_name: str) -> EntityEntry:
        """Resolve to an existing canonical entity if unambiguous, else synthesize a clean entry."""
        candidates = self.resolve_candidates(raw_name)
        if len(candidates) == 1:
            return candidates[0]

        cleaned = re.sub(r"\s+", " ", str(raw_name or "")).strip(" :.;,")
        if re.match(r"^[Hh][òoồ]\s+", cleaned):
            cleaned = re.sub(r"^[Hh][òoồ]\s+", "Hồ ", cleaned)
        folded = fold_vietnamese_ocr(cleaned)

        # Infer entity type
        if folded.startswith("ho ") or "ho chua" in folded:
            etype = "reservoir"
        elif folded.startswith("tram "):
            etype = "hydrological_station"
        elif folded.startswith("dap "):
            etype = "dam"
        elif folded.startswith("song "):
            etype = "river"
        else:
            etype = "province_station"

        eid = f"ENT_{_slugify(cleaned).upper()}"
        return EntityEntry(
            entity_id=eid,
            official_name=cleaned or "Unknown",
            no_diacritics=folded,
            aliases=(folded,) if folded else (),
            entity_type=etype,
        )


# ---------------------------------------------------------------------------
# Attribute Normalizer
# ---------------------------------------------------------------------------

class AttributeNormalizer:
    """Strictly canonicalize hydrological/irrigation attributes without conflating siblings."""

    # Ordered from most specific to most general so siblings never collide
    _RULES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
        # Flood peak vs 20-day flood volume (STRICT SEPARATION)
        ("qmax", "Lưu lượng đỉnh lũ Qmax", ("qmax", "q max", "luu luong dinh lu", "dinh lu")),
        ("tong_luong_lu_w20", "Tổng lượng lũ 20 ngày W20", ("w20", "w 20", "tong luong lu 20", "tong luong lu")),
        # Water levels (STRICT SEPARATION)
        ("muc_nuoc_chet_phat_dien", "Mực nước chết phát điện", ("muc nuoc chet phat dien", "chet phat dien")),
        ("muc_nuoc_chet", "Mực nước chết", ("muc nuoc chet", "mnc")),
        ("muc_nuoc_dang_binh_thuong", "Mực nước dâng bình thường", ("muc nuoc dang binh thuong", "mndbt", "dang binh thuong")),
        ("muc_nuoc_lon_nhat_thiet_ke", "Mực nước lớn nhất thiết kế", ("thiet ke", "mnlntk", "lu thiet ke")),
        ("muc_nuoc_lon_nhat_kiem_tra", "Mực nước lớn nhất kiểm tra", ("kiem tra", "mnlnkt", "lu kiem tra")),
        ("muc_nuoc_cao_nhat_truoc_lu", "Mực nước cao nhất trước lũ", ("cao nhat truoc lu", "truoc lu")),
        ("muc_nuoc_bao_dong_3", "Mực nước báo động III", ("bao dong iii", "bao dong 3", "bd iii", "bd 3")),
        ("muc_nuoc_bao_dong_2", "Mực nước báo động II", ("bao dong ii", "bao dong 2", "bd ii", "bd 2")),
        ("muc_nuoc_bao_dong_1", "Mực nước báo động I", ("bao dong i", "bao dong 1", "bd i", "bd 1")),
        ("muc_nuoc_lu", "Mực nước lũ", ("muc nuoc lu",)),
        # Reservoir capacities (STRICT SEPARATION)
        ("dung_tich_toan_bo", "Dung tích toàn bộ", ("dung tich toan bo", "wtoan bo", "dung tich toan b")),
        ("dung_tich_huu_ich", "Dung tích hữu ích", ("dung tich huu ich", "dung tich hu ich", "whuu ich")),
        ("dung_tich_chet", "Dung tích chết", ("dung tich chet", "wchet")),
        # Inflow vs Outflow (STRICT SEPARATION)
        ("luu_luong_vao", "Lưu lượng vào hồ", ("luu luong vao", "luu luong den ho", "q vao", "q den")),
        ("luu_luong_xa", "Lưu lượng xả", ("luu luong xa", "tong luu luong xa", "q xa")),
        # Rainfall, salinity, generic water level
        ("luong_mua", "Lượng mưa", ("luong mua", "tong luong mua")),
        ("do_man", "Độ mặn", ("do man", "man lon nhat", "xam nhap man")),
        ("muc_nuoc", "Mực nước", ("muc nuoc", "cao trinh muc nuoc")),
    )

    _CANONICAL_BY_ID: dict[str, str] = {aid: aname for aid, aname, _ in _RULES}

    @classmethod
    def normalize(cls, raw_attribute: str) -> tuple[str, str]:
        """Return ``(attribute_id, attribute_name)``."""
        raw = str(raw_attribute or "").strip()
        if raw in cls._CANONICAL_BY_ID:
            return raw, cls._CANONICAL_BY_ID[raw]

        f = fold_vietnamese_ocr(raw)
        # Direct ID match
        f_slug = _slugify(f)
        if f_slug in cls._CANONICAL_BY_ID:
            return f_slug, cls._CANONICAL_BY_ID[f_slug]

        # Special guard: distinguish water-level rules from capacity rules
        is_capacity = "dung tich" in f or "dung ti" in f
        is_water = any(tok in f for tok in ("muc nuoc", "nuoc", "cao trinh", "mnc", "mndbt", "bd "))

        for aid, aname, keywords in cls._RULES:
            if aid.startswith("dung_tich_") and not is_capacity:
                continue
            if aid.startswith("muc_nuoc_") and is_capacity:
                continue
            # Check keywords
            for kw in keywords:
                if kw in f:
                    # Extra guard for short keywords like "bd i" not matching "bd ii" or "bd iii"
                    if kw in {"bao dong i", "bd i"} and ("ii" in f or "2" in f or "3" in f):
                        continue
                    if kw in {"bao dong ii", "bd ii"} and ("iii" in f or "3" in f):
                        continue
                    if kw in {"thiet ke", "kiem tra"} and not is_water and "lu " not in f:
                        continue
                    return aid, aname

        return f_slug, raw or "Unknown"


# ---------------------------------------------------------------------------
# 25-field StructuredKnowledgeRecord & Validator
# ---------------------------------------------------------------------------

@dataclass
class StructuredKnowledgeRecord:
    record_id: str
    entity_id: str
    entity_name: str
    entity_type: str
    attribute_id: str
    attribute_name: str
    raw_value: str
    normalized_value: float | None
    raw_unit: str
    normalized_unit: str
    conditions: dict[str, Any]
    time_scope: str | None
    effective_date: str | None
    document_id: str
    document_version: str
    page_number: int
    section_id: str
    table_id: str
    row_id: str
    column_id: str
    canonical_evidence_id: str
    source_bbox: list[float] | None
    extraction_method: str
    extraction_confidence: float
    validation_status: str

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        # Ensure exact 25-field order
        return {k: d[k] for k in SCHEMA_FIELDS}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "StructuredKnowledgeRecord":
        conds = data.get("conditions")
        if isinstance(conds, str):
            conds = json.loads(conds) if conds.strip() else {}
        bbox = data.get("source_bbox")
        if isinstance(bbox, str):
            bbox = json.loads(bbox) if bbox.strip() else None
        return cls(
            record_id=str(data["record_id"]),
            entity_id=str(data["entity_id"]),
            entity_name=str(data["entity_name"]),
            entity_type=str(data["entity_type"]),
            attribute_id=str(data["attribute_id"]),
            attribute_name=str(data["attribute_name"]),
            raw_value=str(data["raw_value"]),
            normalized_value=(
                float(data["normalized_value"])
                if data.get("normalized_value") is not None
                else None
            ),
            raw_unit=str(data.get("raw_unit") or ""),
            normalized_unit=str(data.get("normalized_unit") or ""),
            conditions=conds or {},
            time_scope=data.get("time_scope"),
            effective_date=data.get("effective_date"),
            document_id=str(data["document_id"]),
            document_version=str(data.get("document_version") or "v5"),
            page_number=int(data.get("page_number") or 0),
            section_id=str(data.get("section_id") or ""),
            table_id=str(data.get("table_id") or ""),
            row_id=str(data.get("row_id") or ""),
            column_id=str(data.get("column_id") or ""),
            canonical_evidence_id=str(data.get("canonical_evidence_id") or ""),
            source_bbox=bbox,
            extraction_method=str(data.get("extraction_method") or ""),
            extraction_confidence=float(data.get("extraction_confidence") or 0.0),
            validation_status=str(data.get("validation_status") or "UNVERIFIED"),
        )


_NON_NEGATIVE_ATTRS = frozenset(
    {
        "qmax",
        "tong_luong_lu_w20",
        "dung_tich_toan_bo",
        "dung_tich_huu_ich",
        "dung_tich_chet",
        "luu_luong_vao",
        "luu_luong_xa",
        "luong_mua",
        "do_man",
    }
)


def validate_record(rec: StructuredKnowledgeRecord) -> tuple[str, list[str]]:
    """Validate one StructuredKnowledgeRecord and return ``(status, reasons)``."""
    reasons: list[str] = []

    if rec.validation_status == "CONFLICTED":
        return "CONFLICTED", ["marked_conflicted"]

    # Provenance completeness
    if not rec.document_id or rec.page_number <= 0 or not rec.canonical_evidence_id:
        reasons.append("missing_provenance")
        return "UNVERIFIED", reasons

    # Value parseability & physical sanity
    if rec.normalized_value is None:
        reasons.append("non_numeric_value")
        return "NEEDS_REVIEW", reasons

    if rec.attribute_id in _NON_NEGATIVE_ATTRS and rec.normalized_value < 0:
        reasons.append("negative_value_for_non_negative_attribute")
        return "NEEDS_REVIEW", reasons

    if rec.attribute_id == "qmax" and rec.normalized_unit == "m³/s" and rec.normalized_value < 10:
        reasons.append("implausibly_small_qmax_possible_thousands_dot_error")
        return "NEEDS_REVIEW", reasons

    if rec.attribute_id == "tong_luong_lu_w20" and rec.normalized_unit == "tỷ m³" and rec.normalized_value > 500:
        reasons.append("implausibly_large_w20")
        return "NEEDS_REVIEW", reasons

    if not rec.entity_id or rec.entity_id == "ENT_UNKNOWN":
        reasons.append("unknown_entity")
        return "NEEDS_REVIEW", reasons

    if rec.extraction_confidence < 0.65:
        reasons.append("low_extraction_confidence")
        return "UNVERIFIED", reasons

    # Classify between SOURCE_VERIFIED and STRUCTURE_VALIDATED
    if (
        rec.extraction_method in {"v5_canonical_table_cell", "v5_frequency_block_reconstructor"}
        and rec.extraction_confidence >= 0.90
    ):
        return "SOURCE_VERIFIED", ["canonical_source_verified"]

    if rec.extraction_method in {
        "v5_layout_flood_table_reconstructor",
        "v5_spec_list_reconstructor",
    }:
        if rec.extraction_confidence >= 0.92 and rec.normalized_unit:
            return "SOURCE_VERIFIED", ["layout_reconstructed_high_conf"]
        return "STRUCTURE_VALIDATED", ["layout_structure_validated"]

    return "STRUCTURE_VALIDATED", ["validated"]


def detect_and_mark_conflicts(
    records: list[StructuredKnowledgeRecord],
    *,
    rel_tol: float = 1e-4,
) -> int:
    """Detect conflicting normalized values within the same exact scope & document."""
    buckets: dict[tuple[str, str, str, str, str], list[StructuredKnowledgeRecord]] = {}
    for rec in records:
        if rec.normalized_value is None:
            continue
        cond_key = json.dumps(rec.conditions, sort_keys=True, ensure_ascii=False)
        key = (
            rec.document_id,
            rec.entity_id,
            rec.attribute_id,
            cond_key,
            str(rec.time_scope or ""),
        )
        buckets.setdefault(key, []).append(rec)

    conflict_count = 0
    for group in buckets.values():
        if len(group) <= 1:
            continue
        vals = [r.normalized_value for r in group if r.normalized_value is not None]
        if not vals:
            continue
        vmin, vmax = min(vals), max(vals)
        if abs(vmax - vmin) > max(1e-6, rel_tol * max(abs(vmin), abs(vmax))):
            for r in group:
                r.validation_status = "CONFLICTED"
                conflict_count += 1
    return conflict_count


def make_record_id(
    document_id: str,
    page_number: int,
    table_id: str,
    row_id: str,
    column_id: str,
    entity_id: str,
    attribute_id: str,
) -> str:
    payload = f"{document_id}|{page_number}|{table_id}|{row_id}|{column_id}|{entity_id}|{attribute_id}"
    digest = hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]
    return f"KVR5_{digest}"


def build_knowledge_record_from_cell(
    cell: ExtractedCell,
    *,
    entity_registry: EntityRegistry,
    doc_meta: dict[str, Any] | None = None,
) -> StructuredKnowledgeRecord:
    """Convert an ExtractedCell into a validated 25-field StructuredKnowledgeRecord."""
    ent = entity_registry.canonicalize_or_create(cell.entity_raw)
    attr_id, attr_name = AttributeNormalizer.normalize(cell.attribute_raw)
    norm_unit = cell.normalized_unit or normalize_unit_string(cell.raw_unit)
    meta = doc_meta or {}
    effective_date = meta.get("effective_date") or meta.get("publication_date") or None
    doc_version = str(meta.get("version_status") or "v5")

    rec_id = make_record_id(
        cell.document_id,
        cell.page_number,
        cell.table_id,
        cell.row_id,
        cell.column_id,
        ent.entity_id,
        attr_id,
    )
    rec = StructuredKnowledgeRecord(
        record_id=rec_id,
        entity_id=ent.entity_id,
        entity_name=ent.official_name,
        entity_type=ent.entity_type,
        attribute_id=attr_id,
        attribute_name=attr_name,
        raw_value=cell.raw_value,
        normalized_value=cell.normalized_value,
        raw_unit=cell.raw_unit,
        normalized_unit=norm_unit,
        conditions=dict(cell.conditions),
        time_scope=cell.time_scope,
        effective_date=str(effective_date) if effective_date else None,
        document_id=cell.document_id,
        document_version=doc_version,
        page_number=cell.page_number,
        section_id=cell.section_id,
        table_id=cell.table_id,
        row_id=cell.row_id,
        column_id=cell.column_id,
        canonical_evidence_id=cell.canonical_evidence_id,
        source_bbox=cell.source_bbox,
        extraction_method=cell.extraction_method,
        extraction_confidence=cell.extraction_confidence,
        validation_status="UNVERIFIED" if not cell.structure_valid else "STRUCTURE_VALIDATED",
    )
    if not cell.structure_valid:
        rec.validation_status = "NEEDS_REVIEW"
    else:
        status, _ = validate_record(rec)
        rec.validation_status = status
    return rec


# ---------------------------------------------------------------------------
# StructuredKnowledgeStore (JSONL + SQLite)
# ---------------------------------------------------------------------------

@dataclass
class LookupResult:
    status: str  # "RESOLVED" | "CONFLICTED" | "AMBIGUOUS_ENTITY" | "NO_MATCH"
    records: list[StructuredKnowledgeRecord] = field(default_factory=list)
    entity_candidates: list[str] = field(default_factory=list)
    has_conflict: bool = False
    conflict_details: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "records": [r.to_dict() for r in self.records],
            "entity_candidates": self.entity_candidates,
            "has_conflict": self.has_conflict,
            "conflict_details": self.conflict_details,
        }


_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS structured_records (
    record_id TEXT PRIMARY KEY,
    entity_id TEXT NOT NULL,
    entity_name TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    attribute_id TEXT NOT NULL,
    attribute_name TEXT NOT NULL,
    raw_value TEXT NOT NULL,
    normalized_value REAL,
    raw_unit TEXT,
    normalized_unit TEXT,
    conditions TEXT,
    time_scope TEXT,
    effective_date TEXT,
    document_id TEXT NOT NULL,
    document_version TEXT,
    page_number INTEGER NOT NULL,
    section_id TEXT,
    table_id TEXT,
    row_id TEXT,
    column_id TEXT,
    canonical_evidence_id TEXT,
    source_bbox TEXT,
    extraction_method TEXT,
    extraction_confidence REAL,
    validation_status TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sr_ent_attr ON structured_records (entity_id, attribute_id);
CREATE INDEX IF NOT EXISTS idx_sr_doc ON structured_records (document_id);
CREATE INDEX IF NOT EXISTS idx_sr_status ON structured_records (validation_status);
"""


def _condition_matches(
    rec_conditions: dict[str, Any],
    rec_time_scope: str | None,
    query_conditions: dict[str, Any] | str | None,
) -> bool:
    if not query_conditions:
        return True

    rec_blob = fold_vietnamese_ocr(
        json.dumps(rec_conditions, ensure_ascii=False) + " " + str(rec_time_scope or "")
    )

    if isinstance(query_conditions, str):
        q_folded = fold_vietnamese_ocr(query_conditions)
        return q_folded in rec_blob

    for k, v in query_conditions.items():
        if v is None or v == "":
            continue
        k_norm = fold_vietnamese_ocr(k)
        v_norm = fold_vietnamese_ocr(str(v))
        if k in rec_conditions:
            if fold_vietnamese_ocr(str(rec_conditions[k])) == v_norm:
                continue
            if v_norm in fold_vietnamese_ocr(str(rec_conditions[k])):
                continue
            return False
        # Flexible alias matching for flood_year / return_period_years / frequency
        if k_norm in {"flood_year", "flood_pattern"}:
            fy = str(rec_conditions.get("flood_year") or "")
            fp = fold_vietnamese_ocr(str(rec_conditions.get("flood_pattern") or ""))
            if v_norm != fy and v_norm not in fp:
                return False
        elif k_norm in {"return_period", "return_period_years"}:
            rpy = str(rec_conditions.get("return_period_years") or "")
            rp = fold_vietnamese_ocr(str(rec_conditions.get("return_period") or ""))
            if v_norm != rpy and v_norm not in rp:
                return False
        else:
            if v_norm not in rec_blob:
                return False
    return True


class StructuredKnowledgeStore:
    """JSONL + SQLite backed store for Corpus V5 structured knowledge records."""

    def __init__(
        self,
        *,
        jsonl_path: str | Path = "data/corpus_v5/structured_records_v5.jsonl",
        sqlite_path: str | Path = "data/corpus_v5/knowledge_store_v5.sqlite",
        entity_registry: EntityRegistry | None = None,
    ) -> None:
        self.jsonl_path = Path(jsonl_path)
        self.sqlite_path = Path(sqlite_path)
        self.entity_registry = entity_registry or EntityRegistry()

    def save_all(self, records: Sequence[StructuredKnowledgeRecord]) -> dict[str, int]:
        """Write all records atomically to JSONL and SQLite."""
        self.jsonl_path.parent.mkdir(parents=True, exist_ok=True)
        self.sqlite_path.parent.mkdir(parents=True, exist_ok=True)

        # Deduplicate by record_id while preserving order
        deduped: dict[str, StructuredKnowledgeRecord] = {}
        for r in records:
            deduped[r.record_id] = r
        final_records = list(deduped.values())

        # 1. Write JSONL
        with self.jsonl_path.open("w", encoding="utf-8") as fh:
            for rec in final_records:
                fh.write(json.dumps(rec.to_dict(), ensure_ascii=False) + "\n")

        # 2. Write SQLite
        if self.sqlite_path.exists():
            self.sqlite_path.unlink()
        conn = sqlite3.connect(str(self.sqlite_path))
        try:
            conn.executescript(_CREATE_TABLE_SQL)
            placeholders = ", ".join("?" for _ in SCHEMA_FIELDS)
            col_list = ", ".join(SCHEMA_FIELDS)
            insert_sql = f"INSERT OR REPLACE INTO structured_records ({col_list}) VALUES ({placeholders})"
            rows = []
            for rec in final_records:
                d = rec.to_dict()
                row = []
                for f in SCHEMA_FIELDS:
                    val = d[f]
                    if f in {"conditions", "source_bbox"}:
                        val = json.dumps(val, ensure_ascii=False) if val is not None else None
                    row.append(val)
                rows.append(tuple(row))
            conn.executemany(insert_sql, rows)
            conn.commit()
        finally:
            conn.close()

        return {"total_saved": len(final_records)}

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.sqlite_path))
        conn.row_factory = sqlite3.Row
        return conn

    def count(self) -> int:
        if not self.sqlite_path.exists():
            return 0
        with self._connect() as conn:
            cur = conn.execute("SELECT COUNT(*) FROM structured_records")
            return int(cur.fetchone()[0])

    def stats(self) -> dict[str, Any]:
        if not self.sqlite_path.exists():
            return {"total": 0}
        with self._connect() as conn:
            total = int(conn.execute("SELECT COUNT(*) FROM structured_records").fetchone()[0])
            by_status = dict(
                conn.execute(
                    "SELECT validation_status, COUNT(*) FROM structured_records GROUP BY validation_status"
                ).fetchall()
            )
            by_method = dict(
                conn.execute(
                    "SELECT extraction_method, COUNT(*) FROM structured_records GROUP BY extraction_method"
                ).fetchall()
            )
            by_attr = dict(
                conn.execute(
                    "SELECT attribute_id, COUNT(*) FROM structured_records GROUP BY attribute_id ORDER BY COUNT(*) DESC LIMIT 20"
                ).fetchall()
            )
            return {
                "total": total,
                "by_validation_status": by_status,
                "by_extraction_method": by_method,
                "top_attributes": by_attr,
            }

    def lookup(
        self,
        entity: str,
        attribute: str,
        *,
        conditions: dict[str, Any] | str | None = None,
        allowed_doc_ids: Iterable[str] | None = None,
        include_unverified: bool = False,
    ) -> LookupResult:
        """Look up validated records for ``(entity, attribute, conditions)``.

        Fail-closed behavior:
        - If ``entity`` is ambiguous (matches multiple registered entities),
          returns ``LookupResult(status="AMBIGUOUS_ENTITY", ...)``.
        - If matching records have conflicting ``normalized_value``s, returns
          ``LookupResult(status="CONFLICTED", has_conflict=True, ...)`` instead
          of silently returning the first record.
        """
        if not self.sqlite_path.exists():
            return LookupResult(status="NO_MATCH")

        # 1. Resolve entity with ambiguity check
        candidates = self.entity_registry.resolve_candidates(entity)
        if len(candidates) > 1:
            return LookupResult(
                status="AMBIGUOUS_ENTITY",
                entity_candidates=[c.official_name for c in candidates],
            )
        if len(candidates) == 1:
            target_entity_id = candidates[0].entity_id
        else:
            target_entity_id = f"ENT_{_slugify(entity).upper()}"

        # 2. Normalize attribute
        target_attr_id, _ = AttributeNormalizer.normalize(attribute)

        # 3. Query SQLite
        sql = "SELECT * FROM structured_records WHERE entity_id = ? AND attribute_id = ?"
        params: list[Any] = [target_entity_id, target_attr_id]

        if not include_unverified:
            sql += " AND validation_status IN ('SOURCE_VERIFIED', 'STRUCTURE_VALIDATED', 'CONFLICTED')"

        allowed_list = list(allowed_doc_ids) if allowed_doc_ids is not None else None
        if allowed_list is not None:
            if not allowed_list:
                return LookupResult(status="NO_MATCH")
            placeholders = ", ".join("?" for _ in allowed_list)
            sql += f" AND document_id IN ({placeholders})"
            params.extend(allowed_list)

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()

        matched: list[StructuredKnowledgeRecord] = []
        for row in rows:
            rec = StructuredKnowledgeRecord.from_dict(dict(row))
            if _condition_matches(rec.conditions, rec.time_scope, conditions):
                matched.append(rec)

        if not matched:
            return LookupResult(status="NO_MATCH")

        # 4. Conflict detection across matched records
        distinct_vals = {
            round(r.normalized_value, 4)
            for r in matched
            if r.normalized_value is not None
        }
        if any(r.validation_status == "CONFLICTED" for r in matched) or len(distinct_vals) > 1:
            return LookupResult(
                status="CONFLICTED",
                records=matched,
                has_conflict=True,
                conflict_details=(
                    f"Conflicting values for ({target_entity_id}, {target_attr_id}): "
                    f"{sorted(distinct_vals)}"
                ),
            )

        return LookupResult(status="RESOLVED", records=matched)
