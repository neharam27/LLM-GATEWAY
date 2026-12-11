import { render } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { vi } from 'vitest'
import App from '../App'
import { AuthProvider } from '../auth/AuthContext'

type Handler = (req: { url: string; method: string; headers: Headers; body: unknown; signal?: AbortSignal | null }) => Response | Promise<Response>
export type Routes = Record<string, Handler | Response | object>

export const json = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', ...headers } })

/** Replaces fetch. Keys look like "GET /v1/me" and match the path without its query string. */
export function mockFetch(routes: Routes) {
  const calls: { key: string; headers: Headers; body: unknown }[] = []
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost')
    const method = (init?.method ?? 'GET').toUpperCase()
    const key = `${method} ${url.pathname}`
    const headers = new Headers(init?.headers)
    const body = typeof init?.body === 'string' ? JSON.parse(init.body) : undefined
    calls.push({ key, headers, body })
    const route = routes[key]
    if (route === undefined) return json({ detail: `no mock for ${key}` }, 404)
    if (typeof route === 'function') return (route as Handler)({ url: url.toString(), method, headers, body, signal: init?.signal })
    if (route instanceof Response) return route.clone()
    return json(route)
  })
  vi.stubGlobal('fetch', fn)
  return { calls, fn }
}

export function renderApp(path = '/') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, refetchInterval: false, gcTime: 0 } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <AuthProvider><App /></AuthProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

export const ADMIN_ME = { auth_required: true, role: 'admin', team_id: null }
export const OPEN_ME = { auth_required: false, role: 'admin', team_id: null }
export const MODELS = { fast: { primary: { provider: 'ollama', model: 'mistral:7b' }, fallbacks: [{ provider: 'ollama', model: 'llama3.1:8b' }] } }
export const TEAMS = [{
  team_id: 'team-test', requests_per_minute: 10, burst_capacity: 15, daily_budget_usd: 5,
  usage: { spent_today_usd: 4.2, budget_remaining_usd: 0.8, budget_warning: true, over_budget: false, requests_available_now: 3 },
}]

export function sse(...frames: [string, object][]): Response {
  const text = frames.map(([e, d]) => `event: ${e}\ndata: ${JSON.stringify(d)}\n\n`).join('')
  return new Response(text, { status: 200, headers: { 'Content-Type': 'text/event-stream' } })
}
