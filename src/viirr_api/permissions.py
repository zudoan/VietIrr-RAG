from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any

MANIFEST_COLUMNS = (
    "doc_id",
    "title",
    "publisher",
    "category",
    "year",
    "source_url",
    "local_path",
    "allow_public_qa",
    "allow_public_excerpt",
    "allow_public_pdf",
    "allow_public_metadata",
    "official_source_url",
    "approval_evidence",
    "verification_status",
    "last_verified",
    "manifest_version",
)

PUBLIC_APPROVED = "PUBLIC_APPROVED"
RESTRICTED = "RESTRICTED"
UNKNOWN_PENDING_REVIEW = "UNKNOWN_PENDING_REVIEW"
VALID_VERIFICATION_STATUSES = frozenset(
    {PUBLIC_APPROVED, RESTRICTED, UNKNOWN_PENDING_REVIEW}
)

EXPLICIT_RESTRICTION_MARKERS = (
    "RESTRICTED",
    "NO_REDISTRIBUTION",
    "INTERNAL_ONLY",
    "CONFIDENTIAL",
    "NOT_FOR_PUBLIC",
    "DO_NOT_DISTRIBUTE",
)

DEFAULT_MANIFEST_VERSION = "v2.0"
DEFAULT_LAST_VERIFIED = "2026-12-16"

_YEAR_RE = re.compile(r"(?:^|_)(19\d{2}|20\d{2})(?:_|$)")
_TRUTHY_STRINGS = frozenset({"1", "true", "yes", "y"})
_FALSY_STRINGS = frozenset({"0", "false", "no", "n"})


def _parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in _TRUTHY_STRINGS


def _parse_bool_strict(value: Any) -> tuple[bool, bool]:
    """Return (parsed_bool, is_valid)."""
    if isinstance(value, bool):
        return value, True
    token = str(value or "").strip().lower()
    if token in _TRUTHY_STRINGS:
        return True, True
    if token in _FALSY_STRINGS:
        return False, True
    return False, False


def _infer_category(title: str, doc_id: str) -> str:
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
    return "Tài liệu V4" if doc_id.startswith("V4_") else "Tài liệu tham khảo"


def _extract_year(doc_id: str) -> str:
    match = _YEAR_RE.search(doc_id)
    return match.group(1) if match else "UNKNOWN"


def _find_restriction_markers(entry: dict[str, Any]) -> list[str]:
    fields_to_check = (
        entry.get("redistribution"),
        entry.get("redistribution_status"),
        entry.get("permission"),
        entry.get("access_level"),
        entry.get("status"),
    )
    combined = " ".join(str(v or "") for v in fields_to_check).upper()
    return [marker for marker in EXPLICIT_RESTRICTION_MARKERS if marker in combined]


def load_public_pdf_allowlist(root: Path) -> set[str]:
    allow_file = root / "data" / "public_pdf_allowlist.txt"
    if not allow_file.is_file():
        return set()
    allowed: set[str] = set()
    for line in allow_file.read_text(encoding="utf-8-sig").splitlines():
        token = line.split("#", 1)[0].strip()
        if token:
            allowed.add(token)
    return allowed


