import type { AttemptOutcome, RequestOutcome } from '../api/types'
import { Badge, type Tone } from './ui'
import { AlertIcon, CheckIcon, ClockIcon, CrossIcon, SkipIcon, StopIcon } from './icons'

const OUTCOMES: Record<RequestOutcome, { tone: Tone; label: string; icon: React.ReactNode }> = {
  success: { tone: 'ok', label: 'Success', icon: <CheckIcon width={12} height={12} /> },
  rate_limited: { tone: 'warn', label: 'Rate limited', icon: <ClockIcon width={12} height={12} /> },
  budget_exceeded: { tone: 'warn', label: 'Over budget', icon: <AlertIcon width={12} height={12} /> },
  bad_request: { tone: 'neutral', label: 'Bad request', icon: <AlertIcon width={12} height={12} /> },
  error: { tone: 'bad', label: 'Failed', icon: <CrossIcon width={12} height={12} /> },
  cancelled: { tone: 'neutral', label: 'Cancelled', icon: <StopIcon width={10} height={10} /> },
}

export function OutcomeBadge({ outcome }: { outcome: RequestOutcome }) {
  const o = OUTCOMES[outcome] ?? { tone: 'neutral' as const, label: outcome, icon: null }
  return <Badge tone={o.tone} icon={o.icon}>{o.label}</Badge>
}

const ATTEMPTS: Record<AttemptOutcome, { tone: Tone; label: string; icon: React.ReactNode }> = {
  success: { tone: 'ok', label: 'Served', icon: <CheckIcon width={12} height={12} /> },
  failed: { tone: 'bad', label: 'Failed', icon: <CrossIcon width={12} height={12} /> },
  skipped: { tone: 'neutral', label: 'Skipped', icon: <SkipIcon width={12} height={12} /> },
}

export function AttemptBadge({ outcome }: { outcome: AttemptOutcome }) {
  const o = ATTEMPTS[outcome]
  return <Badge tone={o.tone} icon={o.icon}>{o.label}</Badge>
}
