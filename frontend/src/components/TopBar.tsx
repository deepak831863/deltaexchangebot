import React, { useEffect, useRef, useState } from 'react'
import { NavLink, useNavigate } from 'react-router-dom'
import { BarChart3, Bot, ClipboardList, Settings, LogOut, Menu, X, Sparkles, Bell } from 'lucide-react'
import { apiRequest } from '../api/client'
import type { AiAlert, AiStatus } from '../types'
import { useSettings } from '../context/SettingsContext'
import { useAuth } from '../context/AuthContext'
import { useToast } from '../context/ToastContext'

const NAV_ITEMS = [
  { to: '/', label: 'Markets', icon: BarChart3, end: true },
  { to: '/bots', label: 'My Bots', icon: Bot, end: false },
  { to: '/delta', label: 'Delta Orders', icon: ClipboardList, end: false },
  { to: '/ai', label: 'AI News', icon: Sparkles, end: false },
  { to: '/settings', label: 'Settings', icon: Settings, end: false },
]

export function TopBar() {
  const { badgeLabel, badgeTone } = useSettings()
  const { logout, username } = useAuth()
  const toast = useToast()
  const navigate = useNavigate()
  const [mobileOpen, setMobileOpen] = React.useState(false)
  const [unreadCount, setUnreadCount] = useState(0)
  const [bellOpen, setBellOpen] = useState(false)
  const [latestAlerts, setLatestAlerts] = useState<AiAlert[]>([])
  const [nowText, setNowText] = useState('')
  const lastUnreadRef = useRef<number | null>(null)

  useEffect(() => {
    const tick = () =>
      setNowText(
        new Date().toLocaleString('en-IN', {
          day: '2-digit',
          month: 'short',
          hour: '2-digit',
          minute: '2-digit',
          second: '2-digit',
          hour12: true,
        })
      )
    tick()
    const iv = setInterval(tick, 1000)
    return () => clearInterval(iv)
  }, [])

  useEffect(() => {
    const poll = () =>
      apiRequest<AiStatus>('/api/ai/status')
        .then((st) => {
          if (lastUnreadRef.current !== null && st.unread_count > lastUnreadRef.current) {
            toast.info(`New AI news alert (${st.unread_count} unread) — check AI News!`)
          }
          lastUnreadRef.current = st.unread_count
          setUnreadCount(st.unread_count)
        })
        .catch(() => {})
    poll()
    const iv = setInterval(poll, 30000)
    return () => clearInterval(iv)
  }, [toast])

  const openBell = () => {
    const next = !bellOpen
    setBellOpen(next)
    if (next) {
      apiRequest<{ alerts: AiAlert[] }>('/api/ai/alerts?limit=5')
        .then((r) => setLatestAlerts(r.alerts || []))
        .catch(() => {})
    }
  }

  const badgeStyles =
    badgeTone === 'live'
      ? 'bg-loss/15 text-loss border-loss/35'
      : badgeTone === 'testnet'
      ? 'bg-profit/15 text-profit border-profit/35'
      : 'bg-accent/15 text-accent border-accent/35'

  const dotColor =
    badgeTone === 'live' ? 'bg-loss' : badgeTone === 'testnet' ? 'bg-profit' : 'bg-accent'

  return (
    <header className="sticky top-0 z-40 bg-page/95 backdrop-blur border-b border-border">
      <div className="max-w-[1440px] mx-auto px-4 sm:px-6 h-16 flex items-center justify-between gap-4">
        {/* Left: Logo + Nav */}
        <div className="flex items-center gap-6 min-w-0">
          <NavLink to="/" className="flex items-center gap-2.5 shrink-0">
            <div className="w-8 h-8 rounded-lg bg-accent flex items-center justify-center text-white font-extrabold text-lg leading-none select-none shadow-sm">
              Δ
            </div>
            <div className="text-[17px] font-bold tracking-tight text-txt-primary whitespace-nowrap">
              Delta Grid<span className="text-accent">Bot</span>
            </div>
          </NavLink>

          <nav className="hidden md:flex items-center gap-1">
            {NAV_ITEMS.map(({ to, label, icon: Icon, end }) => (
              <NavLink
                key={to}
                to={to}
                end={end}
                className={({ isActive }) =>
                  `flex items-center gap-2 px-3.5 py-2 rounded-lg text-sm font-medium transition-colors whitespace-nowrap ${
                    isActive
                      ? 'bg-[#25262B] text-txt-primary'
                      : 'text-txt-muted hover:text-txt-primary hover:bg-[#1C1D21]'
                  }`
                }
              >
                <Icon className="w-4 h-4" />
                <span>{label}</span>
              </NavLink>
            ))}
          </nav>
        </div>

        {/* Right: Live Clock + Notification Bell + Mode badge + Logout */}
        <div className="flex items-center gap-2.5 shrink-0 relative">
          {nowText && (
            <span className="hidden lg:inline-flex items-center px-2.5 py-1 rounded-lg bg-card border border-border font-num text-[11px] text-txt-muted whitespace-nowrap">
              {nowText}
            </span>
          )}
          <button
            onClick={openBell}
            className="relative inline-flex items-center justify-center w-8 h-8 rounded-lg border border-border bg-card text-txt-muted hover:text-txt-primary hover:border-[#3A3C42] transition-colors"
            title="AI News Notifications"
            aria-label="AI News Notifications"
          >
            <Bell className="w-4 h-4" />
            {unreadCount > 0 && (
              <span className="absolute -top-1.5 -right-1.5 min-w-[18px] h-[18px] px-1 rounded-full bg-accent text-white text-[10px] font-bold flex items-center justify-center font-num">
                {unreadCount > 99 ? '99+' : unreadCount}
              </span>
            )}
          </button>

          {bellOpen && (
            <div className="absolute right-0 top-11 w-80 max-w-[90vw] bg-card border border-border rounded-xl shadow-2xl overflow-hidden z-50">
              <div className="px-3.5 py-2.5 border-b border-border flex items-center justify-between">
                <span className="text-xs font-bold text-txt-primary">AI Long-Term Alerts</span>
                <button
                  onClick={() => { setBellOpen(false); navigate('/ai') }}
                  className="text-[11px] font-semibold text-accent hover:underline"
                >
                  Open AI News →
                </button>
              </div>
              {latestAlerts.length === 0 ? (
                <div className="p-4 text-xs text-txt-muted text-center">No alerts yet.</div>
              ) : (
                <div className="divide-y divide-border/70 max-h-72 overflow-y-auto">
                  {latestAlerts.map((a) => (
                    <button
                      key={a.id}
                      onClick={() => { setBellOpen(false); navigate('/ai') }}
                      className="w-full text-left px-3.5 py-2.5 hover:bg-[#1E1F24] space-y-1"
                    >
                      <div className="flex items-center gap-1.5 text-[10px] font-bold uppercase">
                        <span className={a.sentiment === 'bullish' ? 'text-profit' : a.sentiment === 'bearish' ? 'text-loss' : 'text-accent'}>
                          {a.sentiment}
                        </span>
                        <span className="text-txt-muted">· {a.long_term_impact} · {a.category}</span>
                      </div>
                      <p className="text-xs text-txt-primary line-clamp-2 leading-snug">{a.title}</p>
                      <p className="text-[10px] font-num text-txt-muted">
                        {new Date(a.pub_date || a.created_at).toLocaleString('en-IN', {
                          day: '2-digit',
                          month: 'short',
                          hour: '2-digit',
                          minute: '2-digit',
                          hour12: true,
                        })}
                      </p>
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}

          <NavLink
            to="/settings"
            className={`inline-flex items-center gap-2 px-3 py-1.5 rounded-full border text-xs font-semibold tracking-wide transition-opacity hover:opacity-90 ${badgeStyles}`}
            title="Click to configure trading mode"
          >
            <span className={`w-2 h-2 rounded-full ${dotColor} animate-pulse`} />
            <span className="whitespace-nowrap">{badgeLabel}</span>
          </NavLink>

          <button
            onClick={logout}
            title={`Sign out (${username || 'admin'})`}
            className="hidden sm:inline-flex items-center justify-center w-8 h-8 rounded-lg border border-border bg-card text-txt-muted hover:text-txt-primary hover:border-[#3A3C42] transition-colors"
            aria-label="Sign out"
          >
            <LogOut className="w-4 h-4" />
          </button>

          <button
            onClick={() => setMobileOpen((v) => !v)}
            className="md:hidden inline-flex items-center justify-center w-9 h-9 rounded-lg border border-border bg-card text-txt-primary"
            aria-label="Toggle menu"
          >
            {mobileOpen ? <X className="w-5 h-5" /> : <Menu className="w-5 h-5" />}
          </button>
        </div>
      </div>

      {/* Mobile Nav Drawer */}
      {mobileOpen && (
        <div className="md:hidden border-t border-border bg-card px-4 py-3 flex flex-col gap-1">
          {NAV_ITEMS.map(({ to, label, icon: Icon, end }) => (
            <NavLink
              key={to}
              to={to}
              end={end}
              onClick={() => setMobileOpen(false)}
              className={({ isActive }) =>
                `flex items-center gap-2.5 px-3 py-2.5 rounded-lg text-sm font-medium ${
                  isActive ? 'bg-[#25262B] text-txt-primary' : 'text-txt-muted hover:text-txt-primary'
                }`
              }
            >
              <Icon className="w-4 h-4" />
              <span>{label}</span>
            </NavLink>
          ))}
          <button
            onClick={() => {
              setMobileOpen(false)
              logout()
            }}
            className="flex items-center gap-2.5 px-3 py-2.5 rounded-lg text-sm font-medium text-txt-muted hover:text-loss mt-1 border-t border-border pt-3"
          >
            <LogOut className="w-4 h-4" />
            <span>Sign out ({username || 'admin'})</span>
          </button>
        </div>
      )}
    </header>
  )
}
