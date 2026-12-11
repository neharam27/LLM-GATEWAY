import { describe, expect, it } from 'vitest'
import type { RequestRecord } from '../api/types'
import { mergeRequests } from './Requests'
import { summarize } from './RequestDetail'
import { validateTeam } from './teams/TeamForm'

const rec = (id: string, created_at: number, extra: Partial<RequestRecord> = {}): RequestRecord => ({
  id, created_at, team_id: 't', tier: 'fast', provider: 'ollama', model: 'a', outcome: 'success', status_code: 200, stream: false,
  latency_ms: 1, first_token_ms: null, input_tokens: 1, output_tokens: 1, tokens_estimated: false, cost_usd: 0, served_by_fallback: false,
  error: null, attempts: [], ...extra,
})

describe('mergeRequests', () => {
  it('keeps rows already shown exactly as they were, and adds only new ones', () => {
    const a = rec('a', 10), b = rec('b', 20)
    const before = [b, a]
    const merged = mergeRequests(before, [rec('c', 30), { ...b, latency_ms: 999 }, a])
    expect(merged.map(r => r.id)).toEqual(['c', 'b', 'a'])
    expect(merged[1]).toBe(b) // same object: not replaced, so nothing re-renders or shifts
  })
  it('returns the same array when nothing is new', () => {
    const before = [rec('a', 1)]
    expect(mergeRequests(before, [rec('a', 1)])).toBe(before)
  })
  it('puts older pages below the newer ones', () => {
    expect(mergeRequests([rec('b', 20)], [rec('a', 10)]).map(r => r.id)).toEqual(['b', 'a'])
  })
})

describe('summarize', () => {
  it('explains a fallback caused by a failure', () => {
    const r = rec('x', 1, { served_by_fallback: true, model: 'b', attempts: [
      { provider: 'o', model: 'a', outcome: 'failed', duration_ms: 3, error: 'HTTP 503' },
      { provider: 'o', model: 'b', outcome: 'success', duration_ms: 9, error: null }] })
    expect(summarize(r)).toBe('a failed, so the gateway fell back to b, which answered.')
  })
  it('explains a fallback caused by an open circuit', () => {
    const r = rec('x', 1, { served_by_fallback: true, attempts: [
      { provider: 'o', model: 'a', outcome: 'skipped', duration_ms: 0, error: 'circuit open' },
      { provider: 'o', model: 'b', outcome: 'success', duration_ms: 9, error: null }] })
    expect(summarize(r)).toMatch(/a was being skipped because its circuit breaker was open/)
  })
  it('explains rejections that never reached a model', () => {
    expect(summarize(rec('x', 1, { outcome: 'rate_limited', model: null }))).toMatch(/rate limit/)
    expect(summarize(rec('x', 1, { outcome: 'budget_exceeded', model: null }))).toMatch(/budget/)
  })
})

describe('validateTeam', () => {
  const ok = { id: 'new-team', rpm: '60', burst: '20', budget: '5' }
  it('accepts good input', () => expect(validateTeam(ok, [], true)).toEqual({}))
  it('rejects a bad or duplicate id only when creating', () => {
    expect(validateTeam({ ...ok, id: '-bad' }, [], true).id).toBeTruthy()
    expect(validateTeam({ ...ok, id: 'has space' }, [], true).id).toBeTruthy()
    expect(validateTeam(ok, ['new-team'], true).id).toMatch(/already exists/)
    expect(validateTeam({ ...ok, id: '' }, ['x'], false)).toEqual({})
  })
  it('rejects bad limits', () => {
    const e = validateTeam({ ...ok, rpm: '0', burst: '1.5', budget: '-1' }, [], true)
    expect(Object.keys(e).sort()).toEqual(['burst_capacity', 'daily_budget_usd', 'requests_per_minute'])
    expect(validateTeam({ ...ok, budget: '0' }, [], true)).toEqual({}) // 0 is allowed: it blocks the team
  })
})

describe('answeredBy', () => {
  it('names the model only when one answered', async () => {
    const { answeredBy } = await import('../lib/request')
    expect(answeredBy({ outcome: 'success', model: 'a' })).toBe('a')
    expect(answeredBy({ outcome: 'error', model: 'a' })).toBeNull() // the last model tried, not an answerer
    expect(answeredBy({ outcome: 'rate_limited', model: null })).toBeNull()
  })
})
