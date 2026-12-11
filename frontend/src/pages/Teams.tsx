import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../api/client'
import type { Team } from '../api/types'
import { useAuth } from '../auth/AuthContext'
import { AlertIcon, CheckIcon } from '../components/icons'
import { Badge, Button, Card, EmptyState, ErrorState, Loading, Meter, Modal, Notice, PageHeader, describeError, type Tone } from '../components/ui'
import { formatCost, formatNumber } from '../lib/format'
import { KeysPanel } from './teams/KeysPanel'
import { TeamForm } from './teams/TeamForm'

const WARN_AT = 0.8

function usageTone(fraction: number): Tone { return fraction >= 1 ? 'bad' : fraction >= WARN_AT ? 'warn' : 'ok' }

function UsageBar({ label, used, text, fraction }: { label: string; used: string; text: string; fraction: number }) {
  const tone = usageTone(fraction)
  return (
    <div>
      <div className="mb-1 flex items-center justify-between gap-2 text-sm">
        <span className="font-medium">{label}</span>
        <span className="tabular flex items-center gap-1.5">
          {used}
          {fraction >= 1 ? <Badge tone="bad" icon={<AlertIcon width={12} height={12} />}>Exhausted</Badge>
            : fraction >= WARN_AT ? <Badge tone="warn" icon={<AlertIcon width={12} height={12} />}>Over 80%</Badge> : null}
        </span>
      </div>
      <Meter fraction={fraction} tone={tone} label={`${label}: ${text}`} />
    </div>
  )
}

function TeamCard({ team, admin }: { team: Team; admin: boolean }) {
  const queryClient = useQueryClient()
  const [editing, setEditing] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [showKeys, setShowKeys] = useState(false)
  const { usage } = team
  const blocked = team.daily_budget_usd === 0
  const budgetFraction = blocked ? 1 : usage.spent_today_usd / team.daily_budget_usd
  const rateUsed = 1 - Math.min(1, Math.max(0, usage.requests_available_now / team.burst_capacity))

  const remove = useMutation({
    mutationFn: () => api.deleteTeam(team.team_id),
    onSuccess: async () => { setDeleting(false); await queryClient.invalidateQueries({ queryKey: ['teams'] }) },
  })

  return (
    <Card title={<span className="font-mono text-[0.9rem]">{team.team_id}</span>} action={
      admin ? (
        <div className="flex gap-2">
          <Button small onClick={() => setEditing(true)}>Edit</Button>
          <Button small variant="danger" onClick={() => setDeleting(true)}>Delete</Button>
        </div>
      ) : undefined}>
      <div className="space-y-4">
        {blocked && <Notice tone="bad">This team is blocked: its daily budget is $0.</Notice>}
        <UsageBar label="Budget today" used={`${formatCost(usage.spent_today_usd)} of ${formatCost(team.daily_budget_usd)}`}
          text={`${formatCost(usage.spent_today_usd)} of ${formatCost(team.daily_budget_usd)} spent`} fraction={budgetFraction} />
        <UsageBar label="Request burst available" used={`${formatNumber(Math.floor(usage.requests_available_now))} of ${formatNumber(team.burst_capacity)} left`}
          text={`${Math.floor(usage.requests_available_now)} of ${team.burst_capacity} requests available`} fraction={rateUsed} />
        <div className="flex flex-wrap gap-x-6 gap-y-1 text-sm text-slate-600 dark:text-slate-400">
          <dl className="flex flex-wrap gap-x-6 gap-y-1">
            <div><dt className="inline">Sustained rate: </dt><dd className="tabular inline text-slate-900 dark:text-slate-100">{formatNumber(team.requests_per_minute)}/min</dd></div>
            <div><dt className="inline">Burst: </dt><dd className="tabular inline text-slate-900 dark:text-slate-100">{formatNumber(team.burst_capacity)}</dd></div>
          </dl>
          {usage.budget_warning && !usage.over_budget && !blocked && <div className="text-amber-800 dark:text-amber-300">Close to today's budget</div>}
          {!usage.budget_warning && !blocked && rateUsed < WARN_AT && <div className="inline-flex items-center gap-1"><CheckIcon width={12} height={12} /> Within limits</div>}
        </div>
        <p className="text-sm"><Link className="text-accent-700 underline dark:text-accent-500" to={`/requests?team=${encodeURIComponent(team.team_id)}`}>View this team's requests</Link></p>
        {admin && (
          <div>
            <Button small onClick={() => setShowKeys(s => !s)} aria-expanded={showKeys}>{showKeys ? 'Hide API keys' : 'API keys'}</Button>
            {showKeys && <div className="mt-3"><KeysPanel teamId={team.team_id} /></div>}
          </div>
        )}
      </div>

      {editing && <TeamForm team={team} existingIds={[]} onClose={() => setEditing(false)} />}
      {deleting && (
        <Modal title={`Delete ${team.team_id}?`} onClose={() => setDeleting(false)}>
          <p className="mb-2 text-sm">This removes the team and <strong>revokes all of its API keys</strong> straight away. Anything using them will stop working.</p>
          <p className="mb-3 text-sm text-slate-600 dark:text-slate-400">Its request history is kept.</p>
          {remove.error && <div className="mb-3"><Notice tone="bad">{describeError(remove.error)}</Notice></div>}
          <div className="flex justify-end gap-2">
            <Button onClick={() => setDeleting(false)}>Cancel</Button>
            <Button variant="danger" disabled={remove.isPending} onClick={() => remove.mutate()}>Delete team</Button>
          </div>
        </Modal>
      )}
    </Card>
  )
}

export function Teams() {
  const { isAdmin } = useAuth()
  const teams = useQuery({ queryKey: ['teams'], queryFn: api.teams, refetchInterval: 10_000 })
  const [creating, setCreating] = useState(false)

  return (
    <>
      <PageHeader title="Teams" subtitle={isAdmin ? 'Limits, spending and API keys.' : 'Your team’s limits and spending.'}
        actions={isAdmin ? <Button variant="primary" onClick={() => setCreating(true)}>New team</Button> : undefined} />
      {teams.isLoading ? <Loading label="Loading teams" /> : teams.error ? <ErrorState error={teams.error} onRetry={() => void teams.refetch()} /> :
        teams.data?.length === 0 ? <EmptyState title="No teams yet">{isAdmin ? 'Create one to give a caller its own limits and budget.' : 'This key has no team.'}</EmptyState> : (
          <div className="grid gap-4 lg:grid-cols-2">
            {teams.data?.map(t => <TeamCard key={t.team_id} team={t} admin={isAdmin} />)}
          </div>
        )}
      {creating && <TeamForm existingIds={(teams.data ?? []).map(t => t.team_id)} onClose={() => setCreating(false)} />}
    </>
  )
}
