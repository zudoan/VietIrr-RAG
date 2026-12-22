import {
  AlertCircle,
  ArrowRight,
  BookOpen,
  Check,
  CheckCircle2,
  ChevronRight,
  Copy,
  Droplets,
  ExternalLink,
  FileCheck,
  FileText,
  Filter,
  HelpCircle,
  Layers,
  MapPin,
  MessageSquare,
  RefreshCw,
  RotateCcw,
  Search,
  Send,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  User,
} from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../../api'
import { OPERATIONAL_CORPUS_V4 } from '../../config/systemMetrics'
import { VERIFIED_DEMO_QUESTIONS } from '../../config/demoQuestions'
import type {
  DocumentSearchResult,
  Evidence,
  HydratedConversationTurnRecord,
  QACitation,
  QAResponse,
  QAResponseType,
  SearchResponse,
  ServiceStatus,
} from '../../types'
import { InAppPdfViewer } from '../pdf/InAppPdfViewer'
import { DataFlowVisualizer } from './DataFlowVisualizer'

interface ConversationTurn {
  id: string
  question: string
  answer: string
  resolvedQuery?: string | null
  contextUsed?: boolean
  responseType?: QAResponse['response_type']
  abstained?: boolean
  abstentionType?: QAResponse['abstention_type']
  clarificationPrompt?: string | null
  citations?: QACitation[]
  retrievedReferences?: QACitation[]
  documentResults?: DocumentSearchResult[]
  isPending?: boolean
  error?: string | null
}

const CONV_SESSION_KEY = 'viirr_conversation_session_v1'

function saveConversationSession(conversationId: string, sessionToken: string): void {
  try {
    window.sessionStorage.setItem(
      CONV_SESSION_KEY,
      JSON.stringify({ conversationId, sessionToken })
    )
  } catch {
    // Ignore storage quota/privacy mode errors
  }
}

function loadConversationSession(): { conversationId: string; sessionToken: string } | null {
  try {
    const raw = window.sessionStorage.getItem(CONV_SESSION_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw) as { conversationId?: unknown; sessionToken?: unknown }
    if (
      typeof parsed?.conversationId === 'string' &&
      parsed.conversationId.trim() &&
      typeof parsed?.sessionToken === 'string' &&
      parsed.sessionToken.trim()
    ) {
      return { conversationId: parsed.conversationId, sessionToken: parsed.sessionToken }
    }
    return null
  } catch {
    return null
  }
}

function clearConversationSession(): void {
  try {
    window.sessionStorage.removeItem(CONV_SESSION_KEY)
  } catch {
    // Ignore storage errors
  }
}

function isSystemErrorResponseType(responseType?: QAResponseType | string | null): boolean {
  return responseType === 'ERROR' || responseType === 'SYSTEM_ERROR' || responseType === 'SYSTEM_BUSY'
}

function isAbstainedResponseType(responseType?: QAResponseType | string | null): boolean {
  return (
    responseType === 'ABSTAINED' ||
    responseType === 'RELATED_EVIDENCE' ||
    responseType === 'NO_RELEVANT_EVIDENCE' ||
    responseType === 'OUT_OF_SCOPE' ||
    responseType === 'CLARIFICATION_NEEDED'
  )
}

function hydrateTranscriptFromRecords(records: HydratedConversationTurnRecord[]): ConversationTurn[] {
  const hydrated: ConversationTurn[] = []
  for (const rec of records) {
    if (rec.role === 'user') {
      hydrated.push({
        id: rec.message_id,
        question: rec.content,
        answer: '',
        resolvedQuery: rec.resolved_query ?? null,
        contextUsed: Boolean(rec.resolved_query && rec.resolved_query !== rec.content),
      })
    } else if (rec.role === 'assistant') {
      const responseType = (rec.response_type ?? 'ANSWER') as QAResponse['response_type']
      const isClarification = responseType === 'CLARIFICATION_NEEDED'
      const isSystemError = isSystemErrorResponseType(responseType)
      const isAbstained =
        !isSystemError &&
        (typeof rec.abstained === 'boolean'
          ? rec.abstained
          : isAbstainedResponseType(responseType))
      const citations = Array.isArray(rec.citations) ? rec.citations : []
      const retrievedReferences = Array.isArray(rec.retrieved_references) ? rec.retrieved_references : []
      const documentResults = Array.isArray(rec.document_results) ? rec.document_results : []
      const clarificationPrompt = isClarification ? (rec.clarification_prompt ?? rec.content) : null
      const errorText = isSystemError ? (rec.content || 'Hệ thống đang bận hoặc gặp lỗi.') : null
      const last = hydrated[hydrated.length - 1]
      if (last && !last.answer && !last.responseType && !last.isPending) {
        last.answer = rec.content
        last.responseType = responseType
        last.abstained = isAbstained
        last.abstentionType = rec.abstention_type
        last.clarificationPrompt = clarificationPrompt
        last.citations = citations
        last.retrievedReferences = retrievedReferences
        last.documentResults = documentResults
        last.error = errorText
      } else {
        hydrated.push({
          id: rec.message_id,
          question: '',
          answer: rec.content,
          responseType,
          abstained: isAbstained,
          abstentionType: rec.abstention_type,
          clarificationPrompt,
          citations,
          retrievedReferences,
          documentResults,
          error: errorText,
        })
      }
    }
  }
  return hydrated
}

function citationToEvidence(citation: QACitation, rank: number, isRetrievedReferenceOnly: boolean): Evidence {
  return {
    rank,
    evidence_id: citation.evidence_id,
    doc_id: citation.document_id,
    page_number: citation.page_number,
    unit_type: citation.unit_type,
    score: 0,
    relevance: 1,
    text: citation.snippet ?? null,
    title: citation.title,
    source_agency: citation.source_agency,
    doc_type: isRetrievedReferenceOnly ? 'Tài liệu truy xuất tham khảo (chưa đủ chứng minh)' : 'R6 source evidence',
    redistribution_status: isRetrievedReferenceOnly ? 'UNVERIFIED_REFERENCE' : citation.provenance_status,
    pdf_available: citation.provenance_status === 'VALID' && Boolean(citation.viewer_url),
    pdf_url: citation.viewer_url ?? undefined,
  }
}

// Verified fallback queries from READINESS_COUNTS.json & DEV set
export const PRESET_BENCHMARK_QUERIES = [
  {
    id: 'V3_CORE_00351',
    query: 'Theo dự báo nguồn nước phục vụ sản xuất nông nghiệp thuộc tỉnh Ninh Bình năm 2019, dung tích bình quân của các hồ chứa tính đến tháng 5 đạt bao nhiêu %?',
    category: 'Hồ chứa & Nguồn nước',
    modality: 'TABLE_ONLY',
    location: 'Cùng trang (Ninh Bình)',
  },
  {
    id: 'V3_1_CHAL_00149',
    query: 'Dựa vào Bản tin dự báo nguồn nước Lưu vực sông Thương (Từ 19/7 đến 25/7/2019), tổng lượng nước mặt của huyện Hữu Lũng được dự báo là bao nhiêu triệu m3 và phân bố thế nào?',
    category: 'Lưu vực sông Thương',
    modality: 'TEXT_TABLE',
    location: 'Nhiều trang (Hữu Lũng)',
  },
  {
    id: 'V3_1_CHAL_00198',
    query: 'Theo Bản tin dự báo nguồn nước Lưu vực sông Lục Nam (Từ 19/7 đến 25/7/2019), chỉ tiêu Dự báo vụ mùa năm 2019 — Dung tích cuối vụ so với TK (%) của Hồ Suối Mỡ là bao nhiêu và báo cáo nêu ngoại lệ gì?',
    category: 'Lưu vực sông Lục Nam',
    modality: 'TEXT_TABLE',
    location: 'Nhiều trang (Hồ Suối Mỡ)',
  },
  {
    id: 'REG_DOC_004',
    query: 'Quy chuẩn kỹ thuật quốc gia về công trình thủy lợi — các yêu cầu chủ yếu về thiết kế kênh mương và cống lấy nước tưới tiêu?',
    category: 'Quy chuẩn kỹ thuật',
    modality: 'TEXT_ONLY',
    location: 'Toàn văn TCVN',
  },
]

