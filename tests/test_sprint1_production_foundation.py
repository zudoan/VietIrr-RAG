from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from viirr_api.app import create_app
from viirr_api.r6_service import IndexNotReadyError, ModelLoadError, ModelNotReadyError, RAGInferenceService
from viirr_api.repository import PhaseERepository
from viirr_api.settings import Settings


V4_EXPANSION_DOC_IDS = (
    "V4_CTTL_2025_77c60f84",
    "V4_IWRP_2021_3031564c",
    "V4_CTTL_2024_dda51c21",
    "V4_BNNMT_2025_594e7382",
)


def _dev_settings(tmp_path: Path, *, public_mode: bool = False) -> Settings:
    return Settings(
        environment="development",
        database_url=f"sqlite+pysqlite:///{(tmp_path / 'sprint1.db').as_posix()}",
        allowed_origins=("http://127.0.0.1:5173",),
        public_mode=public_mode,
        public_evidence_excerpts=False,
        auto_create_schema=True,
        auto_seed=True,
        rate_limit_per_minute=60,
        search_timeout_seconds=8.0,
        max_request_bytes=65536,
        search_analytics_enabled=False,
        r6_enabled=True,
        r6_max_concurrency=1,
        r6_context_budget_tokens=4000,
        root=ROOT,
    )


def test_v4_corpus_consistency_and_accurate_stats(tmp_path: Path) -> None:
    app = create_app(_dev_settings(tmp_path))
    with TestClient(app) as client:
        health = client.get("/api/v1/health")
        assert health.status_code == 200
        h = health.json()
        assert h["corpus_version"] == "V4_R6_FROZEN"
        assert h["evidence_units"] == 27144
        assert h["documents"] == 93
        assert h["readiness_status"] in {"READY", "DEGRADED", "NOT_READY", "INITIALIZATION_FAILED"}
        assert "capabilities" in h["r6"]

        stats = client.get("/api/v1/stats")
        assert stats.status_code == 200
        s = stats.json()
        assert s["corpus_version"] == "V4_R6_FROZEN"
        assert s["documents"] == 93
        assert s["pages"] == 2578
        assert s["evidence_units"] == 27144
        # Layout regions (30,382) != text evidence units (27,053)
        assert s["regions"] == 30382
        # Structured tables (406) != table evidence units (91)
        assert s["tables"] == 406

        docs = client.get("/api/v1/documents?page_size=100")
        assert docs.status_code == 200
        d_json = docs.json()
        assert d_json["total"] == 93
        returned_ids = {item["doc_id"] for item in d_json["items"]}
        for v4_id in V4_EXPANSION_DOC_IDS:
            assert v4_id in returned_ids, f"Missing V4 expansion doc: {v4_id}"
            detail = client.get(f"/api/v1/documents/{v4_id}")
            assert detail.status_code == 200
            det = detail.json()
            assert det["pdf_available"] is True
            assert det["pdf_url"] == f"/api/v1/documents/{v4_id}/pdf"
            assert det["evidence_count"] > 0


def test_v4_expansion_docs_expected_doc_id_in_search(tmp_path: Path) -> None:
    repo = PhaseERepository(ROOT)
    queries = [
        ("Quy trình vận hành hệ thống thủy lợi Bắc Nam Hà mùa khô mùa mưa", "V4_CTTL_2025_77c60f84"),
        ("Chỉ thị 02 CT BNNMT tăng cường bảo đảm an toàn công trình đê điều thủy lợi 2025", "V4_BNNMT_2025_594e7382"),
        ("Dự thảo quy trình vận hành hệ thống thủy lợi Cái Lớn Cái Bé", "V4_CTTL_2024_dda51c21"),
    ]
    for query, expected_doc_id in queries:
        res = repo.search(query, top_k=10)
        doc_ids = [r["doc_id"] for r in res["results"]]
        assert expected_doc_id in doc_ids, f"Expected {expected_doc_id} in top-10 for '{query}', got {doc_ids}"


def test_readiness_probe_distinguishes_states_and_capabilities(monkeypatch, tmp_path: Path) -> None:
    svc = RAGInferenceService(ROOT, model="qwen2.5:7b")

    # 1. Incomplete cache (config present, weights missing) -> DEGRADED
    monkeypatch.setattr(svc, "_check_hf_model_state", lambda repo: {
        "name": repo, "available": False, "state": "incomplete",
        "has_config": True, "has_weights": False, "has_tokenizer": True,
    })
    monkeypatch.setattr(svc, "_check_ollama_model", lambda: (True, None))
    p1 = svc.readiness_probe()
    assert p1["readiness_status"] == "DEGRADED"
    assert p1["cache_ready"] is False
    assert p1["inference_verified"] is False
    assert p1["capabilities"]["bm25_search_ready"] is True
    assert p1["capabilities"]["qa_generation_ready"] is False

    # 2. Cache complete on disk, but not yet inference_verified
    monkeypatch.setattr(svc, "_check_hf_model_state", lambda repo: {
        "name": repo, "available": True, "state": "cache_complete",
        "has_config": True, "has_weights": True, "has_tokenizer": True,
    })
    p2 = svc.readiness_probe()
    assert p2["readiness_status"] == "READY"
    assert p2["cache_ready"] is True
    assert p2["inference_verified"] is False

    # 3. Ollama unreachable -> DEGRADED
    monkeypatch.setattr(svc, "_check_ollama_model", lambda: (False, "Ollama unreachable"))
    p3 = svc.readiness_probe()
    assert p3["readiness_status"] == "DEGRADED"
    assert "ollama:qwen2.5:7b" in p3["missing_models"]

    # 4. Initialization failed -> INITIALIZATION_FAILED
    svc.last_error = "ModelLoadError: simulated failure"
    p4 = svc.readiness_probe()
    assert p4["readiness_status"] == "INITIALIZATION_FAILED"


