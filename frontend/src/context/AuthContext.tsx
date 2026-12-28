import React, { createContext, useCallback, useContext, useEffect, useState } from 'react'
import { apiRequest } from '../api/client'

interface AuthContextValue {
  loading: boolean
  needsSetup: boolean
  authenticated: boolean
  username: string | null
  login: (username: string, password: string) => Promise<void>
  setup: (username: string, password: string) => Promise<void>
  logout: () => Promise<void>
  refresh: () => Promise<void>
}

const AuthContext = createContext<AuthContextValue | null>(null)

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [loading, setLoading] = useState(true)
  const [needsSetup, setNeedsSetup] = useState(false)
  const [authenticated, setAuthenticated] = useState(false)
  const [username, setUsername] = useState<string | null>(null)

  const refresh = useCallback(async () => {
    try {
      const res = await apiRequest<{
        needs_setup: boolean
        authenticated: boolean
        username: string | null
      }>('/api/auth/status')
      setNeedsSetup(res.needs_setup)
      setAuthenticated(res.authenticated)
      setUsername(res.username)
    } catch {
      setAuthenticated(false)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    refresh()
  }, [refresh])

  const login = useCallback(async (u: string, p: string) => {
    const res = await apiRequest<{ username: string }>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ username: u, password: p }),
    })
    setAuthenticated(true)
    setNeedsSetup(false)
    setUsername(res.username)
  }, [])

  const setup = useCallback(async (u: string, p: string) => {
    const res = await apiRequest<{ username: string }>('/api/auth/setup', {
      method: 'POST',
      body: JSON.stringify({ username: u, password: p }),
    })
    setAuthenticated(true)
    setNeedsSetup(false)
    setUsername(res.username)
  }, [])

  const logout = useCallback(async () => {
    await apiRequest('/api/auth/logout', { method: 'POST' }).catch(() => {})
    setAuthenticated(false)
    setUsername(null)
  }, [])

  return (
    <AuthContext.Provider value={{ loading, needsSetup, authenticated, username, login, setup, logout, refresh }}>
      {children}
    </AuthContext.Provider>
  )
}

export function useAuth() {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used within AuthProvider')
  return ctx
}