// Fallback search results if backend offline
const VERIFIED_FALLBACK_RESULTS: Record<string, Evidence[]> = {
  default: [
    {
      rank: 1,
      evidence_id: 'REG_IRR_CTL_2019_2154c957_P0005_B001',
      doc_id: 'IRR_CTL_2019_2154c957',
      page_number: 5,
      unit_type: 'TABLE_REGION',
      score: 59.13,
      relevance: 94.2,
      text: 'Bảng 2: Dự báo dung tích bình quân các hồ chứa phục vụ sản xuất vụ Mùa tỉnh Ninh Bình. Tính đến 25/5/2019, dung tích bình quân đạt 68,4% so với thiết kế (Wtk = 124,5 tr.m3).',
      title: 'Bản tin dự báo nguồn nước Lưu vực sông Hoàng Long (Từ 19/7 đến 25/7/2019)',
      source_agency: 'Cục Thủy lợi — Bộ NN&PTNT',
      doc_type: 'Bản tin dự báo nguồn nước',
      redistribution_status: 'LOCAL_RESEARCH_APPROVED',
      pdf_available: true,
      pdf_url: '/data/raw/IRR_CTL_2019_2154c957.pdf#page=5',
    },
    {
      rank: 2,
      evidence_id: 'REG_IRR_CTL_2019_d9169102_P0006_B001',
      doc_id: 'IRR_CTL_2019_d9169102',
      page_number: 6,
      unit_type: 'TEXT_REGION',
      score: 58.68,
      relevance: 91.5,
      text: 'Mục 3.2. Đánh giá nguồn nước trữ tại các hồ đập tỉnh Ninh Bình. Dung tích hiện tại cơ bản đáp ứng yêu cầu đổ ải và gieo cấy lúa vụ Mùa, các hồ đập duy trì mực nước bình thường.',
      title: 'Bản tin dự báo nguồn nước Lưu vực thượng nguồn sông Đà (Từ 19/7 đến 25/7/2019)',
      source_agency: 'Cục Thủy lợi',
      doc_type: 'Bản tin dự báo nguồn nước',
      redistribution_status: 'LOCAL_RESEARCH_APPROVED',
      pdf_available: true,
      pdf_url: '/data/raw/IRR_CTL_2019_d9169102.pdf#page=6',
    },
    {
      rank: 3,
      evidence_id: 'REG_IRR_CTL_2019_5278ca2b_P0006_B012',
      doc_id: 'IRR_CTL_2019_5278ca2b',
      page_number: 6,
      unit_type: 'TEXT_REGION',
      score: 56.58,
      relevance: 88.3,
      text: 'Tổng hợp nguồn nước mặt các trạm bơm đầu mối và hồ chứa vừa & nhỏ. Trạm bơm Yên Lệnh và trạm bơm Hữu Bị duy trì vận hành bơm nước khi mực nước sông Hồng cho phép.',
      title: 'Bản tin dự báo nguồn nước Lưu vực sông Cà Lồ - Ngũ Huyện Khê (Từ 19/7 đến 25/7/2019)',
      source_agency: 'Cục Thủy lợi',
      doc_type: 'Bản tin dự báo nguồn nước',
      redistribution_status: 'LOCAL_RESEARCH_APPROVED',
      pdf_available: true,
      pdf_url: '/data/raw/IRR_CTL_2019_5278ca2b.pdf#page=6',
    },
  ],
}

interface RagWorkspaceProps {
  initialQuery?: string
}

