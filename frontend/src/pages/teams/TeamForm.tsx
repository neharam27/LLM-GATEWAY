import { useState, type FormEvent } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../../api/client'
import type { Team } from '../../api/types'
import { Button, Field, inputClass, Modal, Notice, describeError } from '../../components/ui'

export const TEAM_ID_RE = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/

export interface TeamFormValues { id: string; rpm: string; burst: string; budget: string }

/** Returns messages keyed by field; empty when everything is fine. */
export function validateTeam(v: TeamFormValues, existingIds: string[], creating: boolean): Record<string, string> {
  const errors: Record<string, string> = {}
  if (creating) {
    if (!TEAM_ID_RE.test(v.id)) errors.id = 'Use 1 to 64 letters, digits, "_", "." or "-", starting with a letter or digit.'
    else if (existingIds.includes(v.id)) errors.id = 'A team with this id already exists. Edit it instead.'
  }
  const rpm = Number(v.rpm), burst = Number(v.burst), budget = Number(v.budget)
  if (v.rpm.trim() === '' || !Number.isInteger(rpm) || rpm < 1) errors.requests_per_minute = 'Enter a whole number, 1 or more.'
  if (v.burst.trim() === '' || !Number.isInteger(burst) || burst < 1) errors.burst_capacity = 'Enter a whole number, 1 or more.'
  if (v.budget.trim() === '' || Number.isNaN(budget) || budget < 0) errors.daily_budget_usd = 'Enter an amount, 0 or more.'
  return errors
}

export function TeamForm({ team, existingIds, onClose }: { team?: Team; existingIds: string[]; onClose: () => void }) {
  const queryClient = useQueryClient()
  const creating = !team
  const [values, setValues] = useState<TeamFormValues>({
    id: team?.team_id ?? '',
    rpm: String(team?.requests_per_minute ?? 60),
    burst: String(team?.burst_capacity ?? 20),
    budget: String(team?.daily_budget_usd ?? 5),
  })
  const [errors, setErrors] = useState<Record<string, string>>({})

  const save = useMutation({
    mutationFn: () => api.saveTeam(values.id, {
      requests_per_minute: Number(values.rpm), burst_capacity: Number(values.burst), daily_budget_usd: Number(values.budget),
    }),
    onSuccess: async () => { await queryClient.invalidateQueries({ queryKey: ['teams'] }); onClose() },
    onError: e => { if (e instanceof ApiError && e.fields.length) setErrors(Object.fromEntries(e.fields.map(f => [f.field, f.message]))) },
  })

  function submit(e: FormEvent) {
    e.preventDefault()
    const found = validateTeam(values, existingIds, creating)
    setErrors(found)
    if (Object.keys(found).length === 0) save.mutate()
  }
  const set = (k: keyof TeamFormValues) => (e: React.ChangeEvent<HTMLInputElement>) => setValues(v => ({ ...v, [k]: e.target.value }))

  return (
    <Modal title={creating ? 'New team' : `Edit ${team.team_id}`} onClose={onClose}>
      <form onSubmit={submit} className="space-y-3" noValidate>
        {creating && (
          <Field label="Team id" error={errors.id} hint="Callers are identified by this. It cannot be changed later.">
            <input value={values.id} onChange={set('id')} className={`${inputClass} font-mono`} autoComplete="off" aria-invalid={!!errors.id} />
          </Field>
        )}
        <Field label="Requests per minute" error={errors.requests_per_minute} hint="The sustained rate.">
          <input inputMode="numeric" value={values.rpm} onChange={set('rpm')} className={inputClass} aria-invalid={!!errors.requests_per_minute} />
        </Field>
        <Field label="Burst capacity" error={errors.burst_capacity} hint="Most requests allowed at once.">
          <input inputMode="numeric" value={values.burst} onChange={set('burst')} className={inputClass} aria-invalid={!!errors.burst_capacity} />
        </Field>
        <Field label="Daily budget (USD)" error={errors.daily_budget_usd} hint="A budget of 0 blocks the team entirely. Resets at midnight UTC.">
          <input inputMode="decimal" value={values.budget} onChange={set('budget')} className={inputClass} aria-invalid={!!errors.daily_budget_usd} />
        </Field>
        {save.error && !(save.error instanceof ApiError && save.error.fields.length) && <Notice tone="bad">{describeError(save.error)}</Notice>}
        <div className="flex justify-end gap-2 pt-1">
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" disabled={save.isPending}>{save.isPending ? 'Saving…' : creating ? 'Create team' : 'Save changes'}</Button>
        </div>
      </form>
    </Modal>
  )
}
