import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError } from '../../api/client'
import { streamChat } from '../../api/stream'
import type { ChatMessage, DoneInfo, ServedInfo } from '../../api/types'

export type MessageStatus = 'streaming' | 'done' | 'stopped' | 'interrupted' | 'failed'

export interface ChatTurn {
  id: number
  role: 'user' | 'assistant'
  content: string
  status: MessageStatus
  served?: ServedInfo
  done?: DoneInfo
  /** Client-measured time to the first token, in ms. */
  firstTokenMs?: number
  error?: ApiError
  /** Message for an interrupted stream. */
  interruption?: string
}

export interface SendParams {
  tier: string
  teamId?: string
  temperature: number
  maxTokens?: number
}

let nextId = 1

export function useChat() {
  const [turns, setTurns] = useState<ChatTurn[]>([])
  const [busy, setBusy] = useState(false)
  const controller = useRef<AbortController | null>(null)
  const turnsRef = useRef<ChatTurn[]>([])
  turnsRef.current = turns

  const patch = useCallback((id: number, change: Partial<ChatTurn> | ((t: ChatTurn) => Partial<ChatTurn>)) => {
    setTurns(all => all.map(t => (t.id === id ? { ...t, ...(typeof change === 'function' ? change(t) : change) } : t)))
  }, [])

  const send = useCallback(async (text: string, params: SendParams) => {
    if (controller.current) return
    // The server keeps no conversation: send everything said so far that has content.
    const history: ChatMessage[] = turnsRef.current
      .filter(t => t.content && t.status !== 'failed')
      .map(t => ({ role: t.role, content: t.content }))
    const user: ChatTurn = { id: nextId++, role: 'user', content: text, status: 'done' }
    const reply: ChatTurn = { id: nextId++, role: 'assistant', content: '', status: 'streaming' }
    setTurns(all => [...all, user, reply])
    setBusy(true)

    const ctl = new AbortController()
    controller.current = ctl
    const startedAt = performance.now()
    let sawFirstToken = false
    try {
      for await (const event of streamChat({
        model: params.tier,
        team_id: params.teamId,
        temperature: params.temperature,
        max_tokens: params.maxTokens,
        messages: [...history, { role: 'user', content: text }],
      }, ctl.signal)) {
        if (event.type === 'start') patch(reply.id, { served: event.info })
        else if (event.type === 'delta') {
          const firstTokenMs = sawFirstToken ? undefined : performance.now() - startedAt
          sawFirstToken = true
          patch(reply.id, t => ({ content: t.content + event.content, ...(firstTokenMs !== undefined ? { firstTokenMs } : {}) }))
        } else if (event.type === 'done') patch(reply.id, { status: 'done', done: event.info })
        else patch(reply.id, { status: 'interrupted', interruption: event.detail })
      }
      patch(reply.id, t => (t.status === 'streaming' ? { status: 'done' } : {}))
    } catch (e) {
      if (e instanceof DOMException && e.name === 'AbortError') patch(reply.id, { status: 'stopped' })
      else patch(reply.id, { status: 'failed', error: e instanceof ApiError ? e : new ApiError(0, String(e)) })
    } finally {
      if (controller.current === ctl) {
        controller.current = null
        setBusy(false)
      }
    }
  }, [patch])

  const stop = useCallback(() => controller.current?.abort(), [])
  const clear = useCallback(() => {
    controller.current?.abort()
    controller.current = null
    setBusy(false)
    setTurns([])
  }, [])

  // Leaving the page stops generation.
  useEffect(() => () => controller.current?.abort(), [])

  return { turns, busy, send, stop, clear }
}
