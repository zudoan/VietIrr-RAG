import type {
  CorpusStats,
  DocumentListResponse,
  DocumentRecord,
  ReportResponse,
  QAResponse,
  SearchResponse,
  ServiceStatus,
  StagesResponse,
} from './types'

const API_BASE = (import.meta.env.VITE_API_BASE || '').replace(/\/$/, '')

async function request<T>(path: string, init?: RequestInit, timeoutMs = 15_000): Promise<T> {
  const controller = new AbortController()
  const timeout = window.setTimeout(() => controller.abort(), timeoutMs)
  try {
    const response = await fetch(`${API_BASE}${path}`, {
      ...init,
      signal: controller.signal,
      headers: { 'Content-Type': 'application/json', Accept: 'application/json', ...init?.headers },
    })
    const data = await response.json().catch(() => ({ detail: 'Phản hồi dịch vụ không hợp lệ.' }))
    if (!response.ok) throw new Error(data.detail || data.error || `HTTP ${response.status}`)
    return data as T
  } catch (reason) {
    if (reason instanceof DOMException && reason.name === 'AbortError') {
      throw new Error('Dịch vụ phản hồi quá thời gian cho phép.')
    }
    throw reason
  } finally {
    window.clearTimeout(timeout)
  }
}

export interface ConversationTurnRecord {
  message_id: string
  role: 'user' | 'assistant' | string
  content: string
  resolved_query?: string | null
  response_type?: string | null
  doc_ids: string[]
  created_at: string
}

export interface ConversationStateResponse {
  conversation_id: string
  active_doc_id: string | null
  active_doc_title: string | null
  active_entity: string | null
  active_topic: string | null
  turns: ConversationTurnRecord[]
}

export const api = {
  health: () => request<ServiceStatus>('/api/v1/health'),
  stats: () => request<CorpusStats>('/api/v1/stats'),
  stages: () => request<StagesResponse>('/api/v1/stages'),
  report: () => request<ReportResponse>('/api/v1/report'),
  search: (query: string, topK = 8) => request<SearchResponse>('/api/v1/search', {
    method: 'POST',
    body: JSON.stringify({ query, top_k: topK }),
  }),
  createConversation: () => request<{ conversation_id: string; session_token: string }>('/api/v1/conversations', {
    method: 'POST',
  }),
  getConversation: (conversationId: string, sessionToken: string) =>
    request<ConversationStateResponse>(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}`,
      {
        method: 'GET',
        headers: { 'X-Session-Token': sessionToken },
      }
    ),
  clearConversation: (conversationId: string, sessionToken: string) =>
    request<{ conversation_id: string; cleared: boolean }>(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}`,
      {
        method: 'DELETE',
        headers: { 'X-Session-Token': sessionToken },
      }
    ),
  ask: (question: string, conversationId?: string | null, sessionToken?: string | null) =>
    request<QAResponse>('/api/v1/qa', {
      method: 'POST',
      headers: conversationId && sessionToken ? { 'X-Session-Token': sessionToken } : undefined,
      body: JSON.stringify({
        question,
        pipeline: 'r6',
        verification_mode: 'off',
        correction_mode: 'off',
        ...(conversationId ? { conversation_id: conversationId } : {}),
      }),
    }, 180_000),
  documents: (query = '', type = '', page = 1) => {
    const params = new URLSearchParams({ page: String(page), page_size: '24' })
    if (query) params.set('q', query)
    if (type) params.set('type', type)
    return request<DocumentListResponse>(`/api/v1/documents?${params}`)
  },
  document: (docId: string) => request<DocumentRecord>(`/api/v1/documents/${encodeURIComponent(docId)}`),
  absoluteUrl: (path?: string) => path ? `${API_BASE}${path}` : undefined,
}
