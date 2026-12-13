import { afterEach, describe, expect, it, vi } from 'vitest'
import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { json, mockFetch, OPEN_ME, renderApp } from '../test/utils'

const counts = (extra: object) => ({
  requests: 0, successes: 0, errors: 0, rate_limited: 0, budget_exceeded: 0, fallbacks: 0,
  input_tokens: 0, output_tokens: 0, cost_usd: 0, avg_latency_ms: null, ...extra,
})

const report = (window: string, cost: number) => ({
  window, bucket_seconds: 1800, series: [],
  totals: { ...counts({ requests: 3, successes: 2, input_tokens: 1000, output_tokens: 500, cost_usd: cost }), p50_latency_ms: null, p95_latency_ms: null, p99_latency_ms: null },
  estimated_savings: { reference_model: 'GPT-4o', would_have_cost_usd: 9, saved_usd: 9 - cost },
  by_team: [
    counts({ team_id: 'cheap', requests: 1, cost_usd: 0.5, reference_cost_usd: 1 }),
    counts({ team_id: 'dear', requests: 2, cost_usd: cost - 0.5, reference_cost_usd: 8 }),
  ],
  by_model: [counts({ provider: 'openai', model: 'gpt-4o', successes: 2, cost_usd: cost, reference_cost_usd: 9 })],
})

afterEach(() => vi.unstubAllGlobals())

describe('Spend', () => {
  it("shows today's total with teams and models, dearest first, and switches period", async () => {
    const asked: string[] = []
    mockFetch({
      'GET /v1/me': OPEN_ME, 'GET /health': { status: 'ok' },
      'GET /v1/stats': ({ url }) => {
        const window = new URL(url).searchParams.get('window')!
        asked.push(window)
        return json(report(window, window === 'today' ? 3 : 7))
      },
    })
    renderApp('/spend')

    expect(await screen.findByText('Spent today')).toBeInTheDocument()
    const teams = screen.getByRole('table', { name: 'Spend by team' })
    expect(within(teams).getAllByRole('rowheader').map(c => c.textContent)).toEqual(['dear', 'cheap'])
    expect(within(teams).getByRole('link', { name: 'dear' })).toHaveAttribute('href', '/requests?team=dear')
    expect(within(screen.getByRole('table', { name: 'Spend by model' })).getByText('openai/gpt-4o')).toBeInTheDocument()

    await userEvent.setup().click(screen.getByRole('button', { name: '7 days' }))
    expect(await screen.findByText('Spent, last 7 days')).toBeInTheDocument()
    expect(asked).toEqual(['today', '7d'])
  })
})
