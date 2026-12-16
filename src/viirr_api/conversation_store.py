from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_HEX_CHARS = frozenset("0123456789abcdef")


@dataclass(frozen=True)
class ConversationState:
    conversation_id: str
    session_token: str
    active_doc_id: str | None
    active_doc_title: str | None
    active_entity: str | None
    active_topic: str | None
    turns: list[dict[str, Any]]


class ConversationStore:
    """Minimal local SQLite store for isolated multi-turn conversation state."""

    def __init__(self, db_path: Path, *, max_turns: int = 12):
        self.db_path = db_path
        self.max_turns = max_turns
        self._lock = threading.Lock()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    conversation_id TEXT PRIMARY KEY,
                    session_token TEXT NOT NULL,
                    active_doc_id TEXT,
                    active_doc_title TEXT,
                    active_entity TEXT,
                    active_topic TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    message_id TEXT PRIMARY KEY,
                    conversation_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    resolved_query TEXT,
                    response_type TEXT,
                    doc_ids_json TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(conversation_id) REFERENCES conversations(conversation_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, created_at);
                """
            )
            cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(messages)").fetchall()}
            if "citations_json" not in cols:
                conn.execute("ALTER TABLE messages ADD COLUMN citations_json TEXT")
            if "document_results_json" not in cols:
                conn.execute("ALTER TABLE messages ADD COLUMN document_results_json TEXT")

    @staticmethod
    def _compact_citations(citations: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
        compact: list[dict[str, Any]] = []
        for item in citations or []:
            if not isinstance(item, dict):
                continue
            compact.append(
                {
                    "document_id": str(item.get("document_id") or ""),
                    "page_number": int(item.get("page_number") or 1),
                    "evidence_id": str(item.get("evidence_id") or ""),
                    "title": str(item.get("title") or ""),
                    "viewer_url": item.get("viewer_url"),
                    "provenance_status": str(item.get("provenance_status") or "PDF_UNAVAILABLE"),
                    "unit_type": str(item.get("unit_type") or ""),
                    "source_agency": str(item.get("source_agency") or ""),
                }
            )
        return compact

    @staticmethod
    def _compact_document_results(document_results: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
        compact: list[dict[str, Any]] = []
        for item in document_results or []:
            if not isinstance(item, dict):
                continue
            compact.append(
                {
                    "doc_id": str(item.get("doc_id") or ""),
                    "title": str(item.get("title") or ""),
                    "year": item.get("year"),
                    "category": item.get("category"),
                    "document_family": item.get("document_family"),
                    "page_count": item.get("page_count"),
                    "match_reason": item.get("match_reason"),
                    "viewer_url": item.get("viewer_url"),
                    "public_pdf_accessible": item.get("public_pdf_accessible"),
                }
            )
        return compact

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _hash_token(session_token: str) -> str:
        return hashlib.sha256(session_token.encode("utf-8")).hexdigest()

    @classmethod
    def _require_valid_token(cls, session_token: str | None) -> str:
        if not isinstance(session_token, str) or not session_token.strip():
            raise PermissionError("Valid session token is required.")
        return session_token

    @classmethod
    def _verify_token(cls, stored_token_hash: str | None, session_token: str | None) -> None:
        token = cls._require_valid_token(session_token)
        if (
            not isinstance(stored_token_hash, str)
            or len(stored_token_hash) != 64
            or not all(ch in _HEX_CHARS for ch in stored_token_hash)
        ):
            raise PermissionError("Session token is missing or invalid for this conversation.")
        provided_hash = cls._hash_token(token)
        if not hmac.compare_digest(stored_token_hash, provided_hash):
            raise PermissionError("Session token mismatch for conversation.")

    def create_conversation(self, session_token: str | None = None) -> tuple[str, str]:
        cid = str(uuid.uuid4())
        tok = (
            session_token
            if isinstance(session_token, str) and session_token.strip()
            else secrets.token_urlsafe(24)
        )
        tok_hash = self._hash_token(tok)
        now = self._now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO conversations (conversation_id, session_token, created_at, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (cid, tok_hash, now, now),
            )
        return cid, tok

    def get_state(self, conversation_id: str, session_token: str | None = None) -> ConversationState:
        self._require_valid_token(session_token)
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM conversations WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"Conversation not found: {conversation_id}")
            self._verify_token(row["session_token"], session_token)
            msgs = conn.execute(
                """
                SELECT message_id, role, content, resolved_query, response_type, doc_ids_json,
                       citations_json, document_results_json, created_at
                FROM messages
                WHERE conversation_id = ?
                ORDER BY rowid DESC
                LIMIT ?
                """,
                (conversation_id, self.max_turns * 2),
            ).fetchall()
            turns = []
            for m in reversed(msgs):
                turns.append(
                    {
                        "message_id": m["message_id"],
                        "role": m["role"],
                        "content": m["content"],
                        "resolved_query": m["resolved_query"],
                        "response_type": m["response_type"],
                        "doc_ids": json.loads(m["doc_ids_json"] or "[]"),
                        "citations": json.loads(m["citations_json"] or "[]"),
                        "document_results": json.loads(m["document_results_json"] or "[]"),
                        "created_at": m["created_at"],
                    }
                )
            return ConversationState(
                conversation_id=row["conversation_id"],
                session_token="",
                active_doc_id=row["active_doc_id"],
                active_doc_title=row["active_doc_title"],
                active_entity=row["active_entity"],
                active_topic=row["active_topic"],
                turns=turns,
            )

    def append_turn(
        self,
        *,
        conversation_id: str,
        session_token: str | None = None,
        user_question: str,
        resolved_query: str | None,
        assistant_answer: str,
        response_type: str,
        doc_ids: list[str],
        active_doc_id: str | None,
        active_doc_title: str | None,
        active_entity: str | None,
        active_topic: str | None,
        citations: list[dict[str, Any]] | None = None,
        document_results: list[dict[str, Any]] | None = None,
    ) -> str:
        self._require_valid_token(session_token)
        user_mid = str(uuid.uuid4())
        asst_mid = str(uuid.uuid4())
        now = self._now()
        compact_cits_json = json.dumps(self._compact_citations(citations), ensure_ascii=False)
        compact_docs_json = json.dumps(self._compact_document_results(document_results), ensure_ascii=False)
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT session_token FROM conversations WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"Conversation not found: {conversation_id}")
            self._verify_token(row["session_token"], session_token)
            conn.execute(
                """
                INSERT INTO messages (message_id, conversation_id, role, content, resolved_query, response_type, doc_ids_json, citations_json, document_results_json, created_at)
                VALUES (?, ?, 'user', ?, ?, NULL, '[]', '[]', '[]', ?)
                """,
                (user_mid, conversation_id, user_question, resolved_query, now),
            )
            conn.execute(
                """
                INSERT INTO messages (message_id, conversation_id, role, content, resolved_query, response_type, doc_ids_json, citations_json, document_results_json, created_at)
                VALUES (?, ?, 'assistant', ?, NULL, ?, ?, ?, ?, ?)
                """,
                (
                    asst_mid,
                    conversation_id,
                    assistant_answer[:2000],
                    response_type,
                    json.dumps(doc_ids, ensure_ascii=False),
                    compact_cits_json,
                    compact_docs_json,
                    now,
                ),
            )
            conn.execute(
                """
                UPDATE conversations
                SET active_doc_id = ?, active_doc_title = ?, active_entity = ?, active_topic = ?, updated_at = ?
                WHERE conversation_id = ?
                """,
                (active_doc_id, active_doc_title, active_entity, active_topic, now, conversation_id),
            )
            # Retention: prune old messages beyond max_turns * 2
            conn.execute(
                """
                DELETE FROM messages
                WHERE conversation_id = ? AND rowid NOT IN (
                    SELECT rowid FROM messages WHERE conversation_id = ? ORDER BY rowid DESC LIMIT ?
                )
                """,
                (conversation_id, conversation_id, self.max_turns * 2),
            )
        return asst_mid

    def clear_conversation(self, conversation_id: str, session_token: str | None = None) -> None:
        self._require_valid_token(session_token)
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT session_token FROM conversations WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"Conversation not found: {conversation_id}")
            self._verify_token(row["session_token"], session_token)
            conn.execute("DELETE FROM messages WHERE conversation_id = ?", (conversation_id,))
            conn.execute(
                """
                UPDATE conversations
                SET active_doc_id = NULL, active_doc_title = NULL, active_entity = NULL, active_topic = NULL, updated_at = ?
                WHERE conversation_id = ?
                """,
                (self._now(), conversation_id),
            )
