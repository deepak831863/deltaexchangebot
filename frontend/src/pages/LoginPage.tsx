import React, { useState } from 'react'
import { Lock, ShieldCheck } from 'lucide-react'
import { useAuth } from '../context/AuthContext'
import { useToast } from '../context/ToastContext'

export function LoginPage() {
  const { needsSetup, login, setup } = useAuth()
  const toast = useToast()
  const [username, setUsername] = useState('admin')
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    if (needsSetup && password !== confirmPassword) {
      setError('Passwords do not match')
      return
    }
    setSubmitting(true)
    try {
      if (needsSetup) {
        await setup(username, password)
        toast.success('Admin account created. Welcome to Delta GridBot!')
      } else {
        await login(username, password)
        toast.success('Signed in successfully')
      }
    } catch (err: any) {
      setError(err?.message || 'Authentication failed')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="min-h-screen bg-page flex flex-col items-center justify-center px-4 py-12">
      <div className="w-full max-w-md">
        <div className="flex items-center justify-center gap-3 mb-8">
          <div className="w-10 h-10 rounded-xl bg-accent flex items-center justify-center text-white font-extrabold text-2xl shadow-lg">
            Δ
          </div>
          <div className="text-2xl font-bold tracking-tight text-txt-primary">
            Delta Grid<span className="text-accent">Bot</span>
          </div>
        </div>

        <div className="bg-card border border-border rounded-2xl p-6 sm:p-8 shadow-2xl">
          <div className="flex items-center gap-2 text-accent text-xs font-semibold uppercase tracking-wider mb-2">
            {needsSetup ? <ShieldCheck className="w-4 h-4" /> : <Lock className="w-4 h-4" />}
            <span>{needsSetup ? 'First-run setup' : 'Protected workspace'}</span>
          </div>
          <h1 className="text-2xl font-bold text-txt-primary">
            {needsSetup ? 'Create admin account' : 'Sign in to continue'}
          </h1>
          <p className="text-sm text-txt-muted mt-1.5">
            {needsSetup
              ? 'Login is required for the whole app so no one else with the link can trade.'
              : 'Enter your dashboard credentials to manage markets, API keys, and grid bots.'}
          </p>

          {error && (
            <div className="mt-4 rounded-lg border border-loss/40 bg-loss/10 px-3.5 py-2.5 text-xs text-loss">
              {error}
            </div>
          )}

          <form onSubmit={handleSubmit} className="mt-6 space-y-4">
            <div>
              <label className="block text-xs font-medium text-txt-muted mb-1.5">Username</label>
              <input
                type="text"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                required
                autoComplete="username"
                className="w-full h-11 px-3.5 rounded-lg bg-input border border-border text-txt-primary text-sm focus:outline-none focus:border-accent"
                placeholder="admin"
              />
            </div>

            <div>
              <label className="block text-xs font-medium text-txt-muted mb-1.5">Password</label>
              <input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                minLength={needsSetup ? 6 : 1}
                autoComplete={needsSetup ? 'new-password' : 'current-password'}
                className="w-full h-11 px-3.5 rounded-lg bg-input border border-border text-txt-primary text-sm focus:outline-none focus:border-accent"
                placeholder="••••••••"
              />
            </div>

            {needsSetup && (
              <div>
                <label className="block text-xs font-medium text-txt-muted mb-1.5">Confirm password</label>
                <input
                  type="password"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  required
                  minLength={6}
                  autoComplete="new-password"
                  className="w-full h-11 px-3.5 rounded-lg bg-input border border-border text-txt-primary text-sm focus:outline-none focus:border-accent"
                  placeholder="••••••••"
                />
              </div>
            )}

            <button
              type="submit"
              disabled={submitting}
              className="w-full h-11 rounded-lg bg-accent hover:bg-accent-hover disabled:opacity-60 text-white font-semibold text-sm transition-colors mt-2"
            >
              {submitting ? 'Please wait…' : needsSetup ? 'Create Account & Enter' : 'Sign In'}
            </button>
          </form>

          <p className="mt-5 text-[11px] text-txt-muted text-center">
            Defaults to <span className="text-accent font-medium">Paper Trading</span> on first run. Configure keys later in Settings.
          </p>
        </div>
      </div>
    </div>
  )
}