def classify_manifest_entry(
    entry: dict[str, Any],
    *,
    root: Path,
    allowlist: set[str],
    doc_type_override: str | None = None,
    last_verified: str = DEFAULT_LAST_VERIFIED,
    manifest_version: str = DEFAULT_MANIFEST_VERSION,
) -> dict[str, Any]:
    doc_id = str(entry["doc_id"])
    title = str(entry.get("source_title") or entry.get("title") or doc_id)
    publisher = str(entry.get("publisher") or "")
    category = doc_type_override or _infer_category(title, doc_id)
    year = _extract_year(doc_id)
    source_url = str(entry.get("source_url") or "")
    official_source_url = str(entry.get("official_source_url") or source_url)
    local_path = str(entry.get("local_path") or "")
    redistribution = str(entry.get("redistribution") or "")
    redist_upper = redistribution.upper()

    restriction_markers = _find_restriction_markers(entry)
    has_explicit_restriction = bool(restriction_markers)
    is_official_download = "OFFICIAL_PUBLIC_DOWNLOAD" in redist_upper
    is_allowlisted = doc_id in allowlist
    is_draft = (
        "DRAFT" in redist_upper
        or "DRAFT" in doc_id.upper()
        or "DRAFT" in local_path.upper()
    )
    local_pdf_exists = bool(local_path) and (root / local_path).is_file()

    # 1. Explicit restriction precedence FIRST, before allowlist or OFFICIAL_PUBLIC_DOWNLOAD
    if has_explicit_restriction:
        if is_official_download or is_allowlisted:
            verification_status = UNKNOWN_PENDING_REVIEW
            allow_qa = False
            allow_excerpt = False
            allow_pdf = False
            allow_metadata = False
            approval_evidence = (
                "CONFLICT: explicit restriction vs allowlist/download "
                f"(markers={','.join(restriction_markers)}; "
                f"redistribution={redistribution or 'UNSPECIFIED'}; "
                f"allowlisted={is_allowlisted})"
            )
        else:
            verification_status = RESTRICTED
            allow_qa = False
            allow_excerpt = False
            allow_pdf = False
            allow_metadata = False
            approval_evidence = redistribution or ",".join(restriction_markers)
    elif (is_official_download or is_allowlisted) and local_pdf_exists:
        verification_status = PUBLIC_APPROVED
        allow_qa = True
        allow_excerpt = True
        allow_pdf = True
        allow_metadata = True
        reasons: list[str] = []
        if is_official_download:
            reasons.append(redistribution)
        if is_allowlisted:
            reasons.append("listed in data/public_pdf_allowlist.txt")
        if is_draft and "draft" not in redistribution.lower():
            reasons.append("draft document")
        reasons.append("local PDF verified")
        approval_evidence = "; ".join(reasons)
    elif (is_official_download or is_allowlisted) and not local_pdf_exists:
        verification_status = UNKNOWN_PENDING_REVIEW
        allow_qa = False
        allow_excerpt = False
        allow_pdf = False
        allow_metadata = False
        approval_evidence = (
            f"{redistribution or 'allowlisted'}; local PDF missing: {local_path}"
        )
    else:
        verification_status = UNKNOWN_PENDING_REVIEW
        allow_qa = False
        allow_excerpt = False
        allow_pdf = False
        allow_metadata = False
        approval_evidence = (
            f"{redistribution or 'UNSPECIFIED'}; not in data/public_pdf_allowlist.txt"
        )

    return {
        "doc_id": doc_id,
        "title": title,
        "publisher": publisher,
        "category": category,
        "year": year,
        "source_url": source_url,
        "local_path": local_path,
        "allow_public_qa": allow_qa,
        "allow_public_excerpt": allow_excerpt,
        "allow_public_pdf": allow_pdf,
        "allow_public_metadata": allow_metadata,
        "official_source_url": official_source_url,
        "approval_evidence": approval_evidence,
        "verification_status": verification_status,
        "last_verified": last_verified,
        "manifest_version": manifest_version,
    }


def write_permissions_manifest_csv(
    path: Path, records: list[dict[str, Any]]
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(MANIFEST_COLUMNS))
        writer.writeheader()
        for record in records:
            row = {}
            for col in MANIFEST_COLUMNS:
                val = record.get(col, "")
                if isinstance(val, bool):
                    row[col] = "true" if val else "false"
                else:
                    row[col] = "" if val is None else str(val)
            writer.writerow(row)


