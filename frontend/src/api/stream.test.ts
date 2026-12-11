import { afterEach, describe, expect, it, vi } from 'vitest'
import { SseParser, streamChat, type ChatEvent } from './stream'
import { ApiError } from './client'

const frame = (event: string, data: object) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`
const START = { request_id: 'r1', requested_tier: 'fast', provider: 'ollama', model: 'm', served_by_fallback: false }
const DONE = { ...START, id: 'x', usage: { input_tokens: 1, output_tokens: 2 }, latency_ms: 5, cost_usd: 0, finish_reason: 'stop' }
const PARAMS = { model: 'fast', temperature: 0.7, messages: [{ role: 'user' as const, content: 'hi' }] }

function streamOf(parts: (string | Uint8Array)[], opts: { failAfter?: boolean } = {}): Response {
  const enc = new TextEncoder()
  let i = 0
  const body = new ReadableStream<Uint8Array>({
    pull(controller) {
      if (i < parts.length) {
        const p = parts[i++]
        controller.enqueue(typeof p === 'string' ? enc.encode(p) : p)
      } else if (opts.failAfter) controller.error(new TypeError('network'))
      else controller.close()
    },
  })
  return new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } })
}

async function collect(gen: AsyncGenerator<ChatEvent>) {
  const out: ChatEvent[] = []
  for await (const e of gen) out.push(e)
  return out
}

afterEach(() => vi.unstubAllGlobals())

describe('SseParser', () => {
  it('parses events delivered whole', () => {
    const msgs = new SseParser().push(frame('delta', { content: 'a' }) + frame('delta', { content: 'b' }))
    expect(msgs.map(m => m.event)).toEqual(['delta', 'delta'])
  })

  it('holds back an event cut off in the middle, however small the pieces', () => {
    const text = frame('start', START) + frame('delta', { content: 'hello' })
    const parser = new SseParser()
    const got: string[] = []
    for (const ch of text) got.push(...parser.push(ch).map(m => m.event))
    expect(got).toEqual(['start', 'delta'])
  })

  it('handles CRLF line endings, comments and multi-line data', () => {
    const msgs = new SseParser().push(': keep-alive\r\n\r\nevent: delta\r\ndata: one\r\ndata: two\r\n\r\n')
    expect(msgs).toEqual([{ event: 'delta', data: 'one\ntwo' }])
  })
})

describe('streamChat', () => {
  it('yields start, deltas, then done', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => streamOf([
      frame('start', START), frame('delta', { content: 'Hello ' }), frame('delta', { content: 'world' }), frame('done', DONE),
    ])))
    const events = await collect(streamChat(PARAMS))
    expect(events.map(e => e.type)).toEqual(['start', 'delta', 'delta', 'done'])
    const text = events.flatMap(e => (e.type === 'delta' ? [e.content] : [])).join('')
    expect(text).toBe('Hello world')
  })

  it('reassembles events and multi-byte characters split across network chunks', async () => {
    const bytes = new TextEncoder().encode(frame('start', START) + frame('delta', { content: 'héllo 日本 🙂' }) + frame('done', DONE))
    const parts: Uint8Array[] = []
    for (let i = 0; i < bytes.length; i += 3) parts.push(bytes.slice(i, i + 3)) // splits characters mid-byte
    vi.stubGlobal('fetch', vi.fn(async () => streamOf(parts)))
    const events = await collect(streamChat(PARAMS))
    const delta = events.find(e => e.type === 'delta')
    expect(delta).toEqual({ type: 'delta', content: 'héllo 日本 🙂' })
    expect(events.at(-1)?.type).toBe('done')
  })

  it('passes through an error event sent midway, keeping the earlier text', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => streamOf([
      frame('start', START), frame('delta', { content: 'Partial' }), frame('error', { detail: 'the response was interrupted: x' }),
    ])))
    const events = await collect(streamChat(PARAMS))
    expect(events.map(e => e.type)).toEqual(['start', 'delta', 'error'])
  })

  it('reports an error when the connection drops without a done event', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => streamOf([frame('start', START), frame('delta', { content: 'Hi' })], { failAfter: true })))
    const events = await collect(streamChat(PARAMS))
    expect(events.at(-1)).toMatchObject({ type: 'error' })
  })

  it('reports an error when the stream simply ends early', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => streamOf([frame('start', START), frame('delta', { content: 'Hi' })])))
    const events = await collect(streamChat(PARAMS))
    expect(events.at(-1)).toMatchObject({ type: 'error' })
  })

  it('turns an HTTP failure before the first token into an ApiError', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(
      JSON.stringify({ detail: 'rate limit exceeded' }), { status: 429, headers: { 'Retry-After': '4.5', 'Content-Type': 'application/json' } },
    )))
    await expect(collect(streamChat(PARAMS))).rejects.toMatchObject({ status: 429, retryAfter: 4.5, message: 'rate limit exceeded' })
  })

  it('reads the list form of 422 errors', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(
      JSON.stringify({ detail: [{ loc: ['body', 'temperature'], msg: 'must be at most 2', type: 'x' }] }), { status: 422 },
    )))
    const err = await collect(streamChat(PARAMS)).catch(e => e)
    expect(err).toBeInstanceOf(ApiError)
    expect(err.fields).toEqual([{ field: 'temperature', message: 'must be at most 2' }])
  })

  it('rejects with an AbortError when stopped', async () => {
    const controller = new AbortController()
    vi.stubGlobal('fetch', vi.fn(async (_url: string, init: RequestInit) => {
      const body = new ReadableStream<Uint8Array>({
        start(c) {
          c.enqueue(new TextEncoder().encode(frame('start', START)))
          init.signal?.addEventListener('abort', () => c.error(new DOMException('aborted', 'AbortError')))
        },
      })
      return new Response(body, { status: 200 })
    }))
    const gen = streamChat(PARAMS, controller.signal)
    expect((await gen.next()).value).toMatchObject({ type: 'start' })
    controller.abort()
    await expect(gen.next()).rejects.toMatchObject({ name: 'AbortError' })
  })

  it('reports an unreachable gateway as a network error', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('Failed to fetch') }))
    const err = await collect(streamChat(PARAMS)).catch(e => e)
    expect(err).toMatchObject({ status: 0 })
  })
})
