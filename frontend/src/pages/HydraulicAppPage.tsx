import { Droplets } from 'lucide-react'
import { useSearchParams } from 'react-router-dom'
import { CleanEngineeringHero } from '../components/hero/CleanEngineeringHero'
import { RagWorkspace } from '../components/rag/RagWorkspace'

export function HydraulicAppPage() {
  const [searchParams] = useSearchParams()
  const currentQuery = searchParams.get('q') || ''

  const handleScrollToWorkspace = () => {
    const el = document.getElementById('workspace-anchor')
    if (el) {
      el.scrollIntoView({ behavior: 'smooth' })
    }
  }

  return (
    <div className="clean-app-root">
      {/* ─── Clean Commercial Header / Nav Bar (Linear / Vercel style) ─── */}
      <header className="clean-top-header">
        <div className="header-inner">
          <div className="header-brand">
            <Droplets size={18} className="brand-icon text-teal" />
            <span className="brand-title">VietIrr-RAG</span>
            <span className="brand-badge font-mono">HYDRAULIC INTELLIGENCE</span>
          </div>

          <nav className="header-nav-links">
            <button
              type="button"
              className="nav-link-btn"
              onClick={handleScrollToWorkspace}
            >
              <span>Không gian Tra cứu</span>
            </button>
          </nav>
        </div>
      </header>

      {/* ─── Clean Commercial Architectural Hero ─── */}
      <CleanEngineeringHero onScrollToWorkspace={handleScrollToWorkspace} />

      {/* ─── Functional RAG Workspace ─── */}
      <section className="workspace-main-wrapper">
        <RagWorkspace initialQuery={currentQuery} />
      </section>

      {/* ─── Minimalist Footer ─── */}
      <footer className="clean-footer">
        <div className="footer-inner">
          <div className="footer-col-brand">
            <strong>VietIrr-RAG</strong>
            <p>Hệ thống truy xuất bằng chứng chuyên sâu cho tài liệu thủy lợi Việt Nam.</p>
          </div>
          <div className="footer-col-meta font-mono">
            <span>Trường Đại học Thủy Lợi (TLU) · Khoa CNTT</span>
            <span>Corpus V4_R6_FROZEN · Phân tách Họ Văn bản (Zero Leakage)</span>
          </div>
        </div>
      </footer>
    </div>
  )
}
