import { useEffect, useRef } from 'react'
import { NavLink, Outlet } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { apiUrl } from '../api/client'
import { useAuth } from '../auth/AuthContext'
import { useTheme } from '../lib/theme'
import { Badge, Button, Notice } from './ui'
import { MoonIcon, SunIcon } from './icons'

type GatewayStatus = 'ok' | 'redis_down' | 'unreachable'

/** /health needs no key. Polled so a banner can say what is wrong with the whole gateway. */
function useGatewayStatus(): GatewayStatus {
  const { data } = useQuery({
    queryKey: ['gateway-health'],
    refetchInterval: 10_000,
    retry: false,
    queryFn: async (): Promise<GatewayStatus> => {
      try {
        const res = await fetch(apiUrl('/health'))
        return res.status === 503 ? 'redis_down' : res.ok ? 'ok' : 'unreachable'
      } catch {
        return 'unreachable'
      }
    },
  })
  return data ?? 'ok'
}

const NAV = [
  { to: '/overview', label: 'Overview' },
  { to: '/playground', label: 'Playground' },
  { to: '/requests', label: 'Requests' },
  { to: '/spend', label: 'Spend' },
  { to: '/teams', label: 'Teams' },
]

export function Layout() {
  const { me, openMode, isAdmin, logout } = useAuth()
  const [theme, toggleTheme] = useTheme()
  const status = useGatewayStatus()
  const queryClient = useQueryClient()

  // When the gateway comes back, reload whatever failed while it was away.
  const previous = useRef(status)
  useEffect(() => {
    if (previous.current !== 'ok' && status === 'ok') void queryClient.invalidateQueries({ predicate: q => q.queryKey[0] !== 'gateway-health' })
    previous.current = status
  }, [status, queryClient])

  return (
    <div className="flex min-h-screen flex-col">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-white focus:px-3 focus:py-2 focus:text-slate-900">
        Skip to content
      </a>
      <header className="border-b border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-6 gap-y-2 px-4 py-2.5">
          <span className="flex items-center gap-2 font-semibold tracking-tight">
            <span aria-hidden className="grid h-6 w-6 place-items-center rounded-md bg-accent-700 text-white">
              <svg width="14" height="14" viewBox="0 0 32 32" fill="none" stroke="currentColor" strokeWidth="3.5" strokeLinecap="round" strokeLinejoin="round"><path d="M5 22h7l4-12 4 12h7" /></svg>
            </span>
            LLM Gateway
          </span>
          <nav aria-label="Main" className="order-last -mx-1 flex w-full flex-wrap gap-0.5 sm:order-none sm:mx-0 sm:w-auto sm:gap-1">
            {NAV.map(item => (
              <NavLink key={item.to} to={item.to}
                className={({ isActive }) => `whitespace-nowrap rounded-md px-1.5 py-1.5 text-[13px] font-medium sm:px-3 sm:text-sm ${isActive
                  ? 'bg-accent-100 text-accent-800 dark:bg-accent-800/40 dark:text-accent-100'
                  : 'text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800'}`}>
                {item.label}
              </NavLink>
            ))}
          </nav>
          <div className="ml-auto flex items-center gap-2">
            {openMode
              ? <Badge tone="warn" title="ADMIN_API_KEY is not set, so anyone who can reach this gateway has full access.">Open mode</Badge>
              : <Badge tone="neutral">{isAdmin ? 'Admin' : `Team: ${me?.team_id}`}</Badge>}
            <Button small variant="ghost" onClick={toggleTheme} aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}>
              {theme === 'dark' ? <SunIcon /> : <MoonIcon />}
            </Button>
            {!openMode && <Button small variant="ghost" onClick={logout}>Sign out</Button>}
          </div>
        </div>
      </header>

      {status !== 'ok' && (
        <div className="mx-auto w-full max-w-6xl px-4 pt-4">
          {status === 'redis_down'
            ? <Notice tone="bad"><strong>Redis is down.</strong> The gateway cannot check limits, so it is refusing chat requests, and team usage is unavailable, until Redis is back. History and stats still work.</Notice>
            : <Notice tone="bad"><strong>Cannot reach the gateway.</strong> Data on this page may be out of date. Retrying every few seconds.</Notice>}
        </div>
      )}

      <main id="main" className="mx-auto w-full max-w-6xl flex-1 px-4 py-6">
        <Outlet />
      </main>
    </div>
  )
}
