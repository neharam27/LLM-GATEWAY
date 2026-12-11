import { useCallback, useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../../api/client'

export interface TrafficResult {
  n: number
  ok: boolean
  provider?: string
  model?: string
  fallback?: boolean
  requestId?: string
  error?: string
}

const GAP_MS = 1200
const sleep = (ms: number, signal: AbortSignal) =>
  new Promise<void>(resolve => {
    const id = window.setTimeout(resolve, ms)
    signal.addEventListener('abort', () => { window.clearTimeout(id); resolve() }, { once: true })
  })

/** Sends a few small requests one after another. Circuits only change when
 *  requests arrive, so this is what makes an outage visible. Paced, so it
 *  doesn't trip the team's rate limit; if it does, it waits and carries on. */
export function useTestTraffic() {
  const queryClient = useQueryClient()
  const [running, setRunning] = useState(false)
  const [total, setTotal] = useState(0)
  const [results, setResults] = useState<TrafficResult[]>([])
  const controller = useRef<AbortController | null>(null)

  const refresh = useCallback(() => {
    for (const key of ['providers', 'stats', 'requests-recent', 'teams']) void queryClient.invalidateQueries({ queryKey: [key] })
  }, [queryClient])

  const start = useCallback(async (opts: { tier: string; teamId?: string; count: number }) => {
    if (controller.current) return
    const ctl = new AbortController()
    controller.current = ctl
    setRunning(true)
    setTotal(opts.count)
    setResults([])
    try {
      for (let n = 1; n <= opts.count && !ctl.signal.aborted; n++) {
        let result: TrafficResult
        for (;;) {
          try {
            const r = await api.chat({
              model: opts.tier, team_id: opts.teamId, max_tokens: 8,
              messages: [{ role: 'user', content: 'Reply with the single word: ok' }],
            })
            result = { n, ok: true, provider: r.provider, model: r.model, fallback: r.served_by_fallback, requestId: r.request_id }
            break
          } catch (e) {
            if (e instanceof ApiError && e.status === 429 && !ctl.signal.aborted) {
              await sleep(((e.retryAfter ?? 5) + 0.3) * 1000, ctl.signal) // wait out the limit, then retry this one
              if (ctl.signal.aborted) { result = { n, ok: false, error: 'stopped' }; break }
              continue
            }
            result = { n, ok: false, error: e instanceof Error ? e.message : String(e), requestId: e instanceof ApiError ? e.requestId ?? undefined : undefined }
            break
          }
        }
        setResults(prev => [...prev, result])
        refresh()
        await sleep(GAP_MS, ctl.signal)
      }
    } finally {
      controller.current = null
      setRunning(false)
      refresh()
    }
  }, [refresh])

  const stop = useCallback(() => controller.current?.abort(), [])
  useEffect(() => () => controller.current?.abort(), [])

  return { running, total, results, start, stop }
}
