#!/usr/bin/env python3
"""
VietIRR-RAG Corpus V5 — Agent A: OCR & Document Intelligence Profiler.

Profiles all 93 PDFs and 2,578 pages in `outputs/V4_EXPERIMENT/index/pages_v4.jsonl`,
cross-referencing `outputs/V4_EXPERIMENT/index/evidence_units_v4.jsonl`,
`data/v4_corpus/metadata/v4_corpus_manifest.jsonl`, and (when available) legacy
extraction metadata in `data/pages.jsonl` and `data/v4_corpus/parsed/*.json`.

Generates:
    productization_outputs/CORPUS_V5_DOCUMENT_INTELLIGENCE/page_quality_manifest.csv
"""

from __future__ import annotations

import argparse
import collections
import csv
import glob
import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

# ---------------------------------------------------------------------------
# Constants & linguistic / OCR corruption patterns
# ---------------------------------------------------------------------------

VALID_PAGE_CLASSES = (
    "NATIVE_TEXT_GOOD",
    "NATIVE_TEXT_CORRUPTED",
    "SCANNED_TEXT",
    "MIXED_TEXT_IMAGE",
    "SIMPLE_TABLE",
    "COMPLEX_TABLE",
    "MULTIPAGE_TABLE",
    "LOW_QUALITY_SCAN",
    "REVIEW_REQUIRED",
)

# Characters that indicate foreign/stray diacritics, legacy VNI/TCVN3 font encoding
# corruption, or Mojibake (after NFC normalization).
CORRUPT_CHAR_SET: Set[str] = set(
    "ūçåěąöōęÜüä¢ðγπβρδςƣ‡šžīēāŠŽÅÖÄÇØøßñÑÿŸª¬¸Ææ"
    "\ufffd"
)

# Valid SIWRP / Wingdings trend arrows and bullets that are NOT OCR noise
BENIGN_PUA_CHARS: Set[str] = {"\uf0e9", "\uf0ea", "\uf020", "\uf0b7", "\uf0a7"}

# Unambiguously OCR-corrupted Vietnamese tokens (lowercase, stripped of edge punct).
# Carefully curated to avoid false positives on valid Vietnamese words.
CORRUPT_VN_TOKENS: Set[str] = {
    "lū", "iū", "fū",
    "nuóc", "nuốc",
    "triçu", "triu",
    "duçc", "dugc", "duęc", "duoc",
    "lplai",
    "dièu", "diêu",
    "quyét",
    "tuóng", "tuöng",
    "cùa",
    "vói",
    "tuyt", "tuyêt",
    "dói",
    "luu", "luru", "vyc", "vęc", "vuc",
    "vuqt", "vuçt", "vuot",
    "kiém", "kiêm",
    "chét",
    "thuòng", "thuçng", "thuong",
    "thùy",
    "dàm",
    "hoãc", "hoăc",
    "mçi", "mąi", "mąe", "myc", "mye", "mue",
    "vic", "hiu", "hiçu",
    "nhur",
    "nghip",
    "truöng", "truòng", "truong",
    "dén", "dè", "dé",
    "sù",
    "dâp",
    "câm",
    "hùa",
    "chju", "nhim",
    "din",
    "binh",
    "dinh",
    "cng", "hqi", "nghía", "vit",
    "khon", "ngy", "ngayr",
    "churong", "dug", "tugek",
    "tuchnh", "dein",
    "dåm", "dåo",
    "thyc", "thuc",
    "quån",
    "hąp",
    "bði",
    "thōi",
}

