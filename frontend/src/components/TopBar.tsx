import React from 'react'
import { NavLink } from 'react-router-dom'
import { BarChart3, Bot, ClipboardList, Settings, LogOut, Menu, X } from 'lucide-react'
import { useSettings } from '../context/SettingsContext'
import { useAuth } from '../context/AuthContext'

const NAV_ITEMS = [
  { to: '/', label: 'Markets', icon: BarChart3, end: true },
  { to: '/bots', label: 'My Bots', icon: Bot, end: false },
  { to: '/delta', label: 'Delta Orders', icon: ClipboardList, end: false },
  { to: '/settings', label: 'Settings', icon: Settings, end: false },
]

export function TopBar() {
  const { badgeLabel, badgeTone } = useSettings()
  const { logout, username } = useAuth()
  const [mobileOpen, setMobileOpen] = React.useState(false)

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

        {/* Right: Mode badge + Logout */}
        <div className="flex items-center gap-2.5 shrink-0">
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
