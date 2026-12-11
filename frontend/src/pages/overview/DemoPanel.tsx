import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import type { ProvidersStatus } from '../../api/types'
import { useAuth } from '../../auth/AuthContext'
import { Badge, Button, Card, describeError, Field, inputClass, Mono, Notice } from '../../components/ui'
import { BoltIcon, CheckIcon, CrossIcon } from '../../components/icons'
import { formatSeconds } from '../../lib/format'
import { remaining } from './ProviderCards'
import { useTestTraffic } from './useTestTraffic'

export function DemoPanel({ providers, fetchedAt, now, onTrafficRunning }: {
  providers: ProvidersStatus; fetchedAt: number; now: number; onTrafficRunning: (running: boolean) => void
}) {
  const { isAdmin, me } = useAuth()
  const queryClient = useQueryClient()
  const teams = useQuery({ queryKey: ['teams'], queryFn: api.teams, enabled: isAdmin })
  const models = useQuery({ queryKey: ['models'], queryFn: api.models })
  const traffic = useTestTraffic()

  const targets = providers.targets
  const [target, setTarget] = useState('')
  const [duration, setDuration] = useState(120)
  const [tier, setTier] = useState('fast')
  const [teamId, setTeamId] = useState('')
  const [count, setCount] = useState(8)

  useEffect(() => { if (!target && targets.length) setTarget(`${targets[0].provider}/${targets[0].model}`) }, [target, targets])
  useEffect(() => {
    if (isAdmin && !teamId && teams.data?.length) {
      // The team with the most headroom, so a demo doesn't end in 429s.
      setTeamId([...teams.data].sort((a, b) => b.requests_per_minute - a.requests_per_minute)[0].team_id)
    }
  }, [isAdmin, teamId, teams.data])
  useEffect(() => { onTrafficRunning(traffic.running) }, [traffic.running, onTrafficRunning])

  const refresh = () => { for (const key of ['providers', 'stats', 'requests-recent']) void queryClient.invalidateQueries({ queryKey: [key] }) }
  const begin = useMutation({
    mutationFn: () => {
      const t = targets.find(x => `${x.provider}/${x.model}` === target)
      if (!t) throw new Error('Choose a model first.')
      return api.startOutage(t.provider, t.model, duration)
    },
    onSuccess: refresh,
  })
  const end = useMutation({ mutationFn: api.endOutages, onSuccess: refresh })

  const active = useMemo(() => targets.filter(t => remaining(t.simulated_outage_ends_in_seconds, fetchedAt, now) !== null && (remaining(t.simulated_outage_ends_in_seconds, fetchedAt, now) ?? 0) > 0), [targets, fetchedAt, now])
  const tiers = Object.keys(models.data ?? {})
  const chosenTeam = teams.data?.find(t => t.team_id === teamId)
  const canSimulate = isAdmin && providers.simulation_enabled
  const done = traffic.results.length

  return (
    <Card title="Failure demo" action={<Badge tone="info" icon={<BoltIcon width={12} height={12} />}>Try it</Badge>}>
      <ol className="mb-4 list-decimal space-y-0.5 pl-5 text-sm text-slate-700 dark:text-slate-300">
        <li>Break a model. The gateway is not told, it has to find out.</li>
        <li>Send test traffic. After a few failures its circuit opens.</li>
        <li>Watch requests move to the fallback, then back when the outage ends.</li>
      </ol>

      {active.length > 0 && (
        <div className="mb-3">
          <Notice tone="warn">
            <strong>Outage active</strong> on {active.map(t => t.model).join(', ')}, ends in{' '}
            <span className="tabular">{formatSeconds(Math.max(...active.map(t => remaining(t.simulated_outage_ends_in_seconds, fetchedAt, now) ?? 0)))}</span>.
          </Notice>
        </div>
      )}

      <div className="grid gap-4 md:grid-cols-2">
        <div className="space-y-3">
          <h3 className="text-sm font-semibold">1. Simulate an outage</h3>
          {!isAdmin ? (
            <p className="text-sm text-slate-600 dark:text-slate-400">Only the admin can break models.</p>
          ) : !providers.simulation_enabled ? (
            <p className="text-sm text-slate-600 dark:text-slate-400">
              Off. Start the gateway with <Mono>ENABLE_OUTAGE_SIMULATION=true</Mono> to turn this on.
            </p>
          ) : (
            <>
              <Field label="Model to break">
                <select value={target} onChange={e => setTarget(e.target.value)} className={inputClass}>
                  {targets.map(t => <option key={`${t.provider}/${t.model}`} value={`${t.provider}/${t.model}`}>{t.provider}/{t.model} ({t.tiers.join(', ')})</option>)}
                </select>
              </Field>
              <Field label="For">
                <select value={duration} onChange={e => setDuration(Number(e.target.value))} className={inputClass}>
                  {[30, 60, 120, 300].map(s => <option key={s} value={s}>{formatSeconds(s)}</option>)}
                </select>
              </Field>
              <div className="flex flex-wrap gap-2">
                <Button variant="danger" disabled={!canSimulate || begin.isPending || !target} onClick={() => begin.mutate()}>
                  <CrossIcon /> Simulate outage
                </Button>
                <Button disabled={end.isPending || active.length === 0} onClick={() => end.mutate()}>End outage now</Button>
              </div>
              {(begin.error || end.error) && <Notice tone="bad">{describeError(begin.error ?? end.error)}</Notice>}
            </>
          )}
        </div>

        <div className="space-y-3">
          <h3 className="text-sm font-semibold">2. Send test traffic</h3>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Tier">
              <select value={tier} onChange={e => setTier(e.target.value)} className={inputClass} disabled={traffic.running}>
                {(tiers.length ? tiers : ['fast']).map(t => <option key={t}>{t}</option>)}
              </select>
            </Field>
            <Field label="Requests">
              <select value={count} onChange={e => setCount(Number(e.target.value))} className={inputClass} disabled={traffic.running}>
                {[4, 8, 12, 20].map(n => <option key={n}>{n}</option>)}
              </select>
            </Field>
          </div>
          {isAdmin && (
            <Field label="Team" hint={chosenTeam ? `${chosenTeam.requests_per_minute} requests a minute, burst ${chosenTeam.burst_capacity}. If it is rate limited the demo waits and carries on.` : undefined}>
              <select value={teamId} onChange={e => setTeamId(e.target.value)} className={inputClass} disabled={traffic.running}>
                {(teams.data ?? []).map(t => <option key={t.team_id}>{t.team_id}</option>)}
              </select>
            </Field>
          )}
          <div className="flex items-center gap-3">
            {traffic.running
              ? <Button variant="danger" onClick={traffic.stop}>Stop</Button>
              : <Button variant="primary" disabled={isAdmin && !teamId} onClick={() => void traffic.start({ tier, teamId: isAdmin ? teamId : undefined, count })}>Send test traffic</Button>}
            {(traffic.running || done > 0) && <span className="tabular text-sm text-slate-600 dark:text-slate-400" role="status">{done} of {traffic.total} sent</span>}
          </div>
          {!isAdmin && <p className="text-xs text-slate-600 dark:text-slate-400">Sent as team {me?.team_id}.</p>}
          {traffic.results.length > 0 && (
            <ul className="flex flex-wrap gap-1.5" aria-label="Test traffic results">
              {traffic.results.map(r => (
                <li key={r.n}>
                  {r.ok ? (
                    <Link to={`/requests/${r.requestId}`} title={`${r.provider}/${r.model}`} className="rounded-full">
                      <Badge tone={r.fallback ? 'info' : 'ok'} icon={r.fallback ? <BoltIcon width={12} height={12} /> : <CheckIcon width={12} height={12} />}>
                        {r.model}{r.fallback ? ' (fallback)' : ''}
                      </Badge>
                    </Link>
                  ) : (
                    <Badge tone="bad" icon={<CrossIcon width={12} height={12} />} title={r.error}>Failed: {r.error && r.error.length > 40 ? `${r.error.slice(0, 40)}…` : r.error}</Badge>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </Card>
  )
}
