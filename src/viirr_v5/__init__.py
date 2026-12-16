"""VietIRR-RAG Corpus V5 — Document Intelligence & Structured Knowledge Store."""

from __future__ import annotations

from viirr_v5.document_intelligence import (
    ExtractedCell,
    ReconstructedTable,
    extract_pdf_native,
    extract_pdf_page_native,
    parse_vietnamese_number,
    reconstruct_canonical_table_records,
    reconstruct_flood_tables_from_page,
    reconstruct_frequency_blocks_from_page,
    reconstruct_spec_lists_from_page,
    reconstruct_spec_lists_from_pages,
)
from viirr_v5.knowledge_store import (
    SCHEMA_FIELDS,
    AttributeNormalizer,
    EntityRegistry,
    LookupResult,
    StructuredKnowledgeRecord,
    StructuredKnowledgeStore,
    validate_record,
)

__all__ = [
    "AttributeNormalizer",
    "EntityRegistry",
    "ExtractedCell",
    "LookupResult",
    "ReconstructedTable",
    "SCHEMA_FIELDS",
    "StructuredKnowledgeRecord",
    "StructuredKnowledgeStore",
    "extract_pdf_native",
    "extract_pdf_page_native",
    "parse_vietnamese_number",
    "reconstruct_canonical_table_records",
    "reconstruct_flood_tables_from_page",
    "reconstruct_frequency_blocks_from_page",
    "reconstruct_spec_lists_from_page",
    "reconstruct_spec_lists_from_pages",
    "validate_record",
]