# Corrupted multi-word bigrams (lowercase) that strongly signal Vietnamese OCR errors
CORRUPT_VN_BIGRAMS: List[re.Pattern[str]] = [
    re.compile(r"\b(?:mc|myc|muc|mue|mye|mąe|mμe)\s+nu[oóô]c\b", re.I),
    re.compile(r"\blp\s+lai\b", re.I),
    re.compile(r"\bdc\s+lp\b", re.I),
    re.compile(r"\bcn\s+cú\b", re.I),
    re.compile(r"\bquy[eé]t\s+dinh\b", re.I),
    re.compile(r"\bvân\s+hành\b", re.I),
    re.compile(r"\bh[oòô]\s+chúa\b", re.I),
    re.compile(r"\bch[ií]nh\s+phù\b", re.I),
    re.compile(r"\bthù\s+tu[oóö]ng\b", re.I),
    re.compile(r"\bth[uùú]y\s+din\b", re.I),
    re.compile(r"\b(?:dàm|dm|dåm)\s+(?:bào|bão|báo|bo)\b", re.I),
    re.compile(r"\bluu\s+(?:vuc|vyc|vęc|vue|yye)\b", re.I),
    re.compile(r"\bbinh\s+thu[oò]ng\b", re.I),
    re.compile(r"\bhi[uçu]\s+luc\b", re.I),
    re.compile(r"\bch[oó]ng\s+(?:lū|fū|iū|thiên)\b", re.I),
    re.compile(r"\bmùa\s+(?:lū|iū|fū)\b", re.I),
    re.compile(r"\btr[âa]n\s+(?:lū|iū|fū)\b", re.I),
    re.compile(r"\b\d+\s+nm\b", re.I),
    re.compile(r"\bnm\s+(?:19|20)\d{2}\b", re.I),
]

# Legitimate consonant-only lowercase/mixed acronyms & units (NOT OCR errors)
CONSONANT_ALLOWLIST: Set[str] = {
    "mm", "cm", "km", "dm", "mg", "kg", "ml", "kv", "kw", "mw", "gw", "hz",
    "m", "s", "g", "l", "t", "h", "d", "v", "w", "q", "z", "f", "p", "n", "k",
    "tt", "tp", "tx", "ql", "tl", "đt", "dt", "bt", "ct", "ht", "kt", "mt",
    "nt", "pt", "st", "tv", "vn", "cp", "nd", "nđ", "qđ", "qd", "tb", "cv",
    "bc", "bnn", "cttl", "tctt", "ttg", "ubnd", "vpcp", "vgp", "btc", "btcn",
    "pcn", "tgd", "tgđ", "tnhh", "mtv", "tcvn", "qcvn", "wqi", "gdp", "pdf",
    "vnd", "vnđ", "usd", "www", "http", "https", "ftp", "xml", "csv", "json",
    "st", "tr", "ch", "ph", "th", "nh", "ng", "kh", "gh", "tr", "br", "cr",
    "mnc", "mndbt", "mnlkt", "mnltk", "mnl", "mn", "qđ", "tt", "g1", "vb1",
    "dd", "đd", "nn", "cn", "nc", "ks", "ts", "ths", "pgs", "gs", "hv", "dv",
}

VOWEL_RE = re.compile(
    r"[aeiouyàáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵ]",
    re.I,
)
WORD_TOKEN_RE = re.compile(r"\S+")
NUMERIC_TOKEN_RE = re.compile(r"\d")
DECIMAL_OR_FMT_NUM_RE = re.compile(r"\d+[.,]\d+")
UNIT_OR_TECH_MARKER_RE = re.compile(
    r"(?:m[³3]/s|m/s|m[³3]|km[²2]|mm|cm|km|ha|tri[ệeç]u|triu|t[ỷy]|mg/l|g/l|"
    r"°c|℃|mw|kw|kwh|mwh|%|‰|±|≤|≥|→|->|\bm\b|năm|\bnm\b|ngày|giờ|tháng|[:;/\-])",
    re.I,
)
BARE_PAGE_NUM_RE = re.compile(r"^(?:trang\s*)?\d{1,3}(?:\s*\|\s*\d{1,3})?$", re.I)
GLUED_OCR_TOKEN_RE = re.compile(r"^[a-zà-ỹ]{3,}\d+_|^[a-zà-ỹ]+[0-9][a-zà-ỹ]+_[a-zà-ỹ]*", re.I)

# Figure / map / chart / mixed-media indicators
IMAGE_CAPTION_RE = re.compile(
    r"\b(?:hình\s+\d+|bản\s+đồ|biểu\s+đồ|sơ\s+đồ|mạng\s+lưới\s+trạm|"
    r"quan\s+h[ệe]?\s*f?\s*,?\s*w\s*=\s*f\s*\(\s*z\s*\)|"
    r"ảnh\s+vệ\s+tinh|đường\s+đặc\s+tính|mặt\s+cắt)\b",
    re.I,
)

