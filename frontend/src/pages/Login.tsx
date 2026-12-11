import { useState, type FormEvent } from 'react'
import { ApiError } from '../api/client'
import { useAuth } from '../auth/AuthContext'
import { Button, Card, Field, inputClass, Notice } from '../components/ui'

export function Login() {
  const { login, notice } = useAuth()
  const [key, setKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (!key.trim()) { setError('Paste an API key to continue.'); return }
    setBusy(true)
    setError(null)
    try {
      await login(key)
    } catch (err) {
      setError(err instanceof ApiError && err.status === 401
        ? 'That key was not accepted. Check it and try again.'
        : err instanceof Error ? err.message : 'Sign-in failed.')
      setBusy(false)
    }
  }

  return (
    <div className="grid min-h-screen place-items-center px-4">
      <div className="w-full max-w-sm">
        <h1 className="mb-1 text-xl font-semibold tracking-tight">LLM Gateway</h1>
        <p className="mb-5 text-sm text-slate-600 dark:text-slate-400">Sign in with the admin key, or an API key issued to your team.</p>
        <Card>
          <form onSubmit={submit} className="space-y-4">
            {notice && <Notice tone="warn">{notice}</Notice>}
            <Field label="API key" error={error ?? undefined}>
              <input type="password" autoComplete="off" spellCheck={false} autoFocus value={key}
                onChange={e => setKey(e.target.value)} className={`${inputClass} font-mono`} aria-invalid={!!error} />
            </Field>
            <Button type="submit" variant="primary" disabled={busy} className="w-full">{busy ? 'Checking…' : 'Sign in'}</Button>
          </form>
        </Card>
        <p className="mt-3 text-xs text-slate-600 dark:text-slate-400">The key is kept in this browser tab only and is forgotten when you close it.</p>
      </div>
    </div>
  )
}
