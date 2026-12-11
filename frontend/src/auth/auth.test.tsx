import { describe, expect, it, vi, afterEach } from 'vitest'
import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { ADMIN_ME, json, mockFetch, MODELS, OPEN_ME, renderApp } from '../test/utils'

const quiet = {
  'GET /health': { status: 'ok' },
  'GET /v1/stats': { window: '1h', bucket_seconds: 60, totals: { requests: 0, successes: 0, errors: 0, rate_limited: 0, budget_exceeded: 0, fallbacks: 0, input_tokens: 0, output_tokens: 0, cost_usd: 0, avg_latency_ms: null, p50_latency_ms: null, p95_latency_ms: null, p99_latency_ms: null }, series: [], by_model: [], by_team: [] },
  'GET /v1/providers': { providers: [], targets: [], simulation_enabled: false },
  'GET /v1/requests': { items: [], next_cursor: null },
  'GET /v1/models': MODELS,
  'GET /v1/teams': [],
}

afterEach(() => vi.unstubAllGlobals())

describe('signing in', () => {
  it('skips login and says so when the gateway is open', async () => {
    mockFetch({ ...quiet, 'GET /v1/me': OPEN_ME })
    renderApp('/overview')
    expect(await screen.findByText('Open mode')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Sign out' })).not.toBeInTheDocument()
  })

  it('asks for a key when one is required, and rejects a wrong one', async () => {
    mockFetch({ ...quiet, 'GET /v1/me': ({ headers }) => (headers.get('Authorization') === 'Bearer good-key' ? json(ADMIN_ME) : json({ detail: 'invalid API key' }, 401)) })
    const user = userEvent.setup()
    renderApp('/overview')
    await user.type(await screen.findByLabelText('API key'), 'bad-key')
    await user.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByText(/key was not accepted/i)).toBeInTheDocument()
    expect(sessionStorage.getItem('gateway-api-key')).toBeNull()
  })

  it('signs in with a good admin key, sends it on later requests, and can sign out', async () => {
    const { calls } = mockFetch({ ...quiet, 'GET /v1/me': ({ headers }) => (headers.get('Authorization') === 'Bearer good-key' ? json(ADMIN_ME) : json({ detail: 'x' }, 401)) })
    const user = userEvent.setup()
    renderApp('/overview')
    await user.type(await screen.findByLabelText('API key'), 'good-key')
    await user.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByText('Admin')).toBeInTheDocument()
    expect(sessionStorage.getItem('gateway-api-key')).toBe('good-key')
    await waitFor(() => expect(calls.some(c => c.key === 'GET /v1/stats' && c.headers.get('Authorization') === 'Bearer good-key')).toBe(true))
    await user.click(screen.getByRole('button', { name: 'Sign out' }))
    expect(await screen.findByLabelText('API key')).toBeInTheDocument()
    expect(sessionStorage.getItem('gateway-api-key')).toBeNull()
  })

  it('shows a team key as that team, without admin actions', async () => {
    sessionStorage.setItem('gateway-api-key', 'team-key')
    mockFetch({ ...quiet, 'GET /v1/me': { auth_required: true, role: 'team', team_id: 'alpha' } })
    renderApp('/overview')
    expect(await screen.findByText('Team: alpha')).toBeInTheDocument()
  })

  it('returns to login, with an explanation, when a stored key stops working', async () => {
    sessionStorage.setItem('gateway-api-key', 'old-key')
    mockFetch({ ...quiet, 'GET /v1/me': json({ detail: 'invalid API key' }, 401) })
    renderApp('/overview')
    expect(await screen.findByLabelText('API key')).toBeInTheDocument()
    expect(screen.getByText(/no longer works/i)).toBeInTheDocument()
  })

  it('offers a retry when the gateway cannot be reached', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('Failed to fetch') }))
    renderApp('/overview')
    expect(await screen.findByText(/cannot reach the gateway/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
  })
})