# Table indicators
TABLE_HEADER_RE = re.compile(
    r"(?:\bbảng\s+\d+|\bphụ\s+lục\b|\btt\s+trạm\b|\bstt\b|\btiếp\s+theo\b|"
    r"\(tiếp\)|\btrạm\s+huyện\s+tỉnh\b|\bh_max\b|\bmực\s+nước\s+hồ\b)",
    re.I,
)
TABLE_CONTINUATION_RE = re.compile(
    r"(?:\btiếp\s+theo\b|\(tiếp(?:\s+theo)?\)|\btt\s+trạm\b|\bii\.\s*vùng\b|"
    r"\biii\.\s*vùng\b|\biv\.\s*vùng\b|\b\d{1,2}/\d{1,2}\s+\d{1,2}/\d{1,2}\s+\d{1,2}/\d{1,2}\b)",
    re.I,
)


# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------

def _normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _has_corrupt_char(token: str) -> bool:
    for ch in token:
        if ch in CORRUPT_CHAR_SET:
            return True
        cp = ord(ch)
        if cp < 32 and ch not in ("\t", "\n", "\r"):
            return True
        if 0xF000 <= cp <= 0xF8FF and ch not in BENIGN_PUA_CHARS:
            return True
    # Greek mu inside an alphabetic word (e.g. mμe, mμc) — not unit µm/µg/µS
    if ("μ" in token or "µ" in token) and re.search(r"[a-zA-Z][μµ][a-zA-Z]", token):
        return True
    return False


def _has_font_encoding_corruption(text_nfc: str) -> bool:
    """Detect native PDF font-encoding corruption (legacy VNI `ƣ`, broken Symbol/PUA runs)."""
    if "ƣ" in text_nfc:
        return True
    bad_pua = sum(
        1 for ch in text_nfc
        if (0xF000 <= ord(ch) <= 0xF8FF and ch not in BENIGN_PUA_CHARS)
        or (ord(ch) < 32 and ch not in ("\t", "\n", "\r"))
        or ch in ("¸", "¬", "Æ", "\ufffd")
    )
    if bad_pua >= 10:
        return True
    if len(text_nfc) > 0 and (bad_pua / len(text_nfc)) >= 0.015 and bad_pua >= 4:
        return True
    return False


def compute_ocr_noise(raw_text: str) -> Tuple[float, int, int, bool]:
    """
    Return (ocr_noise_score, noisy_token_count, word_count, font_corrupted).
    """
    text_nfc = unicodedata.normalize("NFC", raw_text or "")
    tokens = WORD_TOKEN_RE.findall(text_nfc)
    word_count = len(tokens)
    font_corrupted = _has_font_encoding_corruption(text_nfc)
    if word_count == 0:
        return 0.0, 0, 0, font_corrupted

    noisy_indices: Set[int] = set()

    for idx, tok in enumerate(tokens):
        if _has_corrupt_char(tok):
            noisy_indices.add(idx)
            continue

        stripped = tok.strip(".,;:!?()[]{}\"'/-–—*•·<>")
        if not stripped:
            continue
        low = stripped.lower()

        if low in CORRUPT_VN_TOKENS:
            noisy_indices.add(idx)
            continue

        if GLUED_OCR_TOKEN_RE.match(stripped):
            noisy_indices.add(idx)
            continue

        # Lowercase consonant-only impossible Vietnamese words (len 2..5)
        if (
            stripped.islower()
            and stripped.isalpha()
            and 2 <= len(stripped) <= 5
            and not VOWEL_RE.search(stripped)
            and low not in CONSONANT_ALLOWLIST
        ):
            noisy_indices.add(idx)
            continue

    # Bigram-level OCR corruption patterns (adds token hits without double-counting)
    bigram_hits = 0
    for pat in CORRUPT_VN_BIGRAMS:
        bigram_hits += len(pat.findall(text_nfc))

    # Each bigram hit covers ~2 tokens; cap at word_count
    noisy_count = min(word_count, len(noisy_indices) + bigram_hits)
    score = round(noisy_count / word_count, 6)
    return score, noisy_count, word_count, font_corrupted


