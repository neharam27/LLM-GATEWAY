import { describe, expect, it } from 'vitest'
import { costHint, formatCost, formatMs, formatPercent, formatSeconds } from './format'

describe('format', () => {
  it('rounds durations for reading', () => {
    expect(formatMs(812.4)).toBe('812ms')
    expect(formatMs(1400)).toBe('1.40s')
    expect(formatMs(31_200)).toBe('31.2s')
    expect(formatMs(95_000)).toBe('1m 35s')
    expect(formatMs(null)).toBe('–')
  })
  it('shows tiny costs with enough digits to be meaningful', () => {
    expect(formatCost(0)).toBe('$0')
    expect(formatCost(0.0021)).toBe('$0.0021')
    expect(formatCost(1.236)).toBe('$1.24')
  })
  it('formats percentages and countdowns', () => {
    expect(formatPercent(1)).toBe('100%')
    expect(formatPercent(0.9534)).toBe('95%')
    expect(formatPercent(0.0345)).toBe('3.5%')
    expect(formatPercent(null)).toBe('–')
    expect(formatSeconds(0.2)).toBe('<1s')
    expect(formatSeconds(17.2)).toBe('18s')
  })
})

describe('costHint', () => {
  const ref = { reference_model: 'GPT-4o', saved_usd: 1.5 }
  it('says how much a reference model would have cost, and that it is an estimate', () => {
    expect(costHint(0, 10, ref)).toBe('About $1.50 less than GPT-4o (estimate)')
  })
  it('falls back to "free" for local models, or nothing when there is no traffic', () => {
    expect(costHint(0, 10, { ...ref, saved_usd: 0 })).toBe('Local models are free')
    expect(costHint(0, 10)).toBe('Local models are free')
    expect(costHint(0, 0)).toBeUndefined()
  })
})
