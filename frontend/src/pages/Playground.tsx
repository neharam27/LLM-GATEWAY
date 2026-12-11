import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, ApiError } from '../api/client'
import { useAuth } from '../auth/AuthContext'
import { Button, Card, EmptyState, Field, inputClass, Notice, PageHeader } from '../components/ui'
import { SendIcon, StopIcon } from '../components/icons'
import { explainError } from '../lib/errors'
import { useNow } from '../lib/useNow'
import { MessageView } from './playground/MessageView'
import { useChat } from './playground/useChat'

export function Playground() {
  const { isAdmin, me } = useAuth()
  const models = useQuery({ queryKey: ['models'], queryFn: api.models })
  const teams = useQuery({ queryKey: ['teams'], queryFn: api.teams, enabled: isAdmin })
  const { turns, busy, send, stop, clear } = useChat()

  const [tier, setTier] = useState('fast')
  const [teamId, setTeamId] = useState('')
  const [temperature, setTemperature] = useState('0.7')
  const [maxTokens, setMaxTokens] = useState('')
  const [text, setText] = useState('')
  const [blockedUntil, setBlockedUntil] = useState(0)
  const [startedAt, setStartedAt] = useState(Date.now())
  const log = useRef<HTMLDivElement>(null)
  const stick = useRef(true)

  const tiers = useMemo(() => Object.keys(models.data ?? {}), [models.data])
  useEffect(() => {
    if (tiers.length && !tiers.includes(tier)) setTier(tiers.includes('fast') ? 'fast' : tiers[0])
  }, [tiers, tier])
  useEffect(() => {
    if (isAdmin && !teamId && teams.data?.length) {
      setTeamId(teams.data.find(t => t.team_id === 'team-test')?.team_id ?? teams.data[0].team_id)
    }
  }, [isAdmin, teamId, teams.data])

  // Keep the newest text in view, unless the reader has scrolled up.
  useEffect(() => {
    const el = log.current
    if (el && stick.current) el.scrollTop = el.scrollHeight
  }, [turns])

  // A 429 pauses sending until Retry-After has passed.
  const last = turns[turns.length - 1]
  const lastError = last?.error
  useEffect(() => {
    if (lastError instanceof ApiError && lastError.status === 429 && lastError.retryAfter) {
      setBlockedUntil(Date.now() + lastError.retryAfter * 1000)
    }
  }, [lastError])
  const now = useNow(blockedUntil > Date.now())
  const waitSeconds = Math.max(0, Math.ceil((blockedUntil - now) / 1000))

  // 422 field errors land next to the field they are about.
  const fieldErrors = useMemo(() => {
    const out: Record<string, string> = {}
    if (lastError instanceof ApiError) for (const f of lastError.fields) out[f.field] = f.message
    return out
  }, [lastError])

  const temp = Number(temperature)
  const tempInvalid = temperature.trim() === '' || Number.isNaN(temp) || temp < 0 || temp > 2
  const max = maxTokens.trim() === '' ? undefined : Number(maxTokens)
  const maxInvalid = max !== undefined && (!Number.isInteger(max) || max < 1)
  const needsTeam = isAdmin && !teamId
  const canSend = !busy && text.trim().length > 0 && !tempInvalid && !maxInvalid && !needsTeam && waitSeconds === 0

  function submit() {
    if (!canSend) return
    const message = text.trim()
    setText('')
    setStartedAt(Date.now())
    stick.current = true
    void send(message, { tier, teamId: isAdmin ? teamId : undefined, temperature: temp, maxTokens: max })
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit() }
  }

  const tierInfo = models.data?.[tier]

  return (
    <>
      <PageHeader title="Playground" subtitle="Ask for a tier, never a model. The gateway decides who answers."
        actions={<Button small onClick={clear} disabled={turns.length === 0}>Clear conversation</Button>} />

      <div className="grid gap-4 lg:grid-cols-[1fr_16rem]">
        <div className="flex min-h-[28rem] flex-col rounded-lg border border-slate-200 bg-slate-100/60 dark:border-slate-800 dark:bg-slate-900/40">
          <div ref={log} role="log" aria-label="Conversation" tabIndex={0}
            onScroll={e => { const el = e.currentTarget; stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80 }}
            className="max-h-[60vh] flex-1 space-y-4 overflow-y-auto p-4">
            {turns.length === 0
              ? <EmptyState title="Start a conversation">Pick a tier, type a message, and watch which model answers. Details for every reply link to the request log.</EmptyState>
              : turns.map(t => <MessageView key={t.id} turn={t} startedAt={startedAt} />)}
          </div>

          <div className="border-t border-slate-200 p-3 dark:border-slate-800">
            {waitSeconds > 0 && (
              <div className="mb-2"><Notice tone="warn">Rate limited. You can send again in {waitSeconds}s.</Notice></div>
            )}
            <div className="flex items-end gap-2">
              <textarea value={text} onChange={e => setText(e.target.value)} onKeyDown={onKeyDown} rows={2} aria-label="Message"
                placeholder="Message the gateway. Enter to send, Shift+Enter for a new line."
                className={`${inputClass} resize-y`} />
              {busy
                ? <Button variant="danger" onClick={stop}><StopIcon /> Stop</Button>
                : <Button variant="primary" onClick={submit} disabled={!canSend}><SendIcon /> Send</Button>}
            </div>
          </div>
        </div>

        <aside aria-label="Settings" className="space-y-3">
          <Card>
            <div className="space-y-3">
              <Field label="Tier" hint={tierInfo ? `${tierInfo.primary.model}${tierInfo.fallbacks.length ? `, then ${tierInfo.fallbacks.map(f => f.model).join(', ')}` : ''}` : undefined}>
                <select value={tier} onChange={e => setTier(e.target.value)} className={inputClass} disabled={busy}>
                  {(tiers.length ? tiers : [tier]).map(t => <option key={t}>{t}</option>)}
                </select>
              </Field>
              {isAdmin ? (
                <Field label="Team" hint="Whose limits and budget this uses." error={needsTeam && !teams.isLoading ? 'Pick a team.' : fieldErrors.team_id}>
                  <select value={teamId} onChange={e => setTeamId(e.target.value)} className={inputClass} disabled={busy}>
                    {!teamId && <option value="">Choose…</option>}
                    {(teams.data ?? []).map(t => <option key={t.team_id}>{t.team_id}</option>)}
                  </select>
                </Field>
              ) : (
                <p className="text-sm text-slate-600 dark:text-slate-400">Team: <strong>{me?.team_id}</strong></p>
              )}
              <Field label="Temperature (0 to 2)" error={tempInvalid ? 'Enter a number from 0 to 2.' : fieldErrors.temperature}>
                <input type="number" step="0.1" min={0} max={2} value={temperature} onChange={e => setTemperature(e.target.value)} className={inputClass} aria-invalid={tempInvalid} />
              </Field>
              <Field label="Max tokens" hint="Blank means no limit." error={maxInvalid ? 'Enter a whole number, 1 or more.' : fieldErrors.max_tokens}>
                <input type="number" step="1" min={1} value={maxTokens} onChange={e => setMaxTokens(e.target.value)} className={inputClass} aria-invalid={maxInvalid} />
              </Field>
            </div>
          </Card>
          {models.error && <Notice tone="bad">Could not load tiers: {explainError(models.error).body}</Notice>}
          {teams.error && <Notice tone="bad">Could not load teams: {explainError(teams.error).body}</Notice>}
        </aside>
      </div>
    </>
  )
}
