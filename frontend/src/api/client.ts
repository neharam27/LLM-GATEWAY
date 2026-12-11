// The only file that talks to the gateway over HTTP (streaming lives in stream.ts,
// and reuses authHeaders and ApiError from here).
import type {
  ApiKey, Me, ModelsMap, NewApiKey, ProvidersStatus, RequestFilters, RequestPage, RequestRecord,
  Stats, StatsWindow, Team, TeamLimits,
} from './types'

const KEY_STORAGE = 'gateway-api-key'
/** Empty means same origin: the Vite dev proxy, or FastAPI serving the built app. */
const BASE = (import.meta.env.VITE_API_URL as string | undefined) ?? ''

// --- The API key, kept for this browser tab only ---------------------------
export function getApiKey(): string | null {
  try { return sessionStorage.getItem(KEY_STORAGE) } catch { return null }
}
export function setApiKey(key: string | null): void {
  try {
    if (key) sessionStorage.setItem(KEY_STORAGE, key)
    else sessionStorage.removeItem(KEY_STORAGE)
  } catch { /* storage unavailable: the key lives only until reload */ }
}
export function authHeaders(): Record<string, string> {
  const key = getApiKey()
  return key ? { Authorization: `Bearer ${key}` } : {}
}

// A 401 on any request other than the login check means the key stopped working.
let onUnauthorized: (() => void) | null = null
export function setUnauthorizedHandler(fn: (() => void) | null): void { onUnauthorized = fn }

// --- Errors ----------------------------------------------------------------
export interface FieldError { field: string; message: string }

export class ApiError extends Error {
  readonly status: number
  readonly fields: FieldError[]
  /** Seconds from the Retry-After header, if any. */
  readonly retryAfter: number | null
  readonly requestId: string | null

  constructor(status: number, message: string, opts: { fields?: FieldError[]; retryAfter?: number | null; requestId?: string | null } = {}) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.fields = opts.fields ?? []
    this.retryAfter = opts.retryAfter ?? null
    this.requestId = opts.requestId ?? null
  }

  /** The gateway could not be reached at all (no HTTP response). */
  get isNetwork(): boolean { return this.status === 0 }
}

/** `detail` is a string, except for 422 where it is a list of {loc, msg}. */
export function parseDetail(status: number, body: unknown): { message: string; fields: FieldError[] } {
  const detail = (body as { detail?: unknown } | null)?.detail
  if (typeof detail === 'string') return { message: detail, fields: [] }
  if (Array.isArray(detail)) {
    const fields = detail.map((d: { loc?: unknown[]; msg?: string }) => ({
      field: (d.loc ?? []).filter(p => p !== 'body' && p !== 'query' && p !== 'path').join('.'),
      message: d.msg ?? 'invalid',
    }))
    return { message: fields.map(f => (f.field ? `${f.field}: ${f.message}` : f.message)).join('; ') || 'Invalid input', fields }
  }
  return { message: `Request failed (HTTP ${status})`, fields: [] }
}

export async function errorFromResponse(res: Response): Promise<ApiError> {
  let body: unknown = null
  try { body = await res.json() } catch { /* not JSON */ }
  const { message, fields } = parseDetail(res.status, body)
  const retry = Number(res.headers.get('Retry-After'))
  return new ApiError(res.status, message, {
    fields,
    retryAfter: Number.isFinite(retry) && retry > 0 ? retry : null,
    requestId: res.headers.get('X-Request-ID'),
  })
}

export function networkError(): ApiError {
  return new ApiError(0, 'Cannot reach the gateway. Is it running?')
}

interface Options { method?: string; body?: unknown; signal?: AbortSignal; noAuthRedirect?: boolean }

export async function request<T>(path: string, opts: Options = {}): Promise<T> {
  let res: Response
  try {
    res = await fetch(BASE + path, {
      method: opts.method ?? 'GET',
      headers: { ...authHeaders(), ...(opts.body !== undefined ? { 'Content-Type': 'application/json' } : {}) },
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
      signal: opts.signal,
    })
  } catch (e) {
    if (e instanceof DOMException && e.name === 'AbortError') throw e
    throw networkError()
  }
  if (!res.ok) {
    const err = await errorFromResponse(res)
    if (res.status === 401 && !opts.noAuthRedirect) onUnauthorized?.()
    throw err
  }
  if (res.status === 204) return undefined as T
  return res.json() as Promise<T>
}

export function apiUrl(path: string): string { return BASE + path }

function qs(params: Record<string, string | number | undefined | null>): string {
  const sp = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== '') sp.set(k, String(v))
  const s = sp.toString()
  return s ? `?${s}` : ''
}

const enc = encodeURIComponent

export const api = {
  /** Used by the login screen: a 401 here must not bounce back to login. */
  me: (key?: string): Promise<Me> => {
    if (key === undefined) return request<Me>('/v1/me', { noAuthRedirect: true })
    // Check a key before saving it.
    return fetch(BASE + '/v1/me', { headers: { Authorization: `Bearer ${key}` } }).then(
      async res => { if (!res.ok) throw await errorFromResponse(res); return res.json() as Promise<Me> },
      () => { throw networkError() },
    )
  },
  models: () => request<ModelsMap>('/v1/models'),
  providers: () => request<ProvidersStatus>('/v1/providers'),
  stats: (window: StatsWindow, teamId?: string) => request<Stats>(`/v1/stats${qs({ window, team_id: teamId })}`),
  requests: (filters: RequestFilters, cursor?: number | null, limit = 50) =>
    request<RequestPage>(`/v1/requests${qs({ ...filters, limit, cursor })}`),
  request: (id: string) => request<RequestRecord>(`/v1/requests/${enc(id)}`),

  teams: () => request<Team[]>('/v1/teams'),
  saveTeam: (id: string, limits: TeamLimits) => request<Team>(`/v1/teams/${enc(id)}`, { method: 'PUT', body: limits }),
  deleteTeam: (id: string) => request<void>(`/v1/teams/${enc(id)}`, { method: 'DELETE' }),
  keys: (teamId: string) => request<ApiKey[]>(`/v1/teams/${enc(teamId)}/keys`),
  createKey: (teamId: string, name: string) =>
    request<NewApiKey>(`/v1/teams/${enc(teamId)}/keys`, { method: 'POST', body: { name } }),
  revokeKey: (keyId: string) => request<void>(`/v1/keys/${enc(keyId)}`, { method: 'DELETE' }),

  startOutage: (provider: string, model: string, durationSeconds: number) =>
    request<{ provider: string; model: string; ends_in_seconds: number }>('/v1/simulated-outages', {
      method: 'POST', body: { provider, model, duration_seconds: durationSeconds },
    }),
  endOutages: () => request<{ ended: number }>('/v1/simulated-outages', { method: 'DELETE' }),

  /** A plain (non-streaming) chat call, used by the "send test traffic" button. */
  chat: (body: { model: string; team_id?: string; messages: { role: string; content: string }[]; max_tokens?: number }) =>
    request<{ request_id: string; provider: string; model: string; served_by_fallback: boolean }>(
      '/v1/chat/completions', { method: 'POST', body }),
}
