import { AnimatePresence, motion } from 'motion/react'
import { lazy, Suspense } from 'react'
import { Navigate, Route, Routes, useLocation } from 'react-router-dom'

const HydraulicAppPage = lazy(() => import('./pages/HydraulicAppPage').then((m) => ({ default: m.HydraulicAppPage })))

function LoadingRoute() {
  return (
    <div className="route-loading">
      <span />
      <span>Đang tải Không gian Thủy lợi Trực quan…</span>
    </div>
  )
}

export default function App() {
  const location = useLocation()

  return (
    <Suspense fallback={<LoadingRoute />}>
      <AnimatePresence mode="wait" initial={false}>
        <motion.div
          key="app"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.24, ease: [0.22, 1, 0.36, 1] }}
        >
          <Routes location={location}>
            {/* Product Demo: Hydraulic RAG System */}
            <Route path="/app" element={<HydraulicAppPage />} />
            <Route path="/" element={<HydraulicAppPage />} />

            {/* Redirect all legacy / report routes to the product demo */}
            <Route path="*" element={<Navigate to="/app" replace />} />
          </Routes>
        </motion.div>
      </AnimatePresence>
    </Suspense>
  )
}