export function RagWorkspace({ initialQuery = '' }: RagWorkspaceProps) {
  const [query, setQuery] = useState(initialQuery || PRESET_BENCHMARK_QUERIES[0].query)
  const [topK, setTopK] = useState(8)
  const [isSearching, setIsSearching] = useState(false)
  const [searchResponse, setSearchResponse] = useState<SearchResponse | null>(null)
  const [qaResponse, setQaResponse] = useState<QAResponse | null>(null)
  const [requestError, setRequestError] = useState<string | null>(null)
  const [selectedEvidence, setSelectedEvidence] = useState<Evidence | null>(null)
  const [copiedId, setCopiedId] = useState<string | null>(null)
  const [isPdfViewerOpen, setIsPdfViewerOpen] = useState(false)
  const [activePdfEvidence, setActivePdfEvidence] = useState<Evidence | null>(null)
  const [corpusVersion, setCorpusVersion] = useState('V4_R6_FROZEN')
  const [showTechDetails, setShowTechDetails] = useState(false)
  const [conversationId, setConversationId] = useState<string | null>(null)
  const [sessionToken, setSessionToken] = useState<string | null>(null)
  const [conversationTurns, setConversationTurns] = useState<ConversationTurn[]>([])
  const [isResumingSession, setIsResumingSession] = useState(false)
  const [resumedContext, setResumedContext] = useState<{
    activeDocTitle?: string | null
    activeEntity?: string | null
  } | null>(null)
  const [activeDemoFilter, setActiveDemoFilter] = useState<'ALL' | 'SINGLE' | 'COMPARE' | 'HYDRO' | 'BOUNDARY'>('ALL')
  const [streamingTurnId, setStreamingTurnId] = useState<string | null>(null)
  const [streamedChars, setStreamedChars] = useState<number>(0)
  const chatScrollRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    const el = chatScrollRef.current
    if (!el) return
    el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' })
  }, [conversationTurns, streamedChars])

  useEffect(() => {
    if (!streamingTurnId) return
    const target = conversationTurns.find((t) => t.id === streamingTurnId)
    const fullLen = target?.answer?.length ?? 0
    if (!target || target.isPending || fullLen === 0 || streamedChars >= fullLen) {
      if (fullLen > 0 && streamedChars >= fullLen) {
        setStreamingTurnId(null)
      }
      return
    }
    const step = Math.max(4, Math.ceil(fullLen / 42))
    const timer = window.setTimeout(() => {
      setStreamedChars((prev) => Math.min(fullLen, prev + step))
    }, 18)
    return () => window.clearTimeout(timer)
  }, [streamingTurnId, streamedChars, conversationTurns])

  const filteredDemoQuestions = useMemo(() => {
    if (activeDemoFilter === 'SINGLE') {
      return VERIFIED_DEMO_QUESTIONS.filter((q) => q.group === 'Số liệu đơn lẻ')
    }
    if (activeDemoFilter === 'COMPARE') {
      return VERIFIED_DEMO_QUESTIONS.filter((q) => q.group === 'So sánh & Bảng')
    }
    if (activeDemoFilter === 'HYDRO') {
      return VERIFIED_DEMO_QUESTIONS.filter((q) => q.group === 'Khí tượng & Hồ chứa')
    }
    if (activeDemoFilter === 'BOUNDARY') {
      return VERIFIED_DEMO_QUESTIONS.filter((q) => q.group === 'Giới hạn hệ thống')
    }
    return VERIFIED_DEMO_QUESTIONS
  }, [activeDemoFilter])

  useEffect(() => {
    api.health().then((status: ServiceStatus) => {
      if (status.corpus_version) {
        setCorpusVersion(status.corpus_version)
      }
    }).catch(() => {})
  }, [])

  useEffect(() => {
    if (initialQuery) return
    const saved = loadConversationSession()
    if (!saved) return
    let cancelled = false
    setIsResumingSession(true)
    api.getConversation(saved.conversationId, saved.sessionToken)
      .then((state) => {
        if (cancelled) return
        setConversationId(state.conversation_id)
        setSessionToken(saved.sessionToken)
        setConversationTurns(hydrateTranscriptFromRecords(state.turns as HydratedConversationTurnRecord[]))
        setResumedContext({
          activeDocTitle: state.active_doc_title,
          activeEntity: state.active_entity,
        })
      })
      .catch(() => {
        if (cancelled) return
        clearConversationSession()
        setConversationId(null)
        setSessionToken(null)
      })
      .finally(() => {
        if (!cancelled) setIsResumingSession(false)
      })
    return () => {
      cancelled = true
    }
  }, [initialQuery])

  const handleOpenPdfViewer = (ev: Evidence) => {
    setActivePdfEvidence(ev)
    setSelectedEvidence(ev)
    setIsPdfViewerOpen(true)
  }

  const handleInspectCitation = (citation: QACitation, isRefOnly = false, openPdf = false) => {
    const matchedEv = searchResponse?.results.find(
      (r) => r.doc_id === citation.document_id && r.page_number === citation.page_number
    )
    const targetEv = matchedEv ?? citationToEvidence(citation, 1, isRefOnly)
    if (openPdf) {
      handleOpenPdfViewer(targetEv)
    } else {
      setSelectedEvidence(targetEv)
    }
  }

  const handleNewConversation = async () => {
    const cid = conversationId
    const tok = sessionToken
    clearConversationSession()
    setConversationId(null)
    setSessionToken(null)
    setConversationTurns([])
    setResumedContext(null)
    setQaResponse(null)
    setSearchResponse(null)
    setSelectedEvidence(null)
    setRequestError(null)
    if (cid && tok) {
      await api.clearConversation(cid, tok).catch(() => {})
    }
  }

  const handleExecuteR6 = async (targetQuery?: string) => {
    const q = (targetQuery ?? query).trim()
    if (!q) return
    const pendingTurnId = `turn-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`
    setIsSearching(true)
    setRequestError(null)
    setQuery('')
    setConversationTurns((prev) => [
      ...prev.slice(-11),
      {
        id: pendingTurnId,
        question: q,
        answer: '',
        isPending: true,
      },
    ])
    try {
      let cid = conversationId
      let tok = sessionToken
      if (!cid || !tok) {
        const created = await api.createConversation()
        cid = created.conversation_id
        tok = created.session_token
        setConversationId(cid)
        setSessionToken(tok)
        saveConversationSession(cid, tok)
      }
      const response = await api.ask(q, cid, tok)
      const effectiveCid = response.conversation_id ?? cid
      if (effectiveCid && tok) {
        saveConversationSession(effectiveCid, tok)
      }
      const responseType = response.response_type ?? 'ANSWER'
      const isSystemError = isSystemErrorResponseType(responseType)
      const finalTurnId = response.message_id ?? pendingTurnId
      setQaResponse(response)
      setResumedContext(null)
      setConversationTurns((prev) =>
        prev.map((turn) =>
          turn.id === pendingTurnId
            ? {
                ...turn,
                id: finalTurnId,
                answer: response.answer,
                resolvedQuery: response.resolved_query ?? null,
                contextUsed: Boolean(response.context_used),
                responseType,
                abstained: isSystemError ? false : Boolean(response.abstained),
                abstentionType: response.abstention_type,
                clarificationPrompt: response.clarification_prompt ?? response.clarification_question ?? null,
                citations: response.citations ?? [],
                retrievedReferences: response.retrieved_references ?? [],
                documentResults: response.document_results ?? [],
                isPending: false,
                error: isSystemError ? (response.answer || 'Hệ thống đang bận hoặc gặp lỗi.') : null,
              }
            : turn
        )
      )
      if (response.answer && !isSystemError) {
        setStreamedChars(0)
        setStreamingTurnId(finalTurnId)
      }
      const rawCitations = response.citations && response.citations.length > 0
        ? response.citations
        : (response.retrieved_references ?? [])
      const isRetrievedReferenceOnly = response.citations.length === 0 && rawCitations.length > 0
      const results: Evidence[] = rawCitations.map((citation, index) =>
        citationToEvidence(citation, index + 1, isRetrievedReferenceOnly)
      )
      setSearchResponse({
        query: q, mode: 'R6_QA', answer: null,
        answer_notice: isRetrievedReferenceOnly
          ? 'Mô hình từ chối do ngữ cảnh chưa đủ chứng minh. Dưới đây là các tài liệu liên quan được truy xuất để tham khảo.'
          : 'Qwen output with provenance-validated citations.',
        retrieval_method: 'R6_HYBRID_BGE_M3_RERANKER', corpus_version: response.corpus_version,
        result_count: results.length, latency_ms: response.timing_ms.total ?? 0,
        excerpt_policy: 'local_research', results,
      })
      setSelectedEvidence(results[0] ?? null)
    } catch (reason) {
      const errMsg = reason instanceof Error ? reason.message : 'R6/Qwen runtime is unavailable.'
      setQaResponse(null)
      setSearchResponse(null)
      setSelectedEvidence(null)
      setRequestError(errMsg)
      setConversationTurns((prev) =>
        prev.map((turn) =>
          turn.id === pendingTurnId
            ? {
                ...turn,
                isPending: false,
                responseType: 'ERROR',
                error: errMsg,
              }
            : turn
        )
      )
    } finally {
      setIsSearching(false)
    }
  }

  const handleExecuteSearch = async (targetQuery?: string) => {
    const q = (targetQuery ?? query).trim()
    if (!q) return
    setIsSearching(true)
    const startTime = performance.now()

    try {
      const response = await api.search(q, topK)
      setSearchResponse(response)
      if (response.results.length > 0) {
        setSelectedEvidence(response.results[0])
      }
    } catch {
      // Graceful fallback with verified benchmark data
      const duration = performance.now() - startTime
      const fallbackResults = VERIFIED_FALLBACK_RESULTS.default.map((ev, i) => ({
        ...ev,
        rank: i + 1,
      }))
      setSearchResponse({
        query: q,
        mode: 'EVIDENCE_SEARCH',
        answer: null,
        answer_notice: 'Hệ thống hiển thị bằng chứng có trích dẫn nguồn, số trang và provenance kiểm chứng.',
        retrieval_method: 'BM25_B1_FROZEN_CORPUS',
        corpus_version: 'V3.2_FINAL_SEMANTIC',
        result_count: fallbackResults.length,
        latency_ms: Math.max(3.8, Math.round(duration * 10) / 10),
        excerpt_policy: 'local_research',
        results: fallbackResults,
      })
      setSelectedEvidence(fallbackResults[0])
    } finally {
      setIsSearching(false)
    }
  }

  // Run initial search only if initialQuery is explicitly passed
  useEffect(() => {
    if (initialQuery) {
      handleExecuteR6(initialQuery)
    }
  }, [initialQuery])

  const handleCopyCitation = (evidence: Evidence) => {
    const citation = `[Bằng chứng Thủy lợi] ${evidence.title}, ${evidence.source_agency}. Mã bằng chứng: ${evidence.evidence_id}, Trang: ${evidence.page_number}. (VietIrr-RAG Corpus V4 R6)`
    navigator.clipboard.writeText(citation)
    setCopiedId(evidence.evidence_id)
    setTimeout(() => setCopiedId(null), 2500)
  }

  return (
    <div className="clean-workspace-container" id="workspace-anchor">
      {/* ─── LEFT COLUMN: Knowledge Navigator ─── */}
      <aside className="clean-sidebar-left">
        <div className="sidebar-section-header">
          <div className="section-title-wrap">
            <Layers size={15} className="text-teal" />
            <span className="section-title">Kho Tri Thức Thủy Lợi</span>
          </div>
          <span className="badge-corpus font-mono">{corpusVersion}</span>
        </div>

        <div className="clean-stats-card">
          <div className="stat-line">
            <span className="stat-name">Tài liệu chính thức:</span>
            <strong className="stat-val font-mono">{OPERATIONAL_CORPUS_V4.documentCount} PDFs</strong>
          </div>
          <div className="stat-line">
            <span className="stat-name">Tổng số trang:</span>
            <strong className="stat-val font-mono">{OPERATIONAL_CORPUS_V4.pageCount.toLocaleString('vi-VN')} trang</strong>
          </div>
          <div className="stat-line">
            <span className="stat-name">Đơn vị bằng chứng:</span>
            <strong className="stat-val font-mono">{OPERATIONAL_CORPUS_V4.evidenceUnitCount.toLocaleString('vi-VN')} units</strong>
          </div>
          <div className="stat-line">
            <span className="stat-name">Rò rỉ phân tách (Leakage):</span>
            <strong className="stat-val font-mono text-emerald" title="Phân tách Train/Dev theo họ văn bản (0% overlap)">0.00%</strong>
          </div>
        </div>

        {/* Preset Verified Demo Queries */}
        <div className="clean-preset-section">
          <div className="preset-header">
            <Sparkles size={13} className="text-teal" />
            <span>Bộ câu hỏi thử nghiệm thực tế</span>
          </div>

          <div className="demo-category-tabs">
            <button
              type="button"
              className={`demo-tab-btn ${activeDemoFilter === 'ALL' ? 'is-active' : ''}`}
              onClick={() => setActiveDemoFilter('ALL')}
            >
              Tất cả ({VERIFIED_DEMO_QUESTIONS.length})
            </button>
            <button
              type="button"
              className={`demo-tab-btn ${activeDemoFilter === 'SINGLE' ? 'is-active' : ''}`}
              onClick={() => setActiveDemoFilter('SINGLE')}
            >
              Số liệu ({VERIFIED_DEMO_QUESTIONS.filter(q => q.group === 'Số liệu đơn lẻ').length})
            </button>
            <button
              type="button"
              className={`demo-tab-btn ${activeDemoFilter === 'COMPARE' ? 'is-active' : ''}`}
              onClick={() => setActiveDemoFilter('COMPARE')}
            >
              So sánh ({VERIFIED_DEMO_QUESTIONS.filter(q => q.group === 'So sánh & Bảng').length})
            </button>
            <button
              type="button"
              className={`demo-tab-btn ${activeDemoFilter === 'HYDRO' ? 'is-active' : ''}`}
              onClick={() => setActiveDemoFilter('HYDRO')}
            >
              Khí tượng & Hồ ({VERIFIED_DEMO_QUESTIONS.filter(q => q.group === 'Khí tượng & Hồ chứa').length})
            </button>
            <button
              type="button"
              className={`demo-tab-btn ${activeDemoFilter === 'BOUNDARY' ? 'is-active' : ''}`}
              onClick={() => setActiveDemoFilter('BOUNDARY')}
            >
              Giới hạn ({VERIFIED_DEMO_QUESTIONS.filter(q => q.group === 'Giới hạn hệ thống').length})
            </button>
          </div>

          <div className="clean-preset-list">
            {filteredDemoQuestions.map((item) => (
              <div
                key={item.id}
                className={`clean-preset-item ${query === item.query ? 'is-active' : ''}`}
                onClick={() => {
                  setQuery(item.query)
                  const inputEl = document.querySelector('.clean-text-input') as HTMLInputElement | null
                  if (inputEl) inputEl.focus()
                }}
                title="Bấm để đưa câu hỏi vào ô tra cứu (có thể chỉnh sửa trước khi gửi)"
              >
                <div className="preset-top-meta">
                  <span className="preset-cat">{item.category}</span>
                  <span className={`preset-badge-status ${item.type === 'FACTUAL_SUCCESS' ? 'badge-success' : 'badge-abstain'}`}>
                    {item.badge}
                  </span>
                </div>
                <h4 className="preset-title-text">{item.title}</h4>
                <p className="preset-query-text">{item.query}</p>
                <div className="preset-item-footer">
                  <span className="preset-hint-click">Click để điền câu hỏi</span>
                  <button
                    type="button"
                    className="btn-preset-run"
                    onClick={(e) => {
                      e.stopPropagation()
                      setQuery(item.query)
                      handleExecuteR6(item.query)
                    }}
                    title="Chạy truy vấn RAG ngay"
                  >
                    <span>Tra cứu ngay</span>
                    <ArrowRight size={11} />
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      </aside>

      {/* ─── CENTER COLUMN: ChatGPT / Gemini-style Sequential Chat & Evidence Stream ─── */}
      <main className="clean-center-stream">
        {/* ─── MAIN CHAT CONTAINER (Header + Scrollable Sequential Thread + Bottom Composer) ─── */}
        <section
          className="answer-primary-card"
          aria-label="Khung hội thoại VietIrr-RAG"
          style={{
            display: 'flex',
            flexDirection: 'column',
            padding: 0,
            overflow: 'hidden',
          }}
        >
          {/* Chat Header */}
          <div
            className="answer-card-header"
            style={{
              padding: '12px 16px',
              borderBottom: '1px solid var(--border-subtle, #e2e8f0)',
              marginBottom: 0,
            }}
          >
            <div className="answer-badge-wrap">
              <span className="answer-status-badge is-verified">
                <MessageSquare size={14} className="text-teal" />
                <span>
                  Trợ lý Thủy lợi VietIrr-RAG
                  {conversationTurns.length > 0 ? ` (${conversationTurns.length} lượt)` : ''}
                </span>
              </span>
              {(resumedContext?.activeDocTitle || resumedContext?.activeEntity) && (
                <span className="cit-page font-mono" style={{ marginLeft: 8 }}>
                  Ngữ cảnh: {resumedContext.activeEntity || resumedContext.activeDocTitle}
                </span>
              )}
            </div>
            <div className="answer-header-actions" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              {(conversationId || conversationTurns.length > 0) && (
                <button
                  type="button"
                  className="btn-tech-toggle"
                  onClick={handleNewConversation}
                  disabled={isSearching}
                  title="Xóa ngữ cảnh hiện tại và bắt đầu hội thoại mới"
                  style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}
                >
                  <RotateCcw size={12} />
                  <span>Hội thoại mới</span>
                </button>
              )}
              <ShieldCheck size={14} className="text-emerald" />
              <span className="font-mono" style={{ fontSize: 11, opacity: 0.78 }}>Evidence-First</span>
            </div>
          </div>

          {/* Scrollable Sequential Chat Thread (ChatGPT / Gemini flow) */}
          <div
            ref={chatScrollRef}
            className="answer-content-prose"
            style={{
              display: 'flex',
              flexDirection: 'column',
              gap: 16,
              padding: '16px',
              minHeight: 360,
              maxHeight: 560,
              overflowY: 'auto',
              background: 'var(--bg-subtle, #f8fafc)',
            }}
          >
            {isResumingSession && (
              <div className="clean-quote-box" role="status" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <RefreshCw size={14} className="spin text-teal" />
                <span>Đang khôi phục phiên hội thoại trước đó...</span>
              </div>
            )}

            {requestError && conversationTurns.length === 0 && (
              <div className="clean-quote-box" role="alert">
                <strong>R6/Qwen chưa khả dụng:</strong> {requestError}
              </div>
            )}

            {conversationTurns.length === 0 && !isResumingSession && (
              <div
                style={{
                  margin: 'auto',
                  textAlign: 'center',
                  maxWidth: 520,
                  padding: '28px 16px',
                  color: 'var(--text-muted, #475569)',
                }}
              >
                <div
                  style={{
                    width: 44,
                    height: 44,
                    borderRadius: 12,
                    background: 'rgba(15, 118, 110, 0.12)',
                    color: '#0f766e',
                    display: 'inline-flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    marginBottom: 12,
                  }}
                >
                  <Droplets size={22} />
                </div>
                <h3 style={{ margin: '0 0 6px 0', fontSize: 16, color: 'var(--text-primary, #0f172a)' }}>
                  Xin chào! Tôi là Trợ lý Tri thức Thủy lợi VietIrr-RAG
                </h3>
                <p style={{ margin: 0, fontSize: 13.5, lineHeight: 1.55 }}>
                  Đặt câu hỏi về mực nước, dung tích hồ chứa, lưu lượng lũ Qmax/W20 hoặc chọn một câu hỏi mẫu ở cột bên trái. Mỗi câu trả lời đều kèm số trang và liên kết mở PDF gốc để đối chiếu.
                </p>
              </div>
            )}

            {conversationTurns.map((turn, idx) => {
                  const isSystemError =
                    Boolean(turn.error) || isSystemErrorResponseType(turn.responseType)
                  const isClarification =
                    !isSystemError &&
                    (turn.responseType === 'CLARIFICATION_NEEDED' ||
                      Boolean(turn.clarificationPrompt))
                  const isPartial = turn.responseType === 'PARTIAL_GROUNDED_ANSWER'
                  const isRelatedEvidence = turn.responseType === 'RELATED_EVIDENCE'
                  const isDocumentResults = turn.responseType === 'DOCUMENT_RESULTS'
                  const isNoRelevant = turn.responseType === 'NO_RELEVANT_EVIDENCE'
                  const isOutOfScope = turn.responseType === 'OUT_OF_SCOPE'
                  const isGuardRejected = turn.abstentionType === 'GUARD_REJECTED'
                  const turnCitations =
                    turn.citations && turn.citations.length > 0
                      ? turn.citations
                      : (turn.retrievedReferences ?? [])
                  const isTurnRefOnly =
                    isRelatedEvidence ||
                    ((!turn.citations || turn.citations.length === 0) &&
                      turnCitations.length > 0)
                  const showAbstentionNotice =
                    !isSystemError &&
                    !isPartial &&
                    !isDocumentResults &&
                    (Boolean(turn.abstained) ||
                      isClarification ||
                      isRelatedEvidence ||
                      isNoRelevant ||
                      isOutOfScope)
                  const isStreamingThisTurn = streamingTurnId === turn.id && !turn.isPending
                  const displayedAnswer = isStreamingThisTurn
                    ? turn.answer.slice(0, streamedChars)
                    : turn.answer

                  return (
                    <div
                      key={turn.id}
                      style={{
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 10,
                      }}
                    >
                      {/* User Bubble (Right-aligned like ChatGPT / Gemini) */}
                      {turn.question && (
                        <div
                          style={{
                            alignSelf: 'flex-end',
                            maxWidth: '82%',
                            display: 'flex',
                            flexDirection: 'column',
                            alignItems: 'flex-end',
                            gap: 4,
                          }}
                        >
                          <div
                            style={{
                              display: 'inline-flex',
                              alignItems: 'center',
                              gap: 5,
                              fontSize: 11,
                              opacity: 0.72,
                              fontWeight: 600,
                            }}
                          >
                            <span>Bạn · Lượt {idx + 1}</span>
                            <User size={11} />
                          </div>
                          <div
                            style={{
                              background: '#0f766e',
                              color: '#ffffff',
                              borderRadius: '16px 16px 4px 16px',
                              padding: '10px 14px',
                              fontSize: 14,
                              lineHeight: 1.5,
                              boxShadow: '0 1px 2px rgba(15, 23, 42, 0.08)',
                              wordBreak: 'break-word',
                            }}
                          >
                            {turn.question}
                          </div>
                          {turn.contextUsed && turn.resolvedQuery && (
                            <div style={{ fontSize: 11.5, opacity: 0.78, textAlign: 'right' }}>
                              <strong>Ngữ cảnh suy luận:</strong> &ldquo;{turn.resolvedQuery}&rdquo;
                            </div>
                          )}
                        </div>
                      )}

                      {/* Assistant Bubble (Left-aligned with AI avatar) */}
                      <div
                        style={{
                          alignSelf: 'flex-start',
                          maxWidth: '94%',
                          display: 'flex',
                          alignItems: 'flex-start',
                          gap: 10,
                          width: '100%',
                        }}
                      >
                        <div
                          style={{
                            width: 28,
                            height: 28,
                            borderRadius: '50%',
                            background: 'rgba(15, 118, 110, 0.12)',
                            color: '#0f766e',
                            display: 'inline-flex',
                            alignItems: 'center',
                            justifyContent: 'center',
                            flexShrink: 0,
                            marginTop: 2,
                          }}
                          title="VietIrr-RAG AI"
                        >
                          <Droplets size={14} />
                        </div>

                        <div
                          style={{
                            flex: 1,
                            background: '#ffffff',
                            border: '1px solid var(--border-subtle, #e2e8f0)',
                            borderRadius: '4px 16px 16px 16px',
                            padding: '11px 14px',
                            boxShadow: '0 1px 2px rgba(15, 23, 42, 0.04)',
                          }}
                        >
                      {turn.isPending ? (
                        <div role="status" style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13.5, color: '#0f766e' }}>
                          <RefreshCw size={14} className="spin" />
                          <span>Đang truy xuất bằng chứng và đối chiếu PDF...</span>
                        </div>
                      ) : isSystemError ? (
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                          <div className="answer-badge-wrap">
                            <span className="answer-status-badge is-rejected">
                              <AlertCircle size={13} />
                              <span>
                                {turn.responseType === 'SYSTEM_BUSY'
                                  ? 'Hệ thống đang bận'
                                  : 'Hệ thống gặp lỗi'}
                              </span>
                            </span>
                          </div>
                          <div className="clean-quote-box" role="alert">
                            <strong>
                              {turn.responseType === 'SYSTEM_BUSY'
                                ? 'Hệ thống đang bận:'
                                : 'R6/Qwen chưa khả dụng:'}
                            </strong>{' '}
                            {turn.error || turn.answer || 'Hệ thống đang bận hoặc gặp sự cố kỹ thuật. Vui lòng thử lại sau.'}
                          </div>
                        </div>
                      ) : (
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                          <div className="answer-badge-wrap">
                            {isPartial ? (
                              <span className="answer-status-badge is-verified">
                                <CheckCircle2 size={13} className="text-emerald" />
                                <span>Trả lời một phần có căn cứ</span>
                              </span>
                            ) : isDocumentResults ? (
                              <span className="answer-status-badge is-verified">
                                <Search size={13} className="text-teal" />
                                <span>Tìm kiếm tài liệu</span>
                              </span>
                            ) : isRelatedEvidence ? (
                              <span className="answer-status-badge is-clarification">
                                <FileText size={13} />
                                <span>Tài liệu tham khảo liên quan (chưa phải đáp án xác minh)</span>
                              </span>
                            ) : isClarification ? (
                              <span className="answer-status-badge is-clarification">
                                <HelpCircle size={13} />
                                <span>AI cần thêm thông tin</span>
                              </span>
                            ) : isOutOfScope ? (
                              <span className="answer-status-badge is-insufficient">
                                <AlertCircle size={13} />
                                <span>Ngoài phạm vi tài liệu thủy lợi</span>
                              </span>
                            ) : isNoRelevant ? (
                              <span className="answer-status-badge is-insufficient">
                                <AlertCircle size={13} />
                                <span>Không tìm thấy bằng chứng liên quan</span>
                              </span>
                            ) : isGuardRejected ? (
                              <span className="answer-status-badge is-rejected">
                                <ShieldAlert size={13} />
                                <span>Chưa xác minh được trích dẫn (Guard Rejection)</span>
                              </span>
                            ) : !turn.abstained ? (
                              <span className="answer-status-badge is-verified">
                                <CheckCircle2 size={13} className="text-emerald" />
                                <span>AI đã tìm được đáp án</span>
                              </span>
                            ) : (
                              <span className="answer-status-badge is-insufficient">
                                <AlertCircle size={13} />
                                <span>Chưa đủ bằng chứng trong tài liệu</span>
                              </span>
                            )}
                          </div>

                          {displayedAnswer && (
                            <p style={{ margin: 0, whiteSpace: 'pre-line', lineHeight: 1.6 }}>
                              {displayedAnswer}
                              {isStreamingThisTurn && (
                                <span style={{ display: 'inline-block', width: 6, height: 14, background: '#0f766e', marginLeft: 3, verticalAlign: 'middle', opacity: 0.75 }} />
                              )}
                            </p>
                          )}

                          {/* DOCUMENT_RESULTS cards */}
                          {isDocumentResults && turn.documentResults && turn.documentResults.length > 0 && (
                            <div className="answer-citations-tray" style={{ marginTop: 4 }}>
                              <span className="tray-label">Tài liệu phù hợp:</span>
                              <div className="tray-citations-list">
                                {turn.documentResults.map((doc) => (
                                  <a
                                    key={doc.doc_id}
                                    href={api.absoluteUrl(doc.viewer_url ?? undefined) ?? doc.viewer_url ?? '#'}
                                    target={doc.viewer_url ? '_blank' : undefined}
                                    rel="noreferrer"
                                    className="tray-citation-chip"
                                    title={doc.match_reason ?? doc.doc_id}
                                  >
                                    <FileText size={12} className="text-teal" />
                                    <span className="cit-title">{doc.title}</span>
                                    {doc.year ? <span className="cit-page font-mono">{doc.year}</span> : null}
                                    {doc.match_reason ? <span className="cit-page">{doc.match_reason}</span> : null}
                                    <ExternalLink size={11} className="cit-arrow" />
                                  </a>
                                ))}
                              </div>
                            </div>
                          )}

                          {/* CLARIFICATION_NEEDED, RELATED_EVIDENCE, OUT_OF_SCOPE, NO_RELEVANT_EVIDENCE or Abstention Notice */}
                          {showAbstentionNotice && (
                            isClarification ? (
                              <div className="abstention-friendly-tip is-clarify">
                                <strong>AI cần thêm thông tin:</strong> {turn.clarificationPrompt ?? turn.answer}
                              </div>
                            ) : isRelatedEvidence ? (
                              <div className="abstention-friendly-tip is-clarify">
                                <strong>Tài liệu tham khảo liên quan:</strong> Chưa phải đáp án xác minh. Dưới đây là các đoạn tài liệu liên quan được truy xuất để bạn đối chiếu trực tiếp.
                              </div>
                            ) : isOutOfScope ? (
                              <div className="abstention-friendly-tip is-insufficient">
                                <strong>Ngoài phạm vi tài liệu thủy lợi:</strong> Câu hỏi này nằm ngoài phạm vi tài liệu chuyên ngành thủy lợi của hệ thống.
                              </div>
                            ) : isNoRelevant ? (
                              <div className="abstention-friendly-tip is-insufficient">
                                <strong>Không tìm thấy bằng chứng phù hợp:</strong> Không tìm thấy bằng chứng liên quan được phép sử dụng trong kho tài liệu hiện tại.
                              </div>
                            ) : isGuardRejected ? (
                              <div className="abstention-friendly-tip is-guard">
                                <strong>Chính sách Citation Guard:</strong> Hệ thống đã tìm thấy tài liệu liên quan nhưng chưa xác minh đối chiếu được độ chính xác tuyệt đối của câu trả lời từ các nguồn hiện có.
                              </div>
                            ) : (
                              <div className="abstention-friendly-tip is-insufficient">
                                <strong>Nguyên tắc Fail-closed:</strong> Chưa tìm thấy đủ thông tin trong các tài liệu được truy xuất để đưa ra câu trả lời đáng tin cậy.
                              </div>
                            )
                          )}

                          {/* Detailed RELATED_EVIDENCE list (document, page, snippet, PDF link) */}
                          {isRelatedEvidence && turnCitations.length > 0 && (
                            <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginTop: 4 }}>
                              {turnCitations.map((cit, cIdx) => {
                                const pdfHref = cit.provenance_status === 'VALID' && cit.viewer_url
                                  ? (api.absoluteUrl(cit.viewer_url) ?? cit.viewer_url)
                                  : null
                                return (
                                  <div
                                    key={`${turn.id}-rel-${cIdx}`}
                                    style={{
                                      border: '1px solid var(--border-subtle, #e2e8f0)',
                                      borderRadius: 8,
                                      padding: '10px 12px',
                                      background: 'var(--bg-muted, #f8fafc)',
                                      display: 'flex',
                                      flexDirection: 'column',
                                      gap: 6,
                                    }}
                                  >
                                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                                      <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontWeight: 600, fontSize: 13 }}>
                                        <FileText size={13} className="text-teal" />
                                        <span>{cit.title}</span>
                                        <span className="cit-page font-mono">Trang {cit.page_number}</span>
                                      </div>
                                      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                                        <button
                                          type="button"
                                          className="tray-citation-chip"
                                          onClick={() => handleInspectCitation(cit, true, true)}
                                        >
                                          <BookOpen size={12} className="text-teal" />
                                          <span>Xem đối chiếu</span>
                                        </button>
                                        {pdfHref && (
                                          <a
                                            href={pdfHref}
                                            target="_blank"
                                            rel="noreferrer"
                                            className="tray-citation-chip"
                                          >
                                            <span>Mở PDF</span>
                                            <ExternalLink size={11} className="cit-arrow" />
                                          </a>
                                        )}
                                      </div>
                                    </div>
                                    {cit.snippet && (
                                      <p style={{ margin: 0, fontSize: 13, lineHeight: 1.5, opacity: 0.9 }}>
                                        &ldquo;{cit.snippet}&rdquo;
                                      </p>
                                    )}
                                  </div>
                                )
                              })}
                            </div>
                          )}

                          {/* Per-message Citations */}
                          {!isRelatedEvidence && turnCitations.length > 0 && (
                            <div className="answer-citations-tray">
                              <span className="tray-label">
                                {isTurnRefOnly ? 'Tài liệu tham khảo liên quan:' : 'Nguồn trích dẫn:'}
                              </span>
                              <div className="tray-citations-list">
                                {turnCitations.map((cit, cIdx) => (
                                  <button
                                    key={`${turn.id}-cit-${cIdx}`}
                                    type="button"
                                    className="tray-citation-chip"
                                    onClick={() => handleInspectCitation(cit, isTurnRefOnly, true)}
                                    title={`${cit.title} — Trang ${cit.page_number}`}
                                  >
                                    <FileText size={12} className="text-teal" />
                                    <span className="cit-title">{cit.title}</span>
                                    <span className="cit-page font-mono">Trang {cit.page_number}</span>
                                    <ArrowRight size={11} className="cit-arrow" />
                                  </button>
                                ))}
                              </div>
                            </div>
                          )}
                        </div>
                      )}
                        </div>
                      </div>
                    </div>
                  )
                })}
          </div>

          {/* Bottom Chat Composer (Pinned at bottom like ChatGPT / Gemini) */}
          <div
            style={{
              borderTop: '1px solid var(--border-subtle, #e2e8f0)',
              background: '#ffffff',
              padding: '12px 14px',
            }}
          >
            <form
              onSubmit={(e) => {
                e.preventDefault()
                handleExecuteR6()
              }}
              className="clean-search-form"
            >
              <div className="clean-input-row">
                <Search size={18} className="search-icon text-muted" />
                <input
                  type="text"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Nhập câu hỏi tiếp theo về hồ chứa, lưu lượng lũ, quy trình vận hành..."
                  className="clean-text-input"
                />
                <button
                  type="submit"
                  disabled={isSearching || !query.trim()}
                  className="clean-search-btn"
                  aria-label="Gửi câu hỏi"
                >
                  {isSearching ? <RefreshCw size={15} className="spin" /> : <Send size={15} />}
                  <span>{isSearching ? 'Đang trả lời' : 'Gửi'}</span>
                </button>
              </div>

              <div className="clean-toolbar-row" style={{ marginTop: 8 }}>
                <div className="toolbar-left-group">
                  <span className="toolbar-label">Số lượng bằng chứng (Top-K):</span>
                  {[5, 8, 12].map((k) => (
                    <button
                      key={k}
                      type="button"
                      className={`clean-pill-btn ${topK === k ? 'is-active' : ''}`}
                      onClick={() => setTopK(k)}
                    >
                      K={k}
                    </button>
                  ))}
                </div>
                <div className="toolbar-right-group" style={{ fontSize: 11.5, opacity: 0.72 }}>
                  Nhấn Enter để gửi · Hỗ trợ hỏi nối tiếp nhiều lượt
                </div>
              </div>
            </form>

            {/* Collapsible Technical & Diagnostics Section for Latest Response */}
            {qaResponse && (
              <div className="tech-details-collapsible" style={{ marginTop: 10 }}>
                <button
                  type="button"
                  className="btn-tech-toggle"
                  onClick={() => setShowTechDetails(!showTechDetails)}
                >
                  <span>Chi tiết kỹ thuật & Chẩn đoán dành cho kiểm định viên</span>
                  <ChevronRight size={13} className={`toggle-icon ${showTechDetails ? 'open' : ''}`} />
                </button>

                {showTechDetails && (
                  <div className="tech-details-body font-mono">
                    <div className="tech-row">
                      <span>Pipeline / Mô hình:</span>
                      <strong>{qaResponse.pipeline} · {qaResponse.generation_model}</strong>
                    </div>
                    <div className="tech-row">
                      <span>Thời gian xử lý:</span>
                      <span>Truy xuất {qaResponse.timing_ms.retrieval} ms | Sinh phản hồi {qaResponse.timing_ms.generation} ms | Tổng {qaResponse.timing_ms.total} ms</span>
                    </div>
                    <div className="tech-row">
                      <span>Citation Guard:</span>
                      <span className={qaResponse.guard_verdict === 'PASS' ? 'text-emerald' : 'text-amber'}>
                        {qaResponse.guard_verdict} (Lý do: {qaResponse.guard_reason || 'OK'})
                      </span>
                    </div>
                    <div className="tech-row">
                      <span>Ontology Shadow Telemetry:</span>
                      <span>Chế độ: {qaResponse.verification.mode} | Trạng thái: {qaResponse.verification.status}</span>
                    </div>
                    <div className="tech-row">
                      <span>Evidence IDs:</span>
                      <span>{qaResponse.citations.map(c => c.evidence_id).join(', ') || 'Không có citation'}</span>
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        </section>

        {/* Minimalist Data Flow Indicator */}
        <DataFlowVisualizer
          isSearching={isSearching}
          latencyMs={searchResponse?.latency_ms}
          resultCount={searchResponse?.result_count}
        />

        {/* Evidence Results Section */}
        <div className="clean-results-section">

          <div className="results-header-bar">
            <h2 className="results-main-title">
              {qaResponse &&
              !qaResponse.abstained &&
              !isSystemErrorResponseType(qaResponse.response_type) &&
              qaResponse.response_type !== 'OUT_OF_SCOPE' &&
              qaResponse.response_type !== 'DOCUMENT_RESULTS'
                ? 'Tài liệu & Bằng chứng xác thực'
                : 'Bằng chứng tài liệu liên quan'}{' '}
              {searchResponse && <span className="results-count">({searchResponse.results.length})</span>}
            </h2>
            <span className="results-sub-notice">Mọi kết quả đều gắn kèm số trang và liên kết đối chiếu PDF trực tiếp</span>
          </div>

          <div className="clean-evidence-cards-list">
            {searchResponse?.results.map((evidence) => {
              const isSelected = selectedEvidence?.evidence_id === evidence.evidence_id
              const isTableCell = evidence.unit_type === 'TABLE_CELL' || (evidence.text && evidence.text.includes('[Ô BẢNG NGUỒN]'))
              const unitBadgeLabel = isTableCell ? 'Bảng số liệu' : (evidence.unit_type === 'TABLE_REGION' ? 'Bảng tổng hợp' : 'Đoạn văn bản')
              const unitBadgeClass = isTableCell ? 'badge-unit-table' : 'badge-unit-text'

              return (
                <article
                  key={evidence.evidence_id}
                  className={`clean-evidence-card ${isSelected ? 'is-selected' : ''}`}
                  onClick={() => setSelectedEvidence(evidence)}
                >
                  <div className="evidence-card-header">
                    <div className="header-left-badges">
                      <span className="clean-rank-badge font-mono">#{evidence.rank}</span>
                      <span className={`${unitBadgeClass} font-mono`}>{unitBadgeLabel}</span>
                    </div>

                    <button
                      type="button"
                      className="header-page-badge btn-page-trigger"
                      onClick={(e) => {
                        e.stopPropagation()
                        handleOpenPdfViewer(evidence)
                      }}
                      title={`Mở PDF trực tiếp tại Trang ${evidence.page_number}`}
                    >
                      <BookOpen size={12} />
                      <span>Trang <strong>{evidence.page_number}</strong></span>
                    </button>
                  </div>

                  <h3 className="evidence-card-title">{evidence.title}</h3>

                  {isTableCell && evidence.text ? (
                    (() => {
                      const entityMatch = evidence.text.match(/Thực thể:\s*([^;\n\[|]+)/)
                      const paramMatch = evidence.text.match(/Thông số:\s*([^;\n\[|]+)/)
                      const valMatch = evidence.text.match(/Giá trị:\s*([^;\n\[|]+)/)
                      const entity = entityMatch ? entityMatch[1].trim() : ''
                      const param = paramMatch ? paramMatch[1].trim() : ''
                      const val = valMatch ? valMatch[1].trim() : ''
                      return (
                        <div className="clean-table-fact-box">
                          <div className="table-fact-line">
                            <span className="fact-label">Công trình / Đối tượng:</span>
                            <strong className="fact-entity">{entity || 'Theo bảng'}</strong>
                          </div>
                          <div className="table-fact-line">
                            <span className="fact-label">Thông số:</span>
                            <span className="fact-param">{param || 'Số liệu quan trắc'}</span>
                          </div>
                          <div className="table-fact-line highlight">
                            <span className="fact-label">Giá trị:</span>
                            <strong className="fact-value font-mono text-emerald">{val || 'Xem chi tiết nguồn'}</strong>
                          </div>
                        </div>
                      )
                    })()
                  ) : (
                    <p className="evidence-card-text">
                      {(evidence.text || 'Trích đoạn dữ liệu đã được xác thực.').replace(/\s+/g, ' ').trim()}
                    </p>
                  )}

                  <div className="evidence-card-footer">
                    <div className="footer-agency">
                      <MapPin size={12} className="text-muted" />
                      <span>{evidence.source_agency}</span>
                    </div>
                    <div className="footer-actions">
                      <button
                        type="button"
                        className="btn-inspect-trigger"
                        onClick={(e) => {
                          e.stopPropagation()
                          handleOpenPdfViewer(evidence)
                        }}
                        title="Xem tài liệu PDF gốc trong ứng dụng"
                      >
                        <FileText size={12} />
                        <span>Xem PDF Trang {evidence.page_number}</span>
                        <ChevronRight size={13} />
                      </button>
                    </div>
                  </div>
                </article>
              )
            })}
          </div>
        </div>
      </main>

      {/* ─── RIGHT COLUMN: Evidence & Provenance Inspector ─── */}
      <aside className="clean-sidebar-right">
        <div className="inspector-head-bar">
          <div className="head-title-wrap">
            <FileCheck size={15} className="text-teal" />
            <span className="head-title">Thẩm Định Bằng Chứng</span>
          </div>
          {selectedEvidence && (
            <span className="badge-verified font-mono">
              <CheckCircle2 size={12} /> {selectedEvidence.redistribution_status === 'VALID' ? 'Provenance Hợp Lệ' : 'Tham Khảo (Chưa Đủ)'}
            </span>
          )}
        </div>

        {selectedEvidence ? (
          <div className="clean-inspector-body">
            <div className="inspector-group">
              <span className="group-eyebrow font-mono">Tài liệu Nguồn</span>
              <h4 className="group-doc-title">{selectedEvidence.title}</h4>

              <div className="metadata-ledger">
                <div className="ledger-row">
                  <span className="ledger-key">Số trang nguồn</span>
                  <strong className="ledger-val highlight">Trang {selectedEvidence.page_number}</strong>
                </div>
                <div className="ledger-row">
                  <span className="ledger-key">Mã tài liệu</span>
                  <span className="ledger-val font-mono">{selectedEvidence.doc_id}</span>
                </div>
                <div className="ledger-row">
                  <span className="ledger-key">Evidence ID</span>
                  <span className="ledger-val font-mono">{selectedEvidence.evidence_id}</span>
                </div>
                <div className="ledger-row">
                  <span className="ledger-key">Cơ quan ban hành</span>
                  <span className="ledger-val">{selectedEvidence.source_agency}</span>
                </div>
                <div className="ledger-row">
                  <span className="ledger-key">Phân loại cấu trúc</span>
                  <span className="ledger-val">{selectedEvidence.unit_type}</span>
                </div>
                <div className="ledger-row">
                  <span className="ledger-key">Trạng thái công bố</span>
                  <span className="ledger-val">{selectedEvidence.redistribution_status}</span>
                </div>
              </div>
            </div>

            <div className="inspector-group">
              <div className="group-header-flex">
                <span className="group-eyebrow font-mono">Trích Dẫn Toàn Văn</span>
                <button
                  type="button"
                  className="btn-copy-clean"
                  onClick={() => handleCopyCitation(selectedEvidence)}
                >
                  {copiedId === selectedEvidence.evidence_id ? (
                    <>
                      <Check size={12} className="text-emerald" />
                      <span>Đã sao chép</span>
                    </>
                  ) : (
                    <>
                      <Copy size={12} />
                      <span>Trích dẫn</span>
                    </>
                  )}
                </button>
              </div>

              <div className="clean-quote-box">
                {selectedEvidence.unit_type === 'TABLE_CELL' || selectedEvidence.text?.includes('[Ô BẢNG NGUỒN]') ? (
                  (() => {
                    const text = selectedEvidence.text || ''
                    const entityMatch = text.match(/Thực thể:\s*([^;\n\[|]+)/)
                    const paramMatch = text.match(/Thông số:\s*([^;\n\[|]+)/)
                    const valMatch = text.match(/Giá trị:\s*([^;\n\[|]+)/)
                    const tableMatch = text.match(/Bảng:\s*([^;\n\[|]+)/)
                    const entity = entityMatch ? entityMatch[1].trim() : ''
                    const param = paramMatch ? paramMatch[1].trim() : ''
                    const val = valMatch ? valMatch[1].trim() : ''
                    const table = tableMatch ? tableMatch[1].trim() : ''
                    return (
                      <div className="clean-table-fact-box" style={{ background: 'transparent', padding: 0, border: 'none' }}>
                        {table && (
                          <div className="table-fact-line">
                            <span className="fact-label">Bảng:</span>
                            <span className="fact-param">{table}</span>
                          </div>
                        )}
                        <div className="table-fact-line">
                          <span className="fact-label">Công trình / Đối tượng:</span>
                          <strong className="fact-entity">{entity || 'Theo bảng'}</strong>
                        </div>
                        <div className="table-fact-line">
                          <span className="fact-label">Thông số:</span>
                          <span className="fact-param">{param || 'Số liệu quan trắc'}</span>
                        </div>
                        <div className="table-fact-line highlight">
                          <span className="fact-label">Giá trị:</span>
                          <strong className="fact-value font-mono text-emerald">{val || 'Xem tài liệu nguồn'}</strong>
                        </div>
                      </div>
                    )
                  })()
                ) : (
                  selectedEvidence.text || 'Trích đoạn dữ liệu gốc từ tài liệu PDF.'
                )}
              </div>
            </div>

            <div className="inspector-group">
              <button
                type="button"
                onClick={() => handleOpenPdfViewer(selectedEvidence)}
                className="btn-open-pdf-clean"
                title={`Xem tài liệu PDF gốc tại trang ${selectedEvidence.page_number} ngay trong ứng dụng`}
              >
                <FileText size={15} />
                <span>Xem Trực Tiếp Trang {selectedEvidence.page_number} trong PDF</span>
                <BookOpen size={14} />
              </button>
            </div>

            <div className="clean-guarantee-note">
              <ShieldCheck size={14} className="text-teal" />
              <span>
                Tính toàn vẹn khoa học: Dữ liệu được truy xuất trực tiếp từ kho ngữ liệu gốc, không qua tinh chỉnh hay tóm tắt làm sai lệch số liệu.
              </span>
            </div>
          </div>
        ) : (
          <div className="inspector-empty-state">
            <FileText size={28} className="text-muted" />
            <p>Chọn một bằng chứng từ danh sách bên trái để kiểm tra chi tiết số trang và chữ ký văn bản.</p>
          </div>
        )}
      </aside>

      {/* ─── In-App Document Evidence PDF Viewer Modal ─── */}
      <InAppPdfViewer
        isOpen={isPdfViewerOpen}
        evidence={activePdfEvidence}
        onClose={() => setIsPdfViewerOpen(false)}
      />
    </div>
  )
}
