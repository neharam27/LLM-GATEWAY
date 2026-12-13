import { lazy, Suspense } from 'react'
import { Navigate, Route, Routes } from 'react-router-dom'
import { useAuth } from './auth/AuthContext'
import { Layout } from './components/Layout'
import { Button, Loading, Notice } from './components/ui'
import { Login } from './pages/Login'

// Each page is loaded when first visited, which keeps the charting and Markdown
// libraries out of the first download.
const Overview = lazy(() => import('./pages/Overview').then(m => ({ default: m.Overview })))
const Playground = lazy(() => import('./pages/Playground').then(m => ({ default: m.Playground })))
const Requests = lazy(() => import('./pages/Requests').then(m => ({ default: m.Requests })))
const RequestDetail = lazy(() => import('./pages/RequestDetail').then(m => ({ default: m.RequestDetail })))
const Spend = lazy(() => import('./pages/Spend').then(m => ({ default: m.Spend })))
const Teams = lazy(() => import('./pages/Teams').then(m => ({ default: m.Teams })))

export default function App() {
  const { phase, retry } = useAuth()

  if (phase === 'loading') return <div className="grid min-h-screen place-items-center"><Loading label="Connecting to the gateway" /></div>
  if (phase === 'unreachable') {
    return (
      <div className="mx-auto grid min-h-screen max-w-md place-items-center px-4">
        <div className="space-y-3">
          <Notice tone="bad"><strong>Cannot reach the gateway.</strong> Check that it is running, then try again.</Notice>
          <Button variant="primary" onClick={retry}>Try again</Button>
        </div>
      </div>
    )
  }
  if (phase === 'login') return <Login />

  return (
    <Suspense fallback={<div className="grid min-h-screen place-items-center"><Loading /></div>}>
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Navigate to="/overview" replace />} />
        <Route path="overview" element={<Overview />} />
        <Route path="playground" element={<Playground />} />
        <Route path="requests" element={<Requests />} />
        <Route path="requests/:id" element={<RequestDetail />} />
        <Route path="spend" element={<Spend />} />
        <Route path="teams" element={<Teams />} />
        <Route path="*" element={<Notice tone="warn">There is no page here. <a className="underline" href="/overview">Go to the overview</a>.</Notice>} />
      </Route>
    </Routes>
    </Suspense>
  )
}