def count_short_numeric_lines_dropped(
    page_raw_text: str,
    page_number: int,
    units_combined_norm: str,
) -> int:
    """
    Count short numeric/unit lines present in `pages_v4` raw_text that are
    missing from the page's `evidence_units_v4` text.
    """
    if not page_raw_text:
        return 0

    dropped = 0
    for line in page_raw_text.splitlines():
        s = _normalize_ws(line)
        if not s or len(s) > 45:
            continue
        if s == str(page_number) or BARE_PAGE_NUM_RE.fullmatch(s):
            continue
        if not NUMERIC_TOKEN_RE.search(s):
            continue

        # Must look like a numeric value / unit / measurement / table cell line
        num_tokens = re.findall(r"\d+(?:[.,]\d+)?", s)
        is_numeric_unit_line = (
            bool(DECIMAL_OR_FMT_NUM_RE.search(s))
            or len(num_tokens) >= 2
            or bool(UNIT_OR_TECH_MARKER_RE.search(s))
        )
        if not is_numeric_unit_line:
            continue

        if s not in units_combined_norm:
            dropped += 1
    return dropped


def analyze_table_signals(
    raw_text: str,
    table_units: List[Dict[str, Any]],
    word_count: int,
    numeric_token_count: int,
    short_numeric_lines_dropped: int,
) -> Dict[str, Any]:
    """Extract structural signals for table detection & complexity classification."""
    lines = [ln.strip() for ln in (raw_text or "").splitlines() if ln.strip()]
    pipe_lines = sum(1 for ln in lines if ln.count("|") >= 2)
    multi_num_lines = sum(
        1 for ln in lines if len(re.findall(r"\d+(?:[.,]\d+)?", ln)) >= 3
    )
    date_seq_matches = len(re.findall(r"\b\d{1,2}/\d{1,2}\b", raw_text or ""))
    numeric_ratio = (numeric_token_count / word_count) if word_count > 0 else 0.0

    # Inspect TABLE_REGION units if present
    max_table_cols = 0
    max_table_rows = 0
    has_merged_none_cells = False
    for tu in table_units:
        t_lines = [ln for ln in (tu.get("raw_text") or "").splitlines() if ln.strip()]
        max_table_rows = max(max_table_rows, len(t_lines))
        for tl in t_lines:
            cols = tl.count("|") + 1 if "|" in tl else 1
            max_table_cols = max(max_table_cols, cols)
            if "None |" in tl or "| None" in tl:
                has_merged_none_cells = True

    has_table_header = bool(TABLE_HEADER_RE.search(raw_text or ""))
    has_continuation_cue = bool(TABLE_CONTINUATION_RE.search(raw_text or ""))

    is_table_candidate = (
        len(table_units) > 0
        or pipe_lines >= 3
        or (multi_num_lines >= 5 and numeric_ratio >= 0.20)
        or (date_seq_matches >= 6 and numeric_token_count >= 25)
        or (has_table_header and numeric_token_count >= 20 and numeric_ratio >= 0.16)
        or (numeric_token_count >= 50 and numeric_ratio >= 0.28)
    )

    is_complex_table = (
        len(table_units) >= 2
        or has_merged_none_cells
        or max_table_cols >= 6
        or max_table_rows >= 15
        or (is_table_candidate and numeric_token_count >= 65 and numeric_ratio >= 0.28)
        or (is_table_candidate and date_seq_matches >= 8)
        or (is_table_candidate and short_numeric_lines_dropped >= 8)
    )

    return {
        "is_table_candidate": is_table_candidate,
        "is_complex_table": is_complex_table,
        "has_continuation_cue": has_continuation_cue,
        "pipe_lines": pipe_lines,
        "multi_num_lines": multi_num_lines,
        "numeric_ratio": numeric_ratio,
        "max_table_cols": max_table_cols,
        "max_table_rows": max_table_rows,
        "has_merged_none_cells": has_merged_none_cells,
    }


