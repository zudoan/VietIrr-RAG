from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from viirr_api.conversation_store import ConversationState


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", (text or "").replace("đ", "d").replace("Đ", "D"))
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(stripped.lower().split())


@dataclass(frozen=True)
class ResolutionResult:
    resolved_query: str
    context_used: bool
    topic_switched: bool
    clarification_question: str | None = None
    next_active_doc_id: str | None = None
    next_active_doc_title: str | None = None
    next_active_entity: str | None = None
    next_active_topic: str | None = None


_RESET_RE = re.compile(
    r"^(?:lam\s+moi(?:\s+hoi\s+thoai)?|bat\s+dau\s+lai|xoa\s+ngu\s+canh|quen\s+ngu\s+canh(?:\s+cu)?|hoi\s+thoai\s+moi|reset(?:\s+hoi\s+thoai)?)\s*[.!?]*$"
)
_SWITCH_RE = re.compile(
    r"^(?:thoi\s+)?(?:chuyen\s+(?:chu\s+de\s+)?sang|doi\s+sang|doi\s+chu\s+de(?:\s+sang)?|sang\s+chu\s+de|bo\s+qua(?:\s+cai\s+truoc)?|hoi\s+ve|tim\s+hieu\s+ve|tra\s+cuu\s+ve|quay\s+sang)\s+(.+)$"
)
_AMBIGUOUS_MULTI_RE = re.compile(
    r"\b(?:"
    r"(?:hai|2)\s+(?:cong|ho(?:\s+chua)?|tram(?:\s+bom)?|tai\s+lieu|van\s+ban|cong\s+trinh|kenh|dap|phuong\s+an|doi\s+tuong|cai|ben|noi)\s+(?:do|nay|kia)"
    r"|ca\s+(?:hai|2)(?:\s+(?:cong|ho(?:\s+chua)?|tram(?:\s+bom)?|tai\s+lieu|van\s+ban|cong\s+trinh|kenh|dap|cai)(?:\s+(?:do|nay|kia))?)?"
    r"|(?:nhung|cac)\s+(?:cong|ho(?:\s+chua)?|tram(?:\s+bom)?|tai\s+lieu|van\s+ban|cong\s+trinh)\s+(?:do|nay|tren|vua\s+roi)"
    r"|(?:cong|ho|tram)\s+(?:do|nay)\s+(?:va|voi)\s+(?:cong|ho|tram)\s+(?:kia|do)"
    r")\b"
)
_DOC_PRONOUN_RE = re.compile(
    r"\b(?:trong\s+do|tai\s+lieu\s+(?:do|nay|tren)|van\s+ban\s+(?:do|nay|tren|vua\s+tim)|quy\s+trinh\s+(?:do|nay)|quyet\s+dinh\s+(?:do|nay)|bao\s+cao\s+(?:do|nay)|ban\s+tin\s+(?:do|nay))\b"
)
_ENTITY_PRONOUN_RE = re.compile(
    r"\b(?:no|cong\s+(?:do|nay)|ho\s+(?:do|nay)|tram\s+(?:do|nay)|dap\s+(?:do|nay)|kenh\s+(?:do|nay)|luu\s+vuc\s+(?:do|nay)|he\s+thong\s+(?:do|nay)|cong\s+trinh\s+(?:do|nay))\b"
)
_PRIOR_ANSWER_REF_RE = re.compile(
    r"\b(?:cau\s+tra\s+loi\s+(?:truoc|vua\s+roi)|nhu\s+ban\s+(?:vua\s+)?(?:noi|tra\s+loi|neu)|dua\s+vao\s+cau\s+tra\s+loi|theo\s+ban\s+vua\s+noi)\b"
)
_SHORT_FOLLOWUP_RE = re.compile(r"^(?:con|vay|the|neu|con\s+ve)\b")


