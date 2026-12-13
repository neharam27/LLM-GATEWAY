import { afterEach, describe, expect, it, vi } from 'vitest'
import { screen } from '@testing-library/react'
import axe from 'axe-core'
import { json, mockFetch, MODELS, OPEN_ME, renderApp, TEAMS } from './utils'

// jsdom cannot lay anything out, so colour contrast is checked in a real browser instead (see frontend/README.md).
// Everything structural (names, roles, labels, list and table markup) is checked here on every run.
const routes = {
  'GET /v1/me': OPEN_ME, 'GET /health': { status: 'ok' }, 'GET /v1/models': MODELS, 'GET /v1/teams': TEAMS,
  'GET /v1/providers': { providers: [{ name: 'ollama', reachable: true }], targets: [], simulation_enabled: false },
  'GET /v1/stats': { by_team: [], by_model: [], totals: { requests: 0, success: 0, errors: 0, rate_limited: 0, budget_exceeded: 0, fallbacks: 0, cost_usd: 0, avg_latency_ms: null }, series: [], bucket_seconds: 60 },
  'GET /v1/requests': { items: [], next_cursor: null },
}

afterEach(() => vi.unstubAllGlobals())

async function violations() {
  const result = await axe.run(document.body, { rules: { 'color-contrast': { enabled: false } } })
  return result.violations.map(v => `${v.id}: ${v.nodes.map(n => n.target.join(' ')).join(', ')}`)
}

describe('accessibility (structure)', () => {
  it.each([
    ['/playground', 'Playground'],
    ['/teams', 'Teams'],
    ['/requests', 'Requests'],
    ['/spend', 'Spend'],
  ])('%s has no axe violations', async (path, heading) => {
    mockFetch({ ...routes, 'GET /v1/teams': json(TEAMS) })
    renderApp(path)
    await screen.findByRole('heading', { name: heading })
    await screen.findByRole('main')
    expect(await violations()).toEqual([])
  })
})
