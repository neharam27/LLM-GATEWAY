import type { CircuitState, ProvidersStatus, ProviderTarget } from '../../api/types'
import { Badge, Card, Mono, type Tone } from '../../components/ui'
import { CheckIcon, CrossIcon, HalfIcon, AlertIcon } from '../../components/icons'
import { formatSeconds } from '../../lib/format'

const STATE: Record<CircuitState, { tone: Tone; label: string; icon: React.ReactNode; help: string }> = {
  closed: { tone: 'ok', label: 'Healthy', icon: <CheckIcon width={12} height={12} />, help: 'Circuit closed: requests go to this model.' },
  open: { tone: 'bad', label: 'Circuit open', icon: <CrossIcon width={12} height={12} />, help: 'Circuit open: requests skip this model and use the fallback.' },
  half_open: { tone: 'warn', label: 'Testing', icon: <HalfIcon width={12} height={12} />, help: 'Half open: letting a test request through to see if it recovered.' },
}

/** `secondsAtFetch` was true when the data arrived; this subtracts the time since. */
export function remaining(secondsAtFetch: number | null, fetchedAt: number, now: number): number | null {
  if (secondsAtFetch === null) return null
  return Math.max(0, secondsAtFetch - (now - fetchedAt) / 1000)
}

function TargetCard({ t, fetchedAt, now }: { t: ProviderTarget; fetchedAt: number; now: number }) {
  const state = STATE[t.circuit]
  const retry = remaining(t.retry_in_seconds, fetchedAt, now)
  const outage = remaining(t.simulated_outage_ends_in_seconds, fetchedAt, now)

  return (
    <li className={`rounded-lg border p-3 ${t.circuit === 'open' ? 'border-rose-300 dark:border-rose-900' : 'border-slate-200 dark:border-slate-800'} bg-white dark:bg-slate-900`}>
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="truncate font-medium"><Mono>{t.model}</Mono></p>
          <p className="text-xs text-slate-600 dark:text-slate-400">{t.provider} · serves {t.tiers.join(', ')}</p>
        </div>
        <Badge tone={state.tone} icon={state.icon} title={state.help}>{state.label}</Badge>
      </div>

      {t.circuit === 'open' && (
        <p className="mt-2 text-sm">
          {retry !== null && retry > 0.5
            ? <>Retrying in <strong className="tabular">{formatSeconds(retry)}</strong></>
            : 'Will be tried again on the next request'}
        </p>
      )}
      {t.circuit === 'half_open' && <p className="mt-2 text-sm">Sending a test request to see if it has recovered.</p>}
      {t.consecutive_failures > 0 && (
        <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">
          {t.consecutive_failures} of {t.failure_threshold} failures in a row
        </p>
      )}
      {t.last_error && t.circuit !== 'closed' && (
        <p className="mt-1 break-words text-xs text-slate-600 dark:text-slate-400">Last error: <Mono>{t.last_error}</Mono></p>
      )}
      {outage !== null && outage > 0 && (
        <p className="mt-2 flex items-center gap-1.5 text-xs font-medium text-amber-800 dark:text-amber-300">
          <AlertIcon /> Simulated outage, ends in <span className="tabular">{formatSeconds(outage)}</span>
        </p>
      )}
    </li>
  )
}

export function ProviderCards({ data, fetchedAt, now }: { data: ProvidersStatus; fetchedAt: number; now: number }) {
  return (
    <Card title="Providers and models" action={
      <ul className="flex flex-wrap gap-2" aria-label="Provider reachability">
        {data.providers.map(p => (
          <li key={p.name}>
            <Badge tone={p.reachable ? 'ok' : 'bad'} icon={p.reachable ? <CheckIcon width={12} height={12} /> : <CrossIcon width={12} height={12} />}
              title="A health probe made a few seconds ago. A provider can answer probes while one of its models fails.">
              {p.name} {p.reachable ? 'reachable' : 'unreachable'}
            </Badge>
          </li>
        ))}
      </ul>}>
      <ul className="grid gap-3 sm:grid-cols-2">
        {data.targets.map(t => <TargetCard key={`${t.provider}/${t.model}`} t={t} fetchedAt={fetchedAt} now={now} />)}
      </ul>
      <p className="mt-3 text-xs text-slate-600 dark:text-slate-400">
        A circuit only changes when requests arrive: it opens after repeated failures, and a recovery is noticed by the first request after the cooldown.
      </p>
    </Card>
  )
}