_ENTITY_PATTERNS = (
    r"([cC]ống\s+[A-ZÀ-Ỹ][\wÀ-ỹ-]*(?:\s+[A-ZÀ-Ỹ][\wÀ-ỹ-]*){0,3})",
    r"([tT]rạm(?:\s+[bB]ơm)?\s+[A-ZÀ-Ỹ][\wÀ-ỹ-]*(?:\s+[A-ZÀ-Ỹ][\wÀ-ỹ-]*){0,3})",
    r"([hH]ồ(?:\s+[cC]hứa)?\s+[A-ZÀ-Ỹ][\wÀ-ỹ-]*(?:\s+[A-ZÀ-Ỹ][\wÀ-ỹ-]*){0,3})",
    r"([đĐ]ập\s+[A-ZÀ-Ỹ][\wÀ-ỹ-]*(?:\s+[A-ZÀ-Ỹ][\wÀ-ỹ-]*){0,3})",
    r"([kK]ênh\s+[A-ZÀ-Ỹ][\wÀ-ỹ-]*(?:\s+[A-ZÀ-Ỹ][\wÀ-ỹ-]*){0,3})",
    r"([hH]ệ\s+thống(?:\s+[tT]hủy\s+[lL]ợi)?\s+[A-ZÀ-Ỹ][\wÀ-ỹ-]*(?:\s+[A-ZÀ-Ỹ][\wÀ-ỹ-]*){0,4})",
    r"([lL]ưu\s+vực\s+sông\s+[A-ZÀ-Ỹ][\wÀ-ỹ-]*(?:\s+[A-ZÀ-Ỹ][\wÀ-ỹ-]*){0,3})",
    r"([tT]ỉnh\s+[A-ZÀ-Ỹ][\wÀ-ỹ-]*(?:\s+[A-ZÀ-Ỹ][\wÀ-ỹ-]*){0,2})",
    r"([hH]uyện\s+[A-ZÀ-Ỹ][\wÀ-ỹ-]*(?:\s+[A-ZÀ-Ỹ][\wÀ-ỹ-]*){0,2})",
)


def _has_explicit_named_doc_switch(raw: str, folded: str, active_doc_title: str | None) -> bool:
    """Detect explicit reference to a different named document or forecast date/year."""
    if not active_doc_title:
        return False
    active_folded = _fold(active_doc_title)
    doc_ref = re.search(
        r"\b(?:[bB]áo\s+cáo|[bB]ản\s+tin|[qQ]uyết\s+định|[qQ]uy\s+trình|[hH]ồ\s+sơ)\s+([A-Z0-9][\wÀ-ỹ-]*(?:\s+[A-Z0-9][\wÀ-ỹ-]*){0,4})",
        raw,
    )
    if doc_ref:
        ref_folded = _fold(doc_ref.group(1))
        if ref_folded and ref_folded not in {"do", "nay", "tren", "nao", "gi", "vua tim"} and ref_folded not in active_folded:
            return True
    for year_match in re.finditer(r"\b(?:nam|ngay\s+\d{1,2}/\d{1,2}/)(\d{4})\b", folded):
        if year_match.group(1) not in active_folded:
            return True
    return False


def extract_all_entity_hints(question: str) -> list[str]:
    found: list[str] = []
    seen_folded: set[str] = set()
    for pat in _ENTITY_PATTERNS:
        for m in re.finditer(pat, question):
            ent = m.group(1).strip(" ?.,;:")
            f = _fold(ent)
            if f and f not in seen_folded and not _ENTITY_PRONOUN_RE.fullmatch(f):
                seen_folded.add(f)
                found.append(ent)
    return found


def extract_entity_hint(question: str) -> str | None:
    entities = extract_all_entity_hints(question)
    return entities[0] if entities else None


def _replace_doc_pronoun(raw: str, anchor: str) -> str:
    """Replace Vietnamese document anaphora inline with ``anchor`` without noisy parentheticals."""
    patterns = (
        (r"\btrong\s+đó\b", f"trong {anchor}"),
        (r"\b(?:tài\s+liệu|văn\s+bản|quy\s+trình|quyết\s+định|báo\s+cáo|bản\s+tin)\s+(?:đó|này|trên|vừa\s+tìm)\b", anchor),
    )
    for pat, repl in patterns:
        updated, count = re.subn(pat, lambda _m: repl, raw, count=1, flags=re.IGNORECASE)
        if count > 0:
            return updated
    return f"{raw} trong {anchor}"


def _replace_entity_pronoun(raw: str, ent_anchor: str, doc_title: str | None = None) -> str:
    """Replace Vietnamese entity pronouns inline with ``ent_anchor`` (and doc context if distinct)."""
    replacement = (
        f"{ent_anchor} trong {doc_title}"
        if doc_title and _fold(ent_anchor) not in _fold(doc_title)
        else ent_anchor
    )
    patterns = (
        r"\b(?:cống|hồ(?:\s+chứa)?|trạm(?:\s+bơm)?|đập|kênh|lưu\s+vực|hệ\s+thống|công\s+trình)\s+(?:đó|này)\b",
        r"\bnó\b",
    )
    for pat in patterns:
        updated, count = re.subn(pat, lambda _m: replacement, raw, count=1, flags=re.IGNORECASE)
        if count > 0:
            return updated
    return f"{replacement}: {raw}"


