import { afterEach, describe, expect, it, vi } from 'vitest'
import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { json, mockFetch, MODELS, OPEN_ME, renderApp, sse, TEAMS } from '../../test/utils'

const START = { request_id: 'req1', requested_tier: 'fast', provider: 'ollama', model: 'mistral:7b', served_by_fallback: false }
const DONE = { ...START, id: 'o-1', usage: { input_tokens: 4, output_tokens: 6 }, latency_ms: 1500, cost_usd: 0, finish_reason: 'stop' }

const base = { 'GET /v1/me': OPEN_ME, 'GET /health': { status: 'ok' }, 'GET /v1/models': MODELS, 'GET /v1/teams': TEAMS }

afterEach(() => vi.unstubAllGlobals())

async function ask(text = 'hello') {
  const user = userEvent.setup()
  renderApp('/playground')
  await user.type(await screen.findByLabelText('Message'), text)
  await user.click(screen.getByRole('button', { name: /send/i }))
  return user
}

describe('Playground', () => {
  it('shows the streamed answer, rendered as Markdown, with how it was served', async () => {
    const { calls } = mockFetch({ ...base, 'POST /v1/chat/completions': () => sse(
      ['start', START], ['delta', { content: 'Hello **there**' }], ['done', DONE]) })
    await ask()
    expect(await screen.findByText('there')).toBeInTheDocument()
    expect(screen.getByText('there').tagName).toBe('STRONG')
    expect(await screen.findByText(/4 in \/ 6 out/)).toBeInTheDocument()
    expect(screen.getByText('ollama/mistral:7b')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Details' })).toHaveAttribute('href', '/requests/req1')
    const sent = calls.find(c => c.key === 'POST /v1/chat/completions')!.body as Record<string, unknown>
    expect(sent).toMatchObject({ model: 'fast', team_id: 'team-test', stream: true, temperature: 0.7 })
  })

  it('never turns model output into HTML', async () => {
    mockFetch({ ...base, 'POST /v1/chat/completions': () => sse(
      ['start', START], ['delta', { content: '<img src=x onerror="window.pwned=1"> and <script>window.pwned=2</script>' }], ['done', DONE]) })
    await ask()
    const container = document.body
    await screen.findByText(/4 in \/ 6 out/)
    expect(container.querySelector('img')).toBeNull()
    expect(container.querySelector('article script')).toBeNull()
    expect((window as unknown as { pwned?: number }).pwned).toBeUndefined()
  })

  it('flags a fallback answer', async () => {
    mockFetch({ ...base, 'POST /v1/chat/completions': () => sse(
      ['start', { ...START, model: 'llama3.1:8b', served_by_fallback: true }], ['delta', { content: 'Hi' }], ['done', { ...DONE, model: 'llama3.1:8b', served_by_fallback: true }]) })
    await ask()
    expect(await screen.findByText('Fallback')).toBeInTheDocument()
  })

  it('keeps the partial text and says so when the stream breaks midway', async () => {
    mockFetch({ ...base, 'POST /v1/chat/completions': () => sse(
      ['start', START], ['delta', { content: 'Half an ans' }], ['error', { detail: 'the response was interrupted: connection lost' }]) })
    await ask()
    expect(await screen.findByText('Half an ans')).toBeInTheDocument()
    expect(screen.getByText(/Interrupted: the answer above is incomplete/)).toBeInTheDocument()
  })

  it('stops generation, keeps what arrived, and aborts the request', async () => {
    let aborted = false
    mockFetch({ ...base, 'POST /v1/chat/completions': ({ signal }) => {
      const enc = new TextEncoder()
      const body = new ReadableStream<Uint8Array>({
        start(c) {
          c.enqueue(enc.encode(`event: start\ndata: ${JSON.stringify(START)}\n\nevent: delta\ndata: ${JSON.stringify({ content: 'Partial' })}\n\n`))
          signal?.addEventListener('abort', () => { aborted = true; c.error(new DOMException('aborted', 'AbortError')) })
        },
      })
      return new Response(body, { status: 200 })
    } })
    const user = await ask()
    expect(await screen.findByText('Partial')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /stop/i }))
    expect(await screen.findByText(/^Stopped/)).toBeInTheDocument()
    expect(aborted).toBe(true)
    expect(screen.getByText('Partial')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /send/i })).toBeInTheDocument()
  })

  it('counts down after a rate limit and blocks sending until it passes', async () => {
    mockFetch({ ...base, 'POST /v1/chat/completions': () => json({ detail: 'rate limit exceeded' }, 429, { 'Retry-After': '30', 'X-Request-ID': 'rl1' }) })
    const user = await ask()
    expect(await screen.findByText('Rate limited')).toBeInTheDocument()
    expect(await screen.findByText(/send again in \d+s/i)).toBeInTheDocument()
    await user.type(screen.getByLabelText('Message'), 'again')
    expect(screen.getByRole('button', { name: /send/i })).toBeDisabled()
  })

  it('explains when every provider failed, and links to the path the request took', async () => {
    mockFetch({ ...base, 'POST /v1/chat/completions': () => json({ detail: 'all providers unavailable' }, 502, { 'X-Request-ID': 'dead1' }) })
    await ask()
    expect(await screen.findByText('Every provider failed')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /path this request took/i })).toHaveAttribute('href', '/requests/dead1')
  })

  it('points to the team when the daily budget is used up', async () => {
    mockFetch({ ...base, 'POST /v1/chat/completions': () => json({ detail: 'over budget' }, 402) })
    await ask()
    expect(await screen.findByText('Daily budget used up')).toBeInTheDocument()
    expect(screen.getAllByRole('link', { name: /view the team/i })[0]).toHaveAttribute('href', '/teams')
  })

  it('validates settings before sending', async () => {
    const { calls } = mockFetch({ ...base })
    const user = userEvent.setup()
    renderApp('/playground')
    const temp = await screen.findByLabelText(/temperature/i)
    await user.clear(temp)
    await user.type(temp, '3')
    expect(await screen.findByText(/number from 0 to 2/i)).toBeInTheDocument()
    await user.type(screen.getByLabelText('Message'), 'hi')
    expect(screen.getByRole('button', { name: /send/i })).toBeDisabled()
    expect(calls.some(c => c.key === 'POST /v1/chat/completions')).toBe(false)
  })

  it('warns that the model may still be loading after a few seconds without a token', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      mockFetch({ ...base, 'POST /v1/chat/completions': () => new Promise<Response>(() => {}) })
      await ask()
      expect(await screen.findByText(/waiting for the first token/i)).toBeInTheDocument()
      vi.advanceTimersByTime(6000)
      await waitFor(() => expect(screen.getByText(/may still be loading into memory/i)).toBeInTheDocument())
    } finally {
      vi.useRealTimers()
    }
  })
})
