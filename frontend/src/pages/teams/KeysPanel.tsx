import { useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../../api/client'
import type { ApiKey, NewApiKey } from '../../api/types'
import { useAuth } from '../../auth/AuthContext'
import { Button, CopyButton, EmptyState, ErrorState, Field, inputClass, Loading, Modal, Mono, Notice, describeError } from '../../components/ui'
import { formatDateTime } from '../../lib/format'

function NewKeyDialog({ created, onClose }: { created: NewApiKey; onClose: () => void }) {
  return (
    <Modal title="Copy this key now" onClose={onClose}>
      <div className="space-y-3">
        <Notice tone="warn">This is the only time the key is shown. It cannot be looked up again, only revoked and replaced.</Notice>
        <p className="text-sm">Key <strong>{created.name}</strong> for team <strong>{created.team_id}</strong></p>
        <div className="break-all rounded-md border border-slate-300 bg-slate-100 p-3 dark:border-slate-600 dark:bg-slate-800"><Mono>{created.key}</Mono></div>
        <div className="flex justify-between gap-2">
          <CopyButton text={created.key} label="Copy key" />
          <Button variant="primary" onClick={onClose}>I have saved it</Button>
        </div>
      </div>
    </Modal>
  )
}

export function KeysPanel({ teamId }: { teamId: string }) {
  const { openMode } = useAuth()
  const queryClient = useQueryClient()
  const keys = useQuery({ queryKey: ['keys', teamId], queryFn: () => api.keys(teamId) })
  const [name, setName] = useState('')
  const [created, setCreated] = useState<NewApiKey | null>(null)
  const [revoking, setRevoking] = useState<ApiKey | null>(null)

  const create = useMutation({
    mutationFn: () => api.createKey(teamId, name.trim()),
    onSuccess: async k => { setCreated(k); setName(''); await queryClient.invalidateQueries({ queryKey: ['keys', teamId] }) },
  })
  const revoke = useMutation({
    mutationFn: (id: string) => api.revokeKey(id),
    onSuccess: async () => { setRevoking(null); await queryClient.invalidateQueries({ queryKey: ['keys', teamId] }) },
  })

  function submit(e: FormEvent) { e.preventDefault(); if (name.trim()) create.mutate() }
  const needsAdminKey = openMode || (create.error instanceof ApiError && create.error.status === 409)

  return (
    <div className="space-y-3 border-t border-slate-200 pt-3 dark:border-slate-800">
      <h4 className="text-sm font-semibold">API keys</h4>
      {keys.isLoading ? <Loading /> : keys.error ? <ErrorState error={keys.error} onRetry={() => void keys.refetch()} /> :
        keys.data?.length === 0 ? <EmptyState title="No keys yet">Callers use the admin key until you make one for this team.</EmptyState> : (
          <ul className="divide-y divide-slate-200 text-sm dark:divide-slate-800">
            {keys.data?.map(k => (
              <li key={k.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <div>
                  <p className="font-medium">{k.name}</p>
                  <p className="text-xs text-slate-600 dark:text-slate-400"><Mono>{k.prefix}…</Mono> · created {formatDateTime(k.created_at)}</p>
                </div>
                <Button small variant="danger" onClick={() => setRevoking(k)}>Revoke</Button>
              </li>
            ))}
          </ul>
        )}

      {needsAdminKey ? (
        <Notice tone="info">Team keys can only be created once the gateway is locked. Set <Mono>ADMIN_API_KEY</Mono> and restart it. Until then everyone is an admin, so a team key would mean nothing.</Notice>
      ) : (
        <form onSubmit={submit} className="flex flex-wrap items-end gap-2">
          <div className="min-w-[12rem] flex-1">
            <Field label="New key name" hint="Where it will be used, for example ci-pipeline.">
              <input value={name} maxLength={100} onChange={e => setName(e.target.value)} className={inputClass} />
            </Field>
          </div>
          <Button type="submit" variant="primary" disabled={!name.trim() || create.isPending}>Create key</Button>
        </form>
      )}
      {create.error && !needsAdminKey && <Notice tone="bad">{describeError(create.error)}</Notice>}

      {created && <NewKeyDialog created={created} onClose={() => setCreated(null)} />}
      {revoking && (
        <Modal title="Revoke this key?" onClose={() => setRevoking(null)}>
          <p className="mb-3 text-sm">Anything using <strong>{revoking.name}</strong> (<Mono>{revoking.prefix}…</Mono>) will stop working immediately. This cannot be undone.</p>
          {revoke.error && <div className="mb-3"><Notice tone="bad">{describeError(revoke.error)}</Notice></div>}
          <div className="flex justify-end gap-2">
            <Button onClick={() => setRevoking(null)}>Cancel</Button>
            <Button variant="danger" disabled={revoke.isPending} onClick={() => revoke.mutate(revoking.id)}>Revoke key</Button>
          </div>
        </Modal>
      )}
    </div>
  )
}