def resolve_conversational_query(question: str, state: ConversationState | None) -> ResolutionResult:
    """Resolve follow-up references using structured active state only.

    Note: Prior assistant answers in ``state.turns`` are NEVER used as factual proof
    or injected into ``resolved_query``.
    """
    raw = (question or "").strip()
    folded = _fold(raw)

    # 0. Explicit conversation reset command
    if _RESET_RE.match(folded):
        return ResolutionResult(
            resolved_query=raw,
            context_used=False,
            topic_switched=True,
            clarification_question=(
                "Đã làm mới ngữ cảnh hội thoại. Vui lòng nhập câu hỏi hoặc tên công trình, tài liệu bạn muốn tra cứu."
            ),
            next_active_doc_id=None,
            next_active_doc_title=None,
            next_active_entity=None,
            next_active_topic=None,
        )

    # 1. Explicit topic switch ("Thôi chuyển sang cống Hàm Giang")
    sw = _SWITCH_RE.match(folded)
    if sw:
        new_topic_raw = re.sub(
            r"^(?:thôi\s+)?(?:chuyển\s+(?:chủ\s+đề\s+)?sang|đổi\s+sang|đổi\s+chủ\s+đề(?:\s+sang)?|sang\s+chủ\s+đề|bỏ\s+qua(?:\s+cái\s+trước)?|hỏi\s+về|tìm\s+hiểu\s+về|tra\s+cứu\s+về|quay\s+sang)\s+",
            "",
            raw,
            flags=re.IGNORECASE,
        ).strip()
        if _AMBIGUOUS_MULTI_RE.search(_fold(new_topic_raw)) and len(extract_all_entity_hints(new_topic_raw)) < 2:
            return ResolutionResult(
                resolved_query=new_topic_raw,
                context_used=False,
                topic_switched=True,
                clarification_question=(
                    "Câu hỏi đang nhắc tới nhiều đối tượng ('hai cống/hồ/tài liệu đó') nhưng chưa rõ cụ thể tên nào. "
                    "Vui lòng nêu rõ tên hai công trình hoặc hai tài liệu cần đối chiếu."
                ),
                next_active_doc_id=None,
                next_active_doc_title=None,
                next_active_entity=None,
                next_active_topic=None,
            )
        ent = extract_entity_hint(new_topic_raw) or new_topic_raw
        return ResolutionResult(
            resolved_query=new_topic_raw,
            context_used=False,
            topic_switched=True,
            next_active_doc_id=None,
            next_active_doc_title=None,
            next_active_entity=ent,
            next_active_topic=new_topic_raw,
        )

    all_entities = extract_all_entity_hints(raw)

    # 2. Ambiguous multi-entity reference ("So sánh hai cống đó", "cả hai")
    if _AMBIGUOUS_MULTI_RE.search(folded) and len(all_entities) < 2:
        return ResolutionResult(
            resolved_query=raw,
            context_used=False,
            topic_switched=False,
            clarification_question=(
                "Câu hỏi đang nhắc tới nhiều đối tượng ('hai cống/hồ/tài liệu đó' hoặc 'cả hai') nhưng chưa rõ cụ thể tên nào. "
                "Vui lòng nêu rõ tên hai công trình hoặc hai tài liệu cần đối chiếu."
            ),
            next_active_doc_id=state.active_doc_id if state else None,
            next_active_doc_title=state.active_doc_title if state else None,
            next_active_entity=state.active_entity if state else None,
            next_active_topic=state.active_topic if state else None,
        )

    if state is None or (not state.active_doc_title and not state.active_entity and not state.active_topic):
        # No prior conversation state: if query itself relies on pronoun or prior-answer ref, ask clarification
        if (
            _DOC_PRONOUN_RE.search(folded)
            or _ENTITY_PRONOUN_RE.search(folded)
            or _PRIOR_ANSWER_REF_RE.search(folded)
            or (_SHORT_FOLLOWUP_RE.match(folded) and len(folded.split()) <= 6)
        ):
            return ResolutionResult(
                resolved_query=raw,
                context_used=False,
                topic_switched=False,
                clarification_question=(
                    "Chưa có ngữ cảnh hội thoại trước đó cho tham chiếu này. "
                    "Vui lòng nêu rõ tên công trình, trạm, hoặc tài liệu bạn muốn tra cứu."
                ),
            )
        return ResolutionResult(
            resolved_query=raw,
            context_used=False,
            topic_switched=False,
            next_active_entity=all_entities[0] if all_entities else None,
            next_active_topic=raw,
        )

    new_entity = all_entities[0] if all_entities else None
    anchor = state.active_doc_title or state.active_entity or state.active_topic

    # 3. Document-anchored follow-up ("Trong đó...", "Trong tài liệu đó...") takes precedence over implicit entity switch
    if _DOC_PRONOUN_RE.search(folded) and anchor:
        resolved = _replace_doc_pronoun(raw, anchor)
        return ResolutionResult(
            resolved_query=resolved,
            context_used=True,
            topic_switched=False,
            next_active_doc_id=state.active_doc_id,
            next_active_doc_title=state.active_doc_title,
            next_active_entity=new_entity or state.active_entity,
            next_active_topic=state.active_topic,
        )

    # 4. Check if new question is already self-contained (explicitly names a new entity or document)
    has_doc_num = bool(re.search(r"\b\d{1,4}/[a-z0-9-]+\b", folded))
    has_named_doc_switch = _has_explicit_named_doc_switch(raw, folded, state.active_doc_title)
    if (
        (new_entity and _fold(new_entity) != _fold(state.active_entity or ""))
        or has_doc_num
        or has_named_doc_switch
        or len(all_entities) >= 2
    ):
        return ResolutionResult(
            resolved_query=raw,
            context_used=False,
            topic_switched=True,
            next_active_doc_id=None,
            next_active_doc_title=None,
            next_active_entity=new_entity,
            next_active_topic=raw,
        )

    # 5. If user references prior assistant answer ("như bạn vừa nói"), re-anchor on active entity/doc for fresh corpus retrieval
    if _PRIOR_ANSWER_REF_RE.search(folded):
        verify_anchor = state.active_entity or state.active_doc_title or state.active_topic
        if verify_anchor:
            resolved = f"{raw} (Kiểm chứng lại từ tài liệu/đối tượng: {verify_anchor})"
            return ResolutionResult(
                resolved_query=resolved,
                context_used=True,
                topic_switched=False,
                next_active_doc_id=state.active_doc_id,
                next_active_doc_title=state.active_doc_title,
                next_active_entity=state.active_entity,
                next_active_topic=state.active_topic,
            )

    # 6. Resolve entity pronoun / omitted-entity follow-up using active state (never prior assistant answer!)
    if _ENTITY_PRONOUN_RE.search(folded) and (state.active_entity or state.active_doc_title):
        ent_anchor = state.active_entity or state.active_doc_title or ""
        resolved = _replace_entity_pronoun(raw, ent_anchor, state.active_doc_title if state.active_entity else None)
        return ResolutionResult(
            resolved_query=resolved,
            context_used=True,
            topic_switched=False,
            next_active_doc_id=state.active_doc_id,
            next_active_doc_title=state.active_doc_title,
            next_active_entity=state.active_entity,
            next_active_topic=state.active_topic,
        )

    if _SHORT_FOLLOWUP_RE.match(folded) and len(folded.split()) <= 8 and anchor:
        if state.active_entity and state.active_doc_title and _fold(state.active_entity) not in _fold(state.active_doc_title):
            short_anchor = f"{state.active_entity} ({state.active_doc_title})"
        else:
            short_anchor = anchor
        resolved = f"{short_anchor}: {raw}"
        return ResolutionResult(
            resolved_query=resolved,
            context_used=True,
            topic_switched=False,
            next_active_doc_id=state.active_doc_id,
            next_active_doc_title=state.active_doc_title,
            next_active_entity=state.active_entity,
            next_active_topic=state.active_topic,
        )

    return ResolutionResult(
        resolved_query=raw,
        context_used=False,
        topic_switched=False,
        next_active_doc_id=state.active_doc_id,
        next_active_doc_title=state.active_doc_title,
        next_active_entity=new_entity or state.active_entity,
        next_active_topic=raw,
    )