def test_qa_trace_reason_codes_and_guard_observability(tmp_path: Path) -> None:
    svc = RAGInferenceService(ROOT, model="qwen2.5:7b")
    manifest = svc._load_manifest()
    sample_doc_id = "IRR_CTL_2024_9a520097"
    assert sample_doc_id in manifest

    sample_unit = {
        "evidence_id": "REG_IRR_CTL_2024_9a520097_P0039_B016",
        "doc_id": sample_doc_id,
        "page_id": "PAGE_IRR_CTL_2024_9a520097_0039",
        "page_number": 39,
        "unit_type": "TEXT_REGION",
        "raw_text": "Khảo sát, đánh giá CLN khu vực cuối nguồn hệ thống Hàm Giang có nguy cơ ô nhiễm cao",
        "index_text": "Khảo sát, đánh giá CLN khu vực cuối nguồn hệ thống Hàm Giang có nguy cơ ô nhiễm cao",
    }

    class _FakeRetriever:
        units = [sample_unit]
        table_resolver = None

        def retrieve_candidates(self, q, **kw):
            if "empty_cands" in q:
                return []
            return [{"page_id": sample_unit["page_id"], "doc_id": sample_doc_id, "page_number": 39, "rerank_score": 0.9}]

        def rerank_candidates(self, q, cands, **kw):
            return cands

        def allocate_budget_b_evidence(self, q, reranked, **kw):
            if "no_alloc" in q or not reranked:
                return []
            return [{**sample_unit, "score": 0.9}]

    class _FakeProvider:
        def __init__(self, raw: str) -> None:
            self.raw = raw

        def model_info(self):
            return {"name": "qwen2.5:7b"}

        def generate(self, messages):
            return SimpleNamespace(content=self.raw, model="qwen2.5:7b")

    svc._retriever = _FakeRetriever()

    # 1. Accepted answer
    svc._provider = _FakeProvider(json.dumps({
        "answer": "Khu vực cuối nguồn hệ thống Hàm Giang có nguy cơ ô nhiễm cao.",
        "citations": [{"doc_id": sample_doc_id, "page_number": 39, "evidence_id": sample_unit["evidence_id"]}],
        "abstained": False,
        "abstention_reason": "",
        "evidence_supported": True,
    }, ensure_ascii=False))
    ok_res = svc.ask("Khu vực nào của hệ thống Hàm Giang có nguy cơ ô nhiễm cao?")
    assert ok_res["trace_id"] == ok_res["request_id"]
    assert ok_res["reason_code"] == "OK"
    assert ok_res["abstained"] is False
    assert ok_res["timing_ms"]["reranking"] is not None
    assert ok_res["timing_ms"]["allocation"] is not None
    assert ok_res["timing_ms"]["guard"] is not None
    assert ok_res["trace"]["guard_observability"]["guard_action"] == "PASS"

    # 2. NO_CANDIDATES
    no_c = svc.ask("empty_cands query")
    assert no_c["reason_code"] == "NO_CANDIDATES"

    # 3. INSUFFICIENT_EVIDENCE
    no_a = svc.ask("no_alloc query")
    assert no_a["reason_code"] == "INSUFFICIENT_EVIDENCE"

    # 4. NO_PERMITTED_EVIDENCE (when allow_referenced_qa=False, public_mode=True filters out unapproved doc)
    svc.allow_referenced_qa = False
    no_perm = svc.ask("Khu vực nào có nguy cơ ô nhiễm cao?", public_mode=True)
    svc.allow_referenced_qa = True
    assert no_perm["reason_code"] == "NO_PERMITTED_EVIDENCE"
    assert no_perm["abstention_type"] == "NO_PERMITTED_EVIDENCE"

    # 5. GENERATION_PARSE_ERROR
    svc._provider = _FakeProvider("NOT VALID JSON")
    parse_err = svc.ask("Khu vực nào có nguy cơ ô nhiễm cao?")
    assert parse_err["reason_code"] == "GENERATION_PARSE_ERROR"

    # 6. INVALID_CITATION_ID
    svc._provider = _FakeProvider(json.dumps({
        "answer": "Khu vực cuối nguồn hệ thống Hàm Giang có nguy cơ ô nhiễm cao.",
        "citations": [{"doc_id": sample_doc_id, "page_number": 39, "evidence_id": "FAKE_ID"}],
        "abstained": False,
        "abstention_reason": "",
        "evidence_supported": True,
    }, ensure_ascii=False))
    inv_res = svc.ask("Khu vực nào có nguy cơ ô nhiễm cao?")
    assert inv_res["reason_code"] == "INVALID_CITATION_ID"
    assert inv_res["trace"]["guard_observability"]["invalid_citation_ids"] == ["FAKE_ID"]