class CorpusPermissionPolicy:
    """Fail-closed per-document permission policy backed by production manifest CSV."""

    def __init__(
        self,
        root: Path | str | None = None,
        *,
        manifest_csv: Path | str | None = None,
    ) -> None:
        self.root = (
            Path(root).resolve()
            if root is not None
            else Path(__file__).resolve().parents[2]
        )
        self.csv_path = (
            Path(manifest_csv).resolve()
            if manifest_csv is not None
            else self.root / "data" / "corpus_permissions_manifest.csv"
        )
        self._records: dict[str, dict[str, Any]] = {}
        self.validation_errors: list[str] = []
        self.failed_closed: bool = False
        self.source: str = "empty"
        self._load()

    def _fail_closed(self, source: str, error: str) -> None:
        self._records.clear()
        self.failed_closed = True
        self.source = source
        self.validation_errors.append(error)

    def _load(self) -> None:
        if not self.csv_path.is_file():
            self._fail_closed(
                "failed_closed_missing",
                f"Production permission manifest missing: {self.csv_path}",
            )
            return

        records: dict[str, dict[str, Any]] = {}
        try:
            with self.csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle)
                fieldnames = reader.fieldnames
                if not fieldnames:
                    self._fail_closed(
                        "failed_closed_malformed",
                        f"Permission manifest CSV has no header row: {self.csv_path}",
                    )
                    return

                missing_columns = [
                    col for col in MANIFEST_COLUMNS if col not in fieldnames
                ]
                if missing_columns:
                    self._fail_closed(
                        "failed_closed_schema",
                        f"Permission manifest CSV missing required columns: {', '.join(missing_columns)}",
                    )
                    return

                for row_num, row in enumerate(reader, start=2):
                    if None in row or any(row.get(col) is None for col in MANIFEST_COLUMNS):
                        self._fail_closed(
                            "failed_closed_malformed",
                            f"Malformed CSV row {row_num}: column count mismatch",
                        )
                        return

                    if all(not str(v or "").strip() for v in row.values()):
                        continue

                    doc_id = str(row.get("doc_id") or "").strip()
                    if not doc_id:
                        self._fail_closed(
                            "failed_closed_malformed",
                            f"Row {row_num} has empty doc_id",
                        )
                        return

                    if doc_id in records:
                        self._fail_closed(
                            "failed_closed_duplicate",
                            f"Duplicate doc_id in permission manifest: {doc_id} (row {row_num})",
                        )
                        return

                    parsed_flags: dict[str, bool] = {}
                    for flag_name in (
                        "allow_public_qa",
                        "allow_public_excerpt",
                        "allow_public_pdf",
                        "allow_public_metadata",
                    ):
                        flag_val, is_valid = _parse_bool_strict(row.get(flag_name))
                        if not is_valid:
                            self._fail_closed(
                                "failed_closed_malformed",
                                f"Invalid boolean value for {doc_id}.{flag_name} at row {row_num}: {row.get(flag_name)!r}",
                            )
                            return
                        parsed_flags[flag_name] = flag_val

                    status = str(row.get("verification_status") or "").strip()
                    allow_qa = parsed_flags["allow_public_qa"]
                    allow_excerpt = parsed_flags["allow_public_excerpt"]
                    allow_pdf = parsed_flags["allow_public_pdf"]
                    allow_metadata = parsed_flags["allow_public_metadata"]

                    if status not in VALID_VERIFICATION_STATUSES:
                        self.validation_errors.append(
                            f"Invalid verification_status for {doc_id} at row {row_num}: {status!r}; forcing fail-closed flags"
                        )
                        status = UNKNOWN_PENDING_REVIEW
                        allow_qa = False
                        allow_excerpt = False
                        allow_pdf = False
                        allow_metadata = False
                    elif status in {RESTRICTED, UNKNOWN_PENDING_REVIEW}:
                        if allow_qa or allow_excerpt or allow_pdf:
                            self.validation_errors.append(
                                f"Consistency violation for {doc_id} ({status}) at row {row_num}: "
                                "allow_public_qa/excerpt/pdf must be False; forcing False"
                            )
                            allow_qa = False
                            allow_excerpt = False
                            allow_pdf = False
                        if status == RESTRICTED and allow_metadata:
                            self.validation_errors.append(
                                f"Consistency violation for {doc_id} ({RESTRICTED}) at row {row_num}: "
                                "allow_public_metadata must be False; forcing False"
                            )
                            allow_metadata = False

                    records[doc_id] = {
                        "doc_id": doc_id,
                        "title": str(row.get("title") or ""),
                        "publisher": str(row.get("publisher") or ""),
                        "category": str(row.get("category") or ""),
                        "year": str(row.get("year") or ""),
                        "source_url": str(row.get("source_url") or ""),
                        "local_path": str(row.get("local_path") or ""),
                        "allow_public_qa": allow_qa,
                        "allow_public_excerpt": allow_excerpt,
                        "allow_public_pdf": allow_pdf,
                        "allow_public_metadata": allow_metadata,
                        "official_source_url": str(row.get("official_source_url") or ""),
                        "approval_evidence": str(row.get("approval_evidence") or ""),
                        "verification_status": status,
                        "last_verified": str(row.get("last_verified") or ""),
                        "manifest_version": str(row.get("manifest_version") or ""),
                    }
        except (OSError, UnicodeDecodeError, csv.Error) as exc:
            self._fail_closed(
                "failed_closed_malformed",
                f"Failed to read permission manifest CSV ({self.csv_path}): {exc}",
            )
            return

        if not records:
            self._fail_closed(
                "failed_closed_empty",
                f"Permission manifest CSV contains zero document records: {self.csv_path}",
            )
            return

        self._records = records
        self.source = "csv"

    def can_public_qa(self, doc_id: str) -> bool:
        if self.failed_closed:
            return False
        record = self._records.get(doc_id)
        return bool(
            record
            and record.get("verification_status") == PUBLIC_APPROVED
            and record.get("allow_public_qa") is True
        )

    def can_public_excerpt(self, doc_id: str) -> bool:
        if self.failed_closed:
            return False
        record = self._records.get(doc_id)
        return bool(
            record
            and record.get("verification_status") == PUBLIC_APPROVED
            and record.get("allow_public_excerpt") is True
        )

    def can_public_pdf(self, doc_id: str) -> bool:
        if self.failed_closed:
            return False
        record = self._records.get(doc_id)
        return bool(
            record
            and record.get("verification_status") == PUBLIC_APPROVED
            and record.get("allow_public_pdf") is True
        )

    def can_public_metadata(self, doc_id: str) -> bool:
        if self.failed_closed:
            return False
        record = self._records.get(doc_id)
        return bool(
            record
            and record.get("verification_status") != RESTRICTED
            and record.get("allow_public_metadata") is True
        )

    def get_record(self, doc_id: str) -> dict[str, Any] | None:
        if self.failed_closed:
            return None
        record = self._records.get(doc_id)
        return dict(record) if record is not None else None

    def summary_counts(self) -> dict[str, int]:
        counts = {
            "total": len(self._records),
            PUBLIC_APPROVED: 0,
            RESTRICTED: 0,
            UNKNOWN_PENDING_REVIEW: 0,
            "allow_public_qa": 0,
            "allow_public_excerpt": 0,
            "allow_public_pdf": 0,
            "allow_public_metadata": 0,
            "validation_errors": len(self.validation_errors),
        }
        for record in self._records.values():
            status = str(record.get("verification_status") or UNKNOWN_PENDING_REVIEW)
            if status in {PUBLIC_APPROVED, RESTRICTED, UNKNOWN_PENDING_REVIEW}:
                counts[status] += 1
            else:
                counts[UNKNOWN_PENDING_REVIEW] += 1
            if self.can_public_qa(record["doc_id"]):
                counts["allow_public_qa"] += 1
            if self.can_public_excerpt(record["doc_id"]):
                counts["allow_public_excerpt"] += 1
            if self.can_public_pdf(record["doc_id"]):
                counts["allow_public_pdf"] += 1
            if self.can_public_metadata(record["doc_id"]):
                counts["allow_public_metadata"] += 1
        return counts
