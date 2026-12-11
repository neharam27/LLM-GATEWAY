// Reading the gateway's server-sent events. EventSource can't POST or send an
// Authorization header, so this uses fetch and parses the stream by hand.
import { ApiError, apiUrl, authHeaders, errorFromResponse, networkError } from './client'
import type { ChatParams, DoneInfo, ServedInfo } from './types'

export interface SseMessage { event: string; data: string }

/** Turns arbitrary chunks of text into complete events. A chunk can end in the
 *  middle of an event, so text is held back until the blank line that closes it. */
export class SseParser {
  private buffer = ''

  push(text: string): SseMessage[] {
    this.buffer += text
    const out: SseMessage[] = []
    // Events end with a blank line; tolerate \r\n and \r line endings.
    const normalised = this.buffer.replace(/\r\n|\r/g, '\n')
    const blocks = normalised.split('\n\n')
    this.buffer = blocks.pop() ?? '' // the last piece has no terminator yet
    for (const block of blocks) {
      const msg = parseBlock(block)
      if (msg) out.push(msg)
    }
    return out
  }
}

function parseBlock(block: string): SseMessage | null {
  let event = 'message'
  const data: string[] = []
  for (const line of block.split('\n')) {
    if (!line || line.startsWith(':')) continue // comment / keep-alive
    const colon = line.indexOf(':')
    const field = colon === -1 ? line : line.slice(0, colon)
    let value = colon === -1 ? '' : line.slice(colon + 1)
    if (value.startsWith(' ')) value = value.slice(1)
    if (field === 'event') event = value
    else if (field === 'data') data.push(value)
  }
  return data.length ? { event, data: data.join('\n') } : null
}

export type ChatEvent =
  | { type: 'start'; info: ServedInfo }
  | { type: 'delta'; content: string }
  | { type: 'done'; info: DoneInfo }
  | { type: 'error'; detail: string }

function toChatEvent(msg: SseMessage): ChatEvent | null {
  let data: Record<string, unknown>
  try { data = JSON.parse(msg.data) } catch { return null }
  switch (msg.event) {
    case 'start': return { type: 'start', info: data as unknown as ServedInfo }
    case 'delta': return { type: 'delta', content: String(data.content ?? '') }
    case 'done': return { type: 'done', info: data as unknown as DoneInfo }
    case 'error': return { type: 'error', detail: String(data.detail ?? 'the response was interrupted') }
    default: return null
  }
}

/** Streams a chat completion. Failures before the first token reject with an
 *  ApiError (they are ordinary HTTP errors). After that, a broken stream yields
 *  an `error` event, including when the connection drops without one. Aborting
 *  the signal rejects with an AbortError, and stops generation on the server. */
export async function* streamChat(params: ChatParams, signal?: AbortSignal): AsyncGenerator<ChatEvent> {
  let res: Response
  try {
    res = await fetch(apiUrl('/v1/chat/completions'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...authHeaders() },
      body: JSON.stringify({ ...params, stream: true }),
      signal,
    })
  } catch (e) {
    if (e instanceof DOMException && e.name === 'AbortError') throw e
    throw networkError()
  }
  if (!res.ok) throw await errorFromResponse(res)
  if (!res.body) throw new ApiError(res.status, 'The gateway sent an empty response.')

  const reader = res.body.getReader()
  const decoder = new TextDecoder() // stream: true below keeps split UTF-8 characters intact
  const parser = new SseParser()
  let finished = false
  try {
    for (;;) {
      let chunk: ReadableStreamReadResult<Uint8Array>
      try {
        chunk = await reader.read()
      } catch (e) {
        if (signal?.aborted || (e instanceof DOMException && e.name === 'AbortError')) throw e
        yield { type: 'error', detail: 'The connection to the gateway was lost.' }
        return
      }
      if (chunk.done) break
      for (const msg of parser.push(decoder.decode(chunk.value, { stream: true }))) {
        const event = toChatEvent(msg)
        if (!event) continue
        if (event.type === 'done' || event.type === 'error') finished = true
        yield event
      }
    }
    for (const msg of parser.push(decoder.decode() + '\n\n')) {
      const event = toChatEvent(msg)
      if (!event) continue
      if (event.type === 'done' || event.type === 'error') finished = true
      yield event
    }
    if (!finished) yield { type: 'error', detail: 'The stream ended before the answer was complete.' }
  } finally {
    reader.cancel().catch(() => {})
  }
}
