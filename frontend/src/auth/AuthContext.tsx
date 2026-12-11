import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { api, ApiError, getApiKey, setApiKey, setUnauthorizedHandler } from '../api/client'
import type { Me } from '../api/types'

type Phase = 'loading' | 'login' | 'ready' | 'unreachable'

interface AuthState {
  phase: Phase
  me: Me | null
  /** Why the login screen is showing, if there is something to say. */
  notice: string | null
  isAdmin: boolean
  /** True when the gateway needs no key and everybody is an admin. */
  openMode: boolean
  login: (key: string) => Promise<void>
  logout: () => void
  retry: () => void
}

const AuthContext = createContext<AuthState | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const [phase, setPhase] = useState<Phase>('loading')
  const [me, setMe] = useState<Me | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)

  // Ask the gateway who we are. 200 without a key means it is open; 401 means log in.
  useEffect(() => {
    let cancelled = false
    api.me().then(
      m => { if (!cancelled) { setMe(m); setPhase('ready') } },
      (e: unknown) => {
        if (cancelled) return
        if (e instanceof ApiError && e.status === 401) {
          if (getApiKey()) { setApiKey(null); setNotice('That key no longer works. Please sign in again.') }
          setPhase('login')
        } else setPhase('unreachable')
      },
    )
    return () => { cancelled = true }
  }, [attempt])

  const logout = useCallback(() => {
    setApiKey(null)
    queryClient.clear()
    setMe(null)
    setNotice(null)
    setPhase('login')
  }, [queryClient])

  // A request failing with 401 mid-session sends us back to login.
  useEffect(() => {
    setUnauthorizedHandler(() => {
      setApiKey(null)
      queryClient.clear()
      setMe(null)
      setNotice('Your session ended: the key was rejected. Please sign in again.')
      setPhase('login')
    })
    return () => setUnauthorizedHandler(null)
  }, [queryClient])

  const login = useCallback(async (key: string) => {
    const m = await api.me(key.trim()) // throws ApiError on a wrong key
    setApiKey(key.trim())
    queryClient.clear()
    setMe(m)
    setNotice(null)
    setPhase('ready')
  }, [queryClient])

  const retry = useCallback(() => { setPhase('loading'); setAttempt(a => a + 1) }, [])

  const value = useMemo<AuthState>(() => ({
    phase, me, notice, login, logout, retry,
    isAdmin: me?.role === 'admin',
    openMode: me !== null && !me.auth_required,
  }), [phase, me, notice, login, logout, retry])

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

// eslint-disable-next-line react-refresh/only-export-components
export function useAuth(): AuthState {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used inside AuthProvider')
  return ctx
}