def load_legacy_and_v4_metadata(
    root: Path,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, str]]:
    """
    Load optional legacy page metadata (`data/pages.jsonl`) and V4 parsed doc
    parser names (`data/v4_corpus/parsed/*.json`) to resolve extraction_method.
    """
    legacy_by_pid: Dict[str, Dict[str, Any]] = {}
    legacy_path = root / "data" / "pages.jsonl"
    if legacy_path.exists():
        with legacy_path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                pid = obj.get("page_id")
                if pid:
                    legacy_by_pid[pid] = {
                        "text_extraction": obj.get("text_extraction"),
                        "text_quality": obj.get("text_quality"),
                        "ocr_mean_confidence": obj.get("ocr_mean_confidence"),
                        "numeric_safe": obj.get("numeric_safe"),
                    }

    v4_parser_by_doc: Dict[str, str] = {}
    parsed_glob = str(root / "data" / "v4_corpus" / "parsed" / "*.json")
    for fp in glob.glob(parsed_glob):
        try:
            with open(fp, "r", encoding="utf-8") as f:
                obj = json.load(f)
            did = obj.get("doc_id")
            parser = obj.get("parser")
            if did and parser:
                v4_parser_by_doc[did] = parser
        except Exception:
            continue

    return legacy_by_pid, v4_parser_by_doc


def resolve_extraction_method(
    page: Dict[str, Any],
    legacy_meta: Optional[Dict[str, Any]],
    v4_parser_by_doc: Dict[str, str],
    char_count: int,
    ocr_noise_score: float,
) -> str:
    """Determine extraction_method from pages_v4, legacy metadata, v4 parser, or infer."""
    for key in ("extraction_method", "text_extraction"):
        if page.get(key):
            return str(page[key])

    if legacy_meta and legacy_meta.get("text_extraction"):
        return str(legacy_meta["text_extraction"])

    doc_id = page.get("doc_id", "")
    if doc_id in v4_parser_by_doc:
        parser_name = v4_parser_by_doc[doc_id].lower()
        if "pypdf" in parser_name:
            return "NATIVE_TEXT_PYPDF"
        return f"NATIVE_TEXT_{parser_name.upper()}"

    if page.get("v4_extension_representation") == "PARSED_FULL_PAGE_TEXT":
        return "NATIVE_TEXT_V4_PARSED"

    # Fallback inference if metadata is absent
    if char_count < 20:
        return "UNUSABLE_INFERRED"
    if ocr_noise_score >= 0.04:
        return "OCR_INFERRED"
    return "NATIVE_TEXT_INFERRED"


# ---------------------------------------------------------------------------
# Main profiling pipeline
# ---------------------------------------------------------------------------

