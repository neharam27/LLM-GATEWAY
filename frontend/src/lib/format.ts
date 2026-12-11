// Rounding for reading, not raw floats.

export function formatMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || Number.isNaN(ms)) return '–'
  if (ms < 1000) return `${Math.round(ms)}ms`
  if (ms < 60_000) return `${(ms / 1000).toFixed(ms < 10_000 ? 2 : 1)}s`
  return `${Math.floor(ms / 60_000)}m ${Math.round((ms % 60_000) / 1000)}s`
}

/** The line under the Cost tile: what was spent, and what a reference model would have charged. */
export function costHint(
  costUsd: number, answered: number,
  savings?: { reference_model: string; saved_usd: number },
): string | undefined {
  if (savings && savings.saved_usd > 0) return `About ${formatCost(savings.saved_usd)} less than ${savings.reference_model} (estimate)`
  if (costUsd === 0 && answered > 0) return 'Local models are free'
  return undefined
}

export function formatCost(usd: number | null | undefined): string {
  if (usd === null || usd === undefined) return '–'
  if (usd === 0) return '$0'
  if (usd < 0.01) return `$${usd.toFixed(4)}`
  if (usd < 100) return `$${usd.toFixed(2)}`
  return `$${Math.round(usd).toLocaleString('en-US')}`
}

export function formatNumber(n: number | null | undefined): string {
  if (n === null || n === undefined) return '–'
  if (Math.abs(n) >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`
  if (Math.abs(n) >= 10_000) return `${(n / 1000).toFixed(1)}k`
  return n.toLocaleString('en-US')
}

export function formatPercent(fraction: number | null | undefined): string {
  if (fraction === null || fraction === undefined || Number.isNaN(fraction)) return '–'
  const pct = fraction * 100
  return `${pct >= 99.95 || pct === 0 ? Math.round(pct) : pct.toFixed(pct < 10 ? 1 : 0)}%`
}

export function formatSeconds(s: number): string {
  if (s < 1) return '<1s'
  if (s < 60) return `${Math.ceil(s)}s`
  return `${Math.floor(s / 60)}m ${Math.ceil(s % 60)}s`
}

/** `timestamp` is Unix seconds. */
export function formatClock(timestamp: number, withSeconds = true): string {
  return new Date(timestamp * 1000).toLocaleTimeString([], {
    hour: '2-digit', minute: '2-digit', ...(withSeconds ? { second: '2-digit' } : {}),
  })
}

export function formatDateTime(timestamp: number): string {
  return new Date(timestamp * 1000).toLocaleString([], {
    month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit',
  })
}

export function formatAgo(timestamp: number, now = Date.now() / 1000): string {
  const s = Math.max(0, now - timestamp)
  if (s < 5) return 'just now'
  if (s < 60) return `${Math.floor(s)}s ago`
  if (s < 3600) return `${Math.floor(s / 60)}m ago`
  if (s < 86_400) return `${Math.floor(s / 3600)}h ago`
  return `${Math.floor(s / 86_400)}d ago`
}
