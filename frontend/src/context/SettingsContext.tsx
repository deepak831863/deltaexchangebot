import React, { createContext, useCallback, useContext, useEffect, useState } from 'react'
import { apiRequest } from '../api/client'
import type { AppSettings } from '../types'
import { useAuth } from './AuthContext'

interface SettingsContextValue {
  settings: AppSettings | null
  refresh: () => Promise<void>
  badgeLabel: string
  badgeTone: 'paper' | 'testnet' | 'live'
}

const DEFAULT_SETTINGS: AppSettings = {
  trading_mode: 'paper',
  testnet: true,
  region: 'india',
  active_endpoint: 'https://cdn-ind.testnet.deltaex.org',
  active_ws_endpoint: 'wss://socket-ind.testnet.deltaex.org',
  env_label: 'India Testnet',
  badge_text: 'PAPER · India Testnet',
  api_key_masked: '',
  has_keys: false,
  server_ip: '',
  daily_max_loss: 500,
  max_api_failures: 5,
  default_slippage_pct: 0.05,
  auto_paused: false,
  auto_pause_reason: '',
  consecutive_api_failures: 0,
}

const SettingsContext = createContext<SettingsContextValue | null>(null)

export function SettingsProvider({ children }: { children: React.ReactNode }) {
  const { authenticated } = useAuth()
  const [settings, setSettings] = useState<AppSettings | null>(null)

  const refresh = useCallback(async () => {
    if (!authenticated) return
    try {
      const data = await apiRequest<AppSettings>('/api/settings')
      setSettings(data)
    } catch {
      // Fallback gracefully during Phase 1 before /api/settings is mounted
      setSettings((prev) => prev || DEFAULT_SETTINGS)
    }
  }, [authenticated])

  useEffect(() => {
    refresh()
  }, [refresh])

  const active = settings || DEFAULT_SETTINGS
  const label = active.env_label || (active.region === 'global' ? 'Global' : 'India')
  let badgeTone: 'paper' | 'testnet' | 'live' = 'paper'
  let badgeLabel = active.badge_text || `PAPER · ${label}`
  if (active.trading_mode === 'live') {
    if (active.testnet) {
      badgeTone = 'testnet'
      badgeLabel = `LIVE · ${label}`
    } else {
      badgeTone = 'live'
      badgeLabel = `LIVE · ${label}`
    }
  } else {
    badgeLabel = `PAPER · ${label}`
  }

  return (
    <SettingsContext.Provider value={{ settings, refresh, badgeLabel, badgeTone }}>
      {children}
    </SettingsContext.Provider>
  )
}

export function useSettings() {
  const ctx = useContext(SettingsContext)
  if (!ctx) throw new Error('useSettings must be used within SettingsProvider')
  return ctx
}