def profile_corpus(
    root: Path,
    pages_path: Path,
    units_path: Path,
    manifest_path: Path,
    output_csv: Path,
) -> Dict[str, Any]:
    # 1. Load corpus manifest (93 docs)
    manifest_by_doc: Dict[str, Dict[str, Any]] = {}
    with manifest_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            manifest_by_doc[row["doc_id"]] = row

    # 2. Load evidence units grouped by page_id
    units_by_page: Dict[str, List[Dict[str, Any]]] = collections.defaultdict(list)
    with units_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            u = json.loads(line)
            units_by_page[u["page_id"]].append(u)

    # 3. Load legacy & V4 parsed extraction metadata
    legacy_by_pid, v4_parser_by_doc = load_legacy_and_v4_metadata(root)

    # 4. Load all pages from pages_v4.jsonl
    pages: List[Dict[str, Any]] = []
    with pages_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            pages.append(json.loads(line))

    # Pass 1: compute per-page raw metrics and table candidacy
    prelim_rows: List[Dict[str, Any]] = []
    table_pages_by_doc: Dict[str, Set[int]] = collections.defaultdict(set)

    for page in pages:
        doc_id = page["doc_id"]
        page_id = page["page_id"]
        page_number = int(page["page_number"])
        raw_text = page.get("raw_text") or ""

        doc_meta = manifest_by_doc.get(doc_id, {})
        local_rel = doc_meta.get("local_path", "")
        local_pdf_exists = bool(local_rel and (root / local_rel).exists())

        stripped_text = raw_text.strip()
        char_count = len(stripped_text)
        ocr_noise_score, noisy_tokens, word_count, font_corrupted = compute_ocr_noise(raw_text)
        tokens = WORD_TOKEN_RE.findall(raw_text)
        numeric_token_count = sum(1 for t in tokens if NUMERIC_TOKEN_RE.search(t))

        legacy_meta = legacy_by_pid.get(page_id)
        extraction_method = resolve_extraction_method(
            page=page,
            legacy_meta=legacy_meta,
            v4_parser_by_doc=v4_parser_by_doc,
            char_count=char_count,
            ocr_noise_score=ocr_noise_score,
        )

        page_units = units_by_page.get(page_id, [])
        unit_count = len(page_units)
        table_units = [u for u in page_units if u.get("unit_type") == "TABLE_REGION"]
        table_unit_count = len(table_units)

        unit_char_total = sum(len((u.get("raw_text") or "").strip()) for u in page_units)
        unit_char_coverage = (
            round(unit_char_total / char_count, 4) if char_count > 0 else 0.0
        )

        units_combined_norm = _normalize_ws(
            " ".join((u.get("raw_text") or "") for u in page_units)
        )
        short_numeric_lines_dropped = count_short_numeric_lines_dropped(
            page_raw_text=raw_text,
            page_number=page_number,
            units_combined_norm=units_combined_norm,
        )

        table_sig = analyze_table_signals(
            raw_text=raw_text,
            table_units=table_units,
            word_count=word_count,
            numeric_token_count=numeric_token_count,
            short_numeric_lines_dropped=short_numeric_lines_dropped,
        )
        if table_sig["is_table_candidate"]:
            table_pages_by_doc[doc_id].add(page_number)

        prelim_rows.append(
            {
                "doc_id": doc_id,
                "page_id": page_id,
                "page_number": page_number,
                "local_pdf_exists": local_pdf_exists,
                "extraction_method": extraction_method,
                "char_count": char_count,
                "word_count": word_count,
                "numeric_token_count": numeric_token_count,
                "ocr_noise_score": ocr_noise_score,
                "unit_count": unit_count,
                "unit_char_coverage": unit_char_coverage,
                "table_unit_count": table_unit_count,
                "short_numeric_lines_dropped": short_numeric_lines_dropped,
                # internal signals for Pass 2 classification
                "_raw_text": raw_text,
                "_font_corrupted": font_corrupted,
                "_legacy_meta": legacy_meta or {},
                "_table_sig": table_sig,
            }
        )

    # Pass 2: assign page_class, needs_repair, repair_reasons
    final_rows: List[Dict[str, Any]] = []
    class_counts: collections.Counter[str] = collections.Counter()
    doc_stats: Dict[str, Dict[str, Any]] = collections.defaultdict(
        lambda: {
            "pages": 0,
            "repair_pages": 0,
            "ocr_noise_sum": 0.0,
            "max_ocr_noise": 0.0,
            "dropped_num_total": 0,
            "ocr_pages": 0,
        }
    )

    for row in prelim_rows:
        doc_id = row["doc_id"]
        pnum = row["page_number"]
        ext = row["extraction_method"]
        char_count = row["char_count"]
        ocr_noise = row["ocr_noise_score"]
        unit_count = row["unit_count"]
        coverage = row["unit_char_coverage"]
        dropped_num = row["short_numeric_lines_dropped"]
        raw_text = row["_raw_text"]
        font_corrupted = row["_font_corrupted"]
        legacy_meta = row["_legacy_meta"]
        table_sig = row["_table_sig"]

        legacy_quality = legacy_meta.get("text_quality")
        ocr_conf = legacy_meta.get("ocr_mean_confidence")
        is_ocr_ext = ext.startswith("OCR")
        is_unusable_ext = ext.startswith("UNUSABLE")
        is_native_ext = ext.startswith("NATIVE_TEXT")

        has_image_caption = bool(IMAGE_CAPTION_RE.search(raw_text))

        # Check multi-page table continuity (adjacent page in same doc is also tabular)
        doc_tpages = table_pages_by_doc[doc_id]
        is_multipage_table = table_sig["is_table_candidate"] and (
            ((pnum - 1) in doc_tpages) or ((pnum + 1) in doc_tpages)
        )

        # Deterministic classification hierarchy
        if is_unusable_ext and char_count < 30:
            page_class = "LOW_QUALITY_SCAN"
        elif is_ocr_ext and (
            char_count < 80
            or (ocr_conf is not None and ocr_conf < 0.72)
            or ocr_noise >= 0.35
        ):
            page_class = "LOW_QUALITY_SCAN"
        elif (is_unusable_ext and char_count >= 30) or (
            has_image_caption and char_count < 600 and not table_sig["is_table_candidate"]
        ):
            page_class = "MIXED_TEXT_IMAGE"
        elif is_multipage_table:
            page_class = "MULTIPAGE_TABLE"
        elif table_sig["is_complex_table"]:
            page_class = "COMPLEX_TABLE"
        elif table_sig["is_table_candidate"]:
            page_class = "SIMPLE_TABLE"
        elif is_ocr_ext:
            page_class = "SCANNED_TEXT"
        elif is_native_ext and (
            font_corrupted or ocr_noise >= 0.03 or legacy_quality == "BROKEN"
        ):
            page_class = "NATIVE_TEXT_CORRUPTED"
        elif (
            (unit_count == 0 and char_count >= 80)
            or (char_count >= 200 and coverage < 0.55)
            or (dropped_num >= 5)
            or (legacy_quality == "PARTIAL")
        ):
            page_class = "REVIEW_REQUIRED"
        else:
            page_class = "NATIVE_TEXT_GOOD"

        assert page_class in VALID_PAGE_CLASSES, f"Invalid class: {page_class}"

        # Repair decision & reasons
        reasons: List[str] = []
        if is_unusable_ext:
            reasons.append("UNUSABLE_OR_EMPTY_SCAN")
        if is_ocr_ext:
            reasons.append("OCR_SOURCE")
        if ocr_conf is not None and ocr_conf < 0.75:
            reasons.append("LOW_CONFIDENCE_OCR")
        if ocr_noise >= 0.03:
            reasons.append("HIGH_OCR_NOISE")
        if font_corrupted:
            reasons.append("FONT_ENCODING_CORRUPTION")
        if dropped_num >= 3:
            reasons.append("SHORT_NUMERIC_LINES_DROPPED")
        if unit_count == 0 and char_count >= 50:
            reasons.append("ZERO_EVIDENCE_UNITS")
        elif char_count >= 100 and coverage < 0.60:
            reasons.append("LOW_UNIT_COVERAGE")
        if page_class == "MULTIPAGE_TABLE":
            reasons.append("MULTIPAGE_TABLE_SPLIT")
        elif page_class == "COMPLEX_TABLE":
            reasons.append("COMPLEX_TABLE_LAYOUT")
        elif page_class == "LOW_QUALITY_SCAN" and "UNUSABLE_OR_EMPTY_SCAN" not in reasons:
            reasons.append("LOW_QUALITY_SCAN")
        if legacy_quality == "PARTIAL" and page_class == "REVIEW_REQUIRED":
            reasons.append("PARTIAL_EXTRACTION")

        needs_repair = bool(reasons) or page_class in {
            "LOW_QUALITY_SCAN",
            "SCANNED_TEXT",
            "NATIVE_TEXT_CORRUPTED",
            "COMPLEX_TABLE",
            "MULTIPAGE_TABLE",
            "REVIEW_REQUIRED",
        }

        out_row = {
            "doc_id": doc_id,
            "page_id": row["page_id"],
            "page_number": pnum,
            "local_pdf_exists": "true" if row["local_pdf_exists"] else "false",
            "extraction_method": ext,
            "char_count": char_count,
            "word_count": row["word_count"],
            "numeric_token_count": row["numeric_token_count"],
            "ocr_noise_score": f"{ocr_noise:.6f}",
            "unit_count": unit_count,
            "unit_char_coverage": f"{coverage:.4f}",
            "table_unit_count": row["table_unit_count"],
            "short_numeric_lines_dropped": dropped_num,
            "page_class": page_class,
            "needs_repair": "true" if needs_repair else "false",
            "repair_reasons": ";".join(reasons),
        }
        final_rows.append(out_row)
        class_counts[page_class] += 1

        ds = doc_stats[doc_id]
        ds["pages"] += 1
        if needs_repair:
            ds["repair_pages"] += 1
        ds["ocr_noise_sum"] += ocr_noise
        ds["max_ocr_noise"] = max(ds["max_ocr_noise"], ocr_noise)
        ds["dropped_num_total"] += dropped_num
        if is_ocr_ext:
            ds["ocr_pages"] += 1

    # Write CSV manifest
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "doc_id",
        "page_id",
        "page_number",
        "local_pdf_exists",
        "extraction_method",
        "char_count",
        "word_count",
        "numeric_token_count",
        "ocr_noise_score",
        "unit_count",
        "unit_char_coverage",
        "table_unit_count",
        "short_numeric_lines_dropped",
        "page_class",
        "needs_repair",
        "repair_reasons",
    ]
    with output_csv.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(final_rows)

    total_pages = len(final_rows)
    total_repair = sum(1 for r in final_rows if r["needs_repair"] == "true")

    # Top 10 docs by OCR noise (mean noise) and top 10 by dropped short numeric lines
    doc_summary = []
    for did, ds in doc_stats.items():
        mean_noise = ds["ocr_noise_sum"] / max(ds["pages"], 1)
        doc_summary.append(
            {
                "doc_id": did,
                "pages": ds["pages"],
                "repair_pages": ds["repair_pages"],
                "ocr_pages": ds["ocr_pages"],
                "mean_ocr_noise": round(mean_noise, 4),
                "max_ocr_noise": round(ds["max_ocr_noise"], 4),
                "dropped_num_total": ds["dropped_num_total"],
                "composite_risk": round(
                    mean_noise * 100.0 + ds["dropped_num_total"] * 0.5, 2
                ),
            }
        )

    top_ocr_noise = sorted(
        doc_summary, key=lambda x: (x["mean_ocr_noise"], x["dropped_num_total"]), reverse=True
    )[:10]
    top_dropped_numeric = sorted(
        doc_summary, key=lambda x: (x["dropped_num_total"], x["mean_ocr_noise"]), reverse=True
    )[:10]
    top_combined = sorted(
        doc_summary, key=lambda x: (x["composite_risk"], x["dropped_num_total"]), reverse=True
    )[:10]

    return {
        "total_docs": len(doc_stats),
        "total_pages": total_pages,
        "total_needs_repair": total_repair,
        "class_counts": {c: class_counts.get(c, 0) for c in VALID_PAGE_CLASSES},
        "top_ocr_noise": top_ocr_noise,
        "top_dropped_numeric": top_dropped_numeric,
        "top_combined": top_combined,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="VietIRR-RAG Corpus V5 Page Quality & OCR Intelligence Profiler"
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
        help="Repository root directory",
    )
    parser.add_argument(
        "--pages",
        type=Path,
        default=None,
        help="Path to pages_v4.jsonl",
    )
    parser.add_argument(
        "--units",
        type=Path,
        default=None,
        help="Path to evidence_units_v4.jsonl",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="Path to v4_corpus_manifest.jsonl",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Output CSV manifest path",
    )
    args = parser.parse_args()

    root: Path = args.root
    pages_path = args.pages or (root / "outputs" / "V4_EXPERIMENT" / "index" / "pages_v4.jsonl")
    units_path = args.units or (root / "outputs" / "V4_EXPERIMENT" / "index" / "evidence_units_v4.jsonl")
    manifest_path = args.manifest or (root / "data" / "v4_corpus" / "metadata" / "v4_corpus_manifest.jsonl")
    output_csv = args.output or (
        root / "productization_outputs" / "CORPUS_V5_DOCUMENT_INTELLIGENCE" / "page_quality_manifest.csv"
    )

    summary = profile_corpus(
        root=root,
        pages_path=pages_path,
        units_path=units_path,
        manifest_path=manifest_path,
        output_csv=output_csv,
    )

    print(f"Wrote manifest: {output_csv}")
    print(f"Total docs profiled : {summary['total_docs']}")
    print(f"Total pages profiled: {summary['total_pages']}")
    print(f"Needs repair (true) : {summary['total_needs_repair']}")
    print("\nCounts by page_class:")
    for cls, cnt in summary["class_counts"].items():
        print(f"  {cls:24s}: {cnt}")

    print("\nTop 10 documents by OCR noise (mean_ocr_noise):")
    for d in summary["top_ocr_noise"]:
        print(
            f"  {d['doc_id']:24s} | pages={d['pages']:3d} | repair={d['repair_pages']:3d} "
            f"| mean_noise={d['mean_ocr_noise']:.4f} | max_noise={d['max_ocr_noise']:.4f} "
            f"| dropped_num={d['dropped_num_total']:4d}"
        )

    print("\nTop 10 documents by dropped short numeric lines:")
    for d in summary["top_dropped_numeric"]:
        print(
            f"  {d['doc_id']:24s} | pages={d['pages']:3d} | repair={d['repair_pages']:3d} "
            f"| dropped_num={d['dropped_num_total']:4d} | mean_noise={d['mean_ocr_noise']:.4f}"
        )


if __name__ == "__main__":
    main()
