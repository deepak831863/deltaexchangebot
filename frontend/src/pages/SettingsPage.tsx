import { useEffect, useState } from 'react'
import { Copy, Check, ShieldAlert, KeyRound, Trash2, PlugZap, RefreshCw } from 'lucide-react'
import { apiRequest, fmtUsd } from '../api/client'
import type { AppSettings } from '../types'
import { useSettings } from '../context/SettingsContext'
import { useToast } from '../context/ToastContext'

export function SettingsPage() {
  const { refresh: refreshGlobalSettings } = useSettings()
  const toast = useToast()

  const [cfg, setCfg] = useState<AppSettings | null>(null)
  const [loading, setLoading] = useState(true)
  const [region, setRegion] = useState<'india' | 'global'>('india')
  const [apiKey, setApiKey] = useState('')
  const [apiSecret, setApiSecret] = useState('')
  const [dailyMaxLoss, setDailyMaxLoss] = useState('500')
  const [maxApiFailures, setMaxApiFailures] = useState('5')
  const [defaultSlippage, setDefaultSlippage] = useState('0.05')

  const [savingKeys, setSavingKeys] = useState(false)
  const [testingConn, setTestingConn] = useState(false)
  const [testResult, setTestResult] = useState<{ ok: boolean; message: string; balances?: any[] } | null>(null)
  const [copiedIp, setCopiedIp] = useState<'v4' | 'v6' | null>(null)
  const [showAdvanced, setShowAdvanced] = useState(false)
  const [hsKey, setHsKey] = useState('')
  const [hsSecret, setHsSecret] = useState('')
  const [savingHs, setSavingHs] = useState(false)
  const [testingHs, setTestingHs] = useState(false)
  const [hsResult, setHsResult] = useState<{ ok: boolean; message: string } | null>(null)

  const load = async () => {
    setLoading(true)
    try {
      const data = await apiRequest<AppSettings>('/api/settings')
      setCfg(data)
      setRegion(data.region)
      setDailyMaxLoss(String(data.daily_max_loss ?? 500))
      setMaxApiFailures(String(data.max_api_failures ?? 5))
      setDefaultSlippage(String(data.default_slippage_pct ?? 0.05))
    } catch (err: any) {
      toast.error(err?.message || 'Failed to load settings')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    load()
  }, [])

  const updateMode = async (patch: Partial<{ trading_mode: string; testnet: boolean; region: string; daily_max_loss: number; max_api_failures: number; default_slippage_pct: number }>) => {
    try {
      if (patch.trading_mode === 'live' && cfg && cfg.testnet === false) {
        const ok = window.confirm(
          'WARNING: Switching to LIVE mode with REAL funds on Delta Exchange! Continue?'
        )
        if (!ok) return
      }
      const data = await apiRequest<AppSettings>('/api/settings', {
        method: 'PUT',
        body: JSON.stringify(patch),
      })
      setCfg(data)
      refreshGlobalSettings()
      toast.success('Settings updated')
    } catch (err: any) {
      toast.error(err?.message || 'Could not update settings')
    }
  }

  const handleSaveKeys = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!apiKey.trim() || !apiSecret.trim()) {
      toast.error('Enter both API Key and API Secret')
      return
    }
    setSavingKeys(true)
    setTestResult(null)
    try {
      const data = await apiRequest<AppSettings>('/api/settings/keys', {
        method: 'POST',
        body: JSON.stringify({
          region,
          testnet: cfg?.testnet ?? true,
          api_key: apiKey.trim(),
          api_secret: apiSecret.trim(),
        }),
      })
      setCfg(data)
      setApiKey('')
      setApiSecret('')
      refreshGlobalSettings()
      toast.success('API keys encrypted and saved')
    } catch (err: any) {
      toast.error(err?.message || 'Failed to save API keys')
    } finally {
      setSavingKeys(false)
    }
  }

  const handleTestConnection = async () => {
    setTestingConn(true)
    setTestResult(null)
    try {
      const res = await apiRequest<{ ok: boolean; endpoint: string; balances: any[] }>(
        '/api/settings/test-connection',
        { method: 'POST' }
      )
      setTestResult({
        ok: true,
        message: `Connected to ${res.endpoint} (${res.balances.length} wallet asset(s) returned)`,
        balances: res.balances,
      })
      toast.success('Delta API connection verified!')
    } catch (err: any) {
      setTestResult({ ok: false, message: err?.message || 'Connection test failed' })
      toast.error(err?.message || 'Connection test failed')
    } finally {
      setTestingConn(false)
    }
  }

  const handleDeleteKeys = async () => {
    const ok = window.confirm('Delete stored Delta API keys from this server?')
    if (!ok) return
    try {
      const data = await apiRequest<AppSettings>('/api/settings/keys', { method: 'DELETE' })
      setCfg(data)
      setTestResult(null)
      refreshGlobalSettings()
      toast.success('Stored API keys deleted')
    } catch (err: any) {
      toast.error(err?.message || 'Failed to delete keys')
    }
  }

  const handleSaveHedgeShort = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!hsKey.trim() || !hsSecret.trim()) {
      toast.error('Enter both Short Sub-Account API Key and Secret')
      return
    }
    setSavingHs(true)
    setHsResult(null)
    try {
      const data = await apiRequest<AppSettings>('/api/settings/hedge-short-keys', {
        method: 'POST',
        body: JSON.stringify({ api_key: hsKey.trim(), api_secret: hsSecret.trim() }),
      })
      setCfg(data)
      setHsKey('')
      setHsSecret('')
      refreshGlobalSettings()
      toast.success('Short Sub-Account key saved for Live Hedged (L+S)!')
    } catch (err: any) {
      toast.error(err?.message || 'Failed to save Short Sub-Account key')
    } finally {
      setSavingHs(false)
    }
  }

  const handleTestHedgeShort = async () => {
    setTestingHs(true)
    setHsResult(null)
    try {
      const res = await apiRequest<{ ok: boolean; endpoint: string; balances: any[] }>(
        '/api/settings/test-hedge-short-connection',
        { method: 'POST' }
      )
      setHsResult({ ok: true, message: `Connected Short Sub-Account on ${res.endpoint} (${res.balances.length} asset(s))` })
      toast.success('Short Sub-Account connection verified!')
    } catch (err: any) {
      setHsResult({ ok: false, message: err?.message || 'Connection failed' })
      toast.error(err?.message || 'Short Sub-Account test failed')
    } finally {
      setTestingHs(false)
    }
  }

  const handleDeleteHedgeShort = async () => {
    if (!window.confirm('Delete Short Sub-Account API key for this environment?')) return
    try {
      const data = await apiRequest<AppSettings>('/api/settings/hedge-short-keys', { method: 'DELETE' })
      setCfg(data)
      setHsResult(null)
      refreshGlobalSettings()
      toast.success('Short Sub-Account key deleted')
    } catch (err: any) {
      toast.error(err?.message || 'Failed to delete Short Sub-Account key')
    }
  }

  const handleResumeAutoPause = async () => {
    try {
      const data = await apiRequest<AppSettings>('/api/settings/resume', { method: 'POST' })
      setCfg(data)
      toast.success('Trading resumed & failure counter reset')
    } catch (err: any) {
      toast.error(err?.message || 'Could not resume')
    }
  }

  const copyIp = (which: 'v4' | 'v6') => {
    const val = which === 'v4' ? cfg?.server_ip : cfg?.server_ipv6
    if (!val || val === 'Not detected' || val === 'Unable to detect') return
    navigator.clipboard.writeText(val).catch(() => {})
    setCopiedIp(which)
    toast.success(`Server ${which === 'v4' ? 'IPv4' : 'IPv6'} copied`)
    setTimeout(() => setCopiedIp(null), 2000)
  }

  if (loading && !cfg) {
    return (
      <main className="max-w-[1000px] mx-auto px-4 sm:px-6 py-10 w-full space-y-4">
        <div className="h-10 w-48 rounded-lg bg-card animate-pulse" />
        <div className="h-44 rounded-2xl bg-card animate-pulse" />
        <div className="h-64 rounded-2xl bg-card animate-pulse" />
      </main>
    )
  }

  const isPaper = (cfg?.trading_mode ?? 'paper') === 'paper'
  const isTestnet = cfg?.testnet ?? true
  const activeProfile = cfg?.active_profile || (isTestnet ? (cfg?.region === 'global' ? 'global_demo' : 'india_testnet') : (cfg?.region === 'global' ? 'global_live' : 'india_live'))

  const quickSwitchEnv = async (env: 'paper' | 'global_demo' | 'india_testnet' | 'india_live' | 'global_live') => {
    setTestResult(null)
    if (env === 'paper') {
      await updateMode({ trading_mode: 'paper' })
    } else if (env === 'global_demo') {
      setRegion('global')
      await updateMode({ trading_mode: 'live', region: 'global', testnet: true })
    } else if (env === 'india_testnet') {
      setRegion('india')
      await updateMode({ trading_mode: 'live', region: 'india', testnet: true })
    } else if (env === 'india_live') {
      const ok = window.confirm('Switch to INDIA LIVE (REAL MONEY on api.india.delta.exchange)?')
      if (!ok) return
      setRegion('india')
      await updateMode({ trading_mode: 'live', region: 'india', testnet: false })
    } else if (env === 'global_live') {
      const ok = window.confirm('Switch to GLOBAL LIVE (REAL MONEY on api.delta.exchange)?')
      if (!ok) return
      setRegion('global')
      await updateMode({ trading_mode: 'live', region: 'global', testnet: false })
    }
  }

  return (
    <main className="max-w-[1000px] mx-auto px-4 sm:px-6 pt-8 pb-4 w-full space-y-6">
      <div>
        <h1 className="text-3xl sm:text-4xl font-extrabold tracking-tight text-txt-primary">
          Settings
        </h1>
        <p className="text-sm sm:text-base text-txt-muted mt-1.5">
          Configure trading mode, encrypted Delta Exchange API keys, and safety guardrails.
        </p>
      </div>

      {/* Auto-pause banner */}
      {cfg?.auto_paused && (
        <div className="rounded-xl border border-loss/40 bg-loss/10 p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div>
            <p className="text-sm font-bold text-loss">Trading Auto-Paused (Safety Circuit Breaker)</p>
            <p className="text-xs text-txt-muted mt-0.5">{cfg.auto_pause_reason}</p>
          </div>
          <button
            onClick={handleResumeAutoPause}
            className="px-4 py-2 rounded-lg bg-accent hover:bg-accent-hover text-white text-xs font-bold whitespace-nowrap"
          >
            Reset & Resume
          </button>
        </div>
      )}

      {/* Trading Mode Card — Simple 3-Mode Selector */}
      <div className="bg-card border border-border rounded-2xl p-6 space-y-5">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="text-base font-bold text-txt-primary">Where should orders go?</h2>
            <p className="text-xs text-txt-muted mt-0.5">
              Pick ONE mode below. Creating a bot immediately sends orders to the selected target.
            </p>
          </div>
          <button onClick={load} className="text-txt-muted hover:text-txt-primary p-1.5">
            <RefreshCw className="w-4 h-4" />
          </button>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          {[
            {
              id: 'india_live' as const,
              label: 'Delta Live (India)',
              sub: 'Real orders · api.india.delta.exchange',
              active: !isPaper && activeProfile === 'india_live',
              tone: 'loss',
              prof: 'india_live',
            },
            {
              id: 'global_demo' as const,
              label: 'Delta Demo',
              sub: 'Real demo orders · demo.delta.exchange',
              active: !isPaper && activeProfile === 'global_demo',
              tone: 'profit',
              prof: 'global_demo',
            },
            {
              id: 'paper' as const,
              label: 'Paper (Simulate)',
              sub: 'No exchange orders · local simulation',
              active: isPaper,
              tone: 'accent',
            },
          ].map((item) => {
            const hasKey = item.prof ? cfg?.saved_profiles?.[item.prof]?.has_keys : false
            const activeCls =
              item.tone === 'loss'
                ? 'border-loss bg-loss/15 text-loss'
                : item.tone === 'profit'
                ? 'border-profit bg-profit/15 text-profit'
                : 'border-accent bg-accent/15 text-accent'
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => quickSwitchEnv(item.id)}
                className={`rounded-xl border-2 px-4 py-3.5 text-left transition-colors ${
                  item.active ? activeCls : 'border-border bg-page text-txt-primary hover:border-[#3A3C42]'
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-sm font-bold">{item.label}</span>
                  {item.prof && (
                    <span
                      className={`text-[10px] font-semibold px-1.5 py-0.5 rounded ${
                        hasKey ? 'bg-profit/20 text-profit' : 'bg-[#25262B] text-txt-muted'
                      }`}
                    >
                      {hasKey ? 'Key saved' : 'No key'}
                    </span>
                  )}
                </div>
                <span className="text-[11px] text-txt-muted block mt-1">{item.sub}</span>
                {item.active && (
                  <span className="inline-block text-[10px] uppercase tracking-wider font-extrabold mt-2">
                    ● Active
                  </span>
                )}
              </button>
            )
          })}
        </div>

        {/* Collapsible Advanced Endpoints */}
        <div>
          <button
            type="button"
            onClick={() => setShowAdvanced((v) => !v)}
            className="text-[11px] text-txt-muted hover:text-txt-primary underline"
          >
            {showAdvanced ? 'Hide advanced endpoints' : 'Advanced: India Testnet / Global Live'}
          </button>
          {showAdvanced && (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 mt-2.5">
              {[
                { id: 'india_testnet' as const, label: 'India Testnet', sub: 'cdn-ind.testnet.deltaex.org', active: !isPaper && activeProfile === 'india_testnet', prof: 'india_testnet' },
                { id: 'global_live' as const, label: 'Global Live', sub: 'api.delta.exchange (real funds)', active: !isPaper && activeProfile === 'global_live', prof: 'global_live' },
              ].map((item) => {
                const hasKey = cfg?.saved_profiles?.[item.prof]?.has_keys
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => quickSwitchEnv(item.id)}
                    className={`rounded-xl border px-3.5 py-2.5 text-left transition-colors ${
                      item.active ? 'border-accent bg-accent/10 text-accent' : 'border-border bg-page text-txt-primary hover:border-[#3A3C42]'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-bold">{item.label}</span>
                      <span className={`text-[10px] ${hasKey ? 'text-profit' : 'text-txt-muted'}`}>
                        {hasKey ? 'Key saved' : 'No key'}
                      </span>
                    </div>
                    <span className="text-[10px] text-txt-muted block mt-0.5">{item.sub}</span>
                  </button>
                )
              })}
            </div>
          )}
        </div>

        <div className="rounded-xl bg-[#131417] border border-border px-4 py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs">
          <div>
            <span className="text-txt-muted">Active endpoint: </span>
            <span className="font-num text-txt-primary font-semibold">
              {cfg?.active_endpoint || 'https://cdn-ind.testnet.deltaex.org'}
            </span>
          </div>
          {cfg?.paper_balance !== undefined && (
            <div>
              <span className="text-txt-muted">Paper balance: </span>
              <span className="font-num text-profit font-semibold">{fmtUsd(cfg.paper_balance)}</span>
            </div>
          )}
        </div>
      </div>

      {/* API Keys Card */}
      <div className="bg-card border border-border rounded-2xl p-6 space-y-5">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <KeyRound className="w-5 h-5 text-accent" />
            <div>
              <h2 className="text-base font-bold text-txt-primary">
                API Keys — <span className="text-accent">{cfg?.env_label || 'India'}</span>
              </h2>
              <p className="text-xs text-txt-muted">
                Keys are saved separately per environment (switching to Delta Demo keeps your India Live key safe).
              </p>
            </div>
          </div>
          {cfg?.keys_url && (
            <a
              href={cfg.keys_url}
              target="_blank"
              rel="noreferrer"
              className="text-xs font-semibold text-accent hover:text-accent-hover underline whitespace-nowrap"
            >
              Manage keys on Delta →
            </a>
          )}
        </div>

        {/* Security Warning + Server IPs (IPv4 forced for Delta) */}
        <div className="rounded-xl border border-accent/40 bg-accent/10 p-4 space-y-2.5">
          <div className="flex items-start gap-2.5 text-xs text-accent">
            <ShieldAlert className="w-4 h-4 shrink-0 mt-0.5" />
            <span className="font-semibold">
              Enable only Trade permission. Disable withdrawal. Whitelist your server IP.
            </span>
          </div>
          <div className="space-y-2 pl-6">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="text-xs text-txt-muted w-24">IPv4 (active):</span>
              <code className="font-num text-xs bg-page border border-profit/35 px-2.5 py-1 rounded text-profit">
                {cfg?.server_ip || 'Detecting…'}
              </code>
              <button
                onClick={() => copyIp('v4')}
                className="inline-flex items-center gap-1 text-xs font-semibold text-accent hover:text-accent-hover px-2 py-1"
              >
                {copiedIp === 'v4' ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
                <span>{copiedIp === 'v4' ? 'Copied' : 'Copy'}</span>
              </button>
              <span className="text-[10px] px-2 py-0.5 rounded bg-profit/15 text-profit font-semibold">
                IPv4 Forced
              </span>
            </div>
            <div className="flex items-center gap-2 flex-wrap">
              <span className="text-xs text-txt-muted w-24">IPv6:</span>
              <code className="font-num text-xs bg-page border border-border px-2.5 py-1 rounded text-txt-muted break-all">
                {cfg?.server_ipv6 || 'Detecting…'}
              </code>
              {cfg?.server_ipv6 && cfg.server_ipv6 !== 'Not detected' && (
                <button
                  onClick={() => copyIp('v6')}
                  className="inline-flex items-center gap-1 text-xs font-semibold text-accent hover:text-accent-hover px-2 py-1"
                >
                  {copiedIp === 'v6' ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
                  <span>{copiedIp === 'v6' ? 'Copied' : 'Copy'}</span>
                </button>
              )}
            </div>
            <p className="text-[11px] text-txt-muted">
              All outbound Delta REST &amp; WebSocket calls are forced over <span className="text-txt-primary font-semibold">IPv4</span> — whitelist the green IPv4 address on Delta Exchange.
            </p>
          </div>
        </div>

        {/* Saved Key Status */}
        {cfg?.has_keys && (
          <div className="rounded-xl bg-page border border-border p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div>
              <span className="text-[11px] uppercase tracking-wider text-txt-muted block">
                Saved API Key ({cfg.env_label || (cfg.region === 'global' ? 'Global' : 'India')})
              </span>
              <span className="font-num text-sm text-txt-primary font-semibold mt-0.5 block">
                {cfg.api_key_masked}
              </span>
            </div>
            <div className="flex items-center gap-2">
              <button
                onClick={handleTestConnection}
                disabled={testingConn}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-[#25262B] hover:bg-[#303238] border border-border text-xs font-semibold text-txt-primary"
              >
                <PlugZap className="w-3.5 h-3.5 text-profit" />
                <span>{testingConn ? 'Testing…' : 'Test Connection'}</span>
              </button>
              <button
                onClick={handleDeleteKeys}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-loss/15 hover:bg-loss/25 border border-loss/35 text-xs font-semibold text-loss"
              >
                <Trash2 className="w-3.5 h-3.5" />
                <span>Delete keys</span>
              </button>
            </div>
          </div>
        )}

        {testResult && (
          <div
            className={`rounded-xl border p-3.5 text-xs ${
              testResult.ok
                ? 'border-profit/40 bg-profit/10 text-profit'
                : 'border-loss/40 bg-loss/10 text-loss'
            }`}
          >
            <p className="font-semibold">{testResult.ok ? 'Connection OK' : 'Connection Failed'}</p>
            <p className="font-num mt-1 break-all">{testResult.message}</p>
            {testResult.balances && testResult.balances.length > 0 && (
              <div className="mt-2 pt-2 border-t border-profit/20 flex flex-wrap gap-3">
                {testResult.balances.slice(0, 6).map((b: any, i: number) => (
                  <span key={i} className="font-num text-txt-primary">
                    {b.asset_symbol}: {Number(b.available_balance ?? b.balance ?? 0).toFixed(4)}
                  </span>
                ))}
              </div>
            )}
          </div>
        )}

        {/* Save Keys Form */}
        <form onSubmit={handleSaveKeys} className="space-y-4">
          <div>
            <label className="block text-xs font-medium text-txt-muted mb-1.5">Region</label>
            <select
              value={region}
              onChange={(e) => {
                const next = e.target.value as 'india' | 'global'
                setRegion(next)
                updateMode({ region: next })
              }}
              className="w-full h-10 px-3 rounded-lg bg-input border border-border text-sm text-txt-primary"
            >
              <option value="india">India — https://api.india.delta.exchange</option>
              <option value="global">Global — https://api.delta.exchange</option>
            </select>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label className="block text-xs font-medium text-txt-muted mb-1.5">API Key</label>
              <input
                type="text"
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                placeholder="Paste Delta API key"
                autoComplete="off"
                className="w-full h-10 px-3 rounded-lg bg-input border border-border font-num text-xs text-txt-primary focus:outline-none focus:border-accent"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-txt-muted mb-1.5">API Secret</label>
              <input
                type="password"
                value={apiSecret}
                onChange={(e) => setApiSecret(e.target.value)}
                placeholder="Paste Delta API secret"
                autoComplete="new-password"
                className="w-full h-10 px-3 rounded-lg bg-input border border-border font-num text-xs text-txt-primary focus:outline-none focus:border-accent"
              />
            </div>
          </div>
          <div className="flex items-center gap-3">
            <button
              type="submit"
              disabled={savingKeys}
              className="px-5 py-2.5 rounded-lg bg-accent hover:bg-accent-hover disabled:opacity-60 text-white text-sm font-bold"
            >
              {savingKeys ? 'Saving…' : 'Save'}
            </button>
            {!cfg?.has_keys && (
              <button
                type="button"
                onClick={handleTestConnection}
                disabled={testingConn}
                className="px-4 py-2.5 rounded-lg bg-[#25262B] border border-border text-sm font-semibold text-txt-primary"
              >
                {testingConn ? 'Testing…' : 'Test Connection'}
              </button>
            )}
          </div>
        </form>
      </div>

      {/* Live Hedge Short Sub-Account Key Card */}
      <div className="bg-card border border-[#7FB3F5]/30 rounded-2xl p-6 space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-bold text-txt-primary">
              Live Hedge Short Sub-Account Key{' '}
              <span className="text-xs font-semibold text-[#7FB3F5]">(for Live Hedged L+S)</span>
            </h2>
            <p className="text-xs text-txt-muted mt-0.5">
              Delta Exchange nets Long + Short on a single account. Your primary key above runs the <strong className="text-profit">Long (BUY)</strong> leg; add a 2nd Delta Sub-Account API key here to run the <strong className="text-loss">Short (SELL)</strong> leg simultaneously without netting.
            </p>
          </div>
          {cfg?.has_hedge_short_keys && (
            <span className="text-[11px] font-semibold px-2.5 py-1 rounded-full bg-profit/15 text-profit border border-profit/30 whitespace-nowrap self-start">
              ● Sub-Account Saved
            </span>
          )}
        </div>

        {cfg?.has_hedge_short_keys && (
          <div className="rounded-xl bg-page border border-border p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div>
              <span className="text-[11px] uppercase tracking-wider text-txt-muted block">
                Saved Short Sub-Account Key ({cfg.env_label})
              </span>
              <span className="font-num text-sm text-txt-primary font-semibold mt-0.5 block">
                {cfg.hedge_short_key_masked}
              </span>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={handleTestHedgeShort}
                disabled={testingHs}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-[#25262B] hover:bg-[#303238] border border-border text-xs font-semibold text-txt-primary"
              >
                <PlugZap className="w-3.5 h-3.5 text-profit" />
                <span>{testingHs ? 'Testing…' : 'Test Connection'}</span>
              </button>
              <button
                type="button"
                onClick={handleDeleteHedgeShort}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-loss/15 hover:bg-loss/25 border border-loss/35 text-xs font-semibold text-loss"
              >
                <Trash2 className="w-3.5 h-3.5" />
                <span>Delete</span>
              </button>
            </div>
          </div>
        )}

        {hsResult && (
          <div className={`rounded-xl border p-3 text-xs font-num ${hsResult.ok ? 'border-profit/40 bg-profit/10 text-profit' : 'border-loss/40 bg-loss/10 text-loss'}`}>
            {hsResult.message}
          </div>
        )}

        <form onSubmit={handleSaveHedgeShort} className="space-y-3">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label className="block text-xs font-medium text-txt-muted mb-1.5">Short Sub-Account API Key</label>
              <input
                type="text"
                value={hsKey}
                onChange={(e) => setHsKey(e.target.value)}
                placeholder="Paste 2nd sub-account API key"
                autoComplete="off"
                className="w-full h-10 px-3 rounded-lg bg-input border border-border font-num text-xs text-txt-primary focus:outline-none focus:border-accent"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-txt-muted mb-1.5">Short Sub-Account API Secret</label>
              <input
                type="password"
                value={hsSecret}
                onChange={(e) => setHsSecret(e.target.value)}
                placeholder="Paste 2nd sub-account API secret"
                autoComplete="new-password"
                className="w-full h-10 px-3 rounded-lg bg-input border border-border font-num text-xs text-txt-primary focus:outline-none focus:border-accent"
              />
            </div>
          </div>
          <button
            type="submit"
            disabled={savingHs}
            className="px-5 py-2 rounded-lg bg-[#25262B] hover:bg-[#303238] border border-border text-txt-primary text-xs font-bold"
          >
            {savingHs ? 'Saving…' : 'Save Short Sub-Account Key'}
          </button>
        </form>
      </div>

      {/* Safety Guardrails Card */}
      <div className="bg-card border border-border rounded-2xl p-6 space-y-4">
        <h2 className="text-base font-bold text-txt-primary">Safety Guardrails</h2>
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
          <div>
            <label className="block text-xs text-txt-muted mb-1.5">Daily maximum loss (USDT)</label>
            <input
              type="number"
              min="1"
              value={dailyMaxLoss}
              onChange={(e) => setDailyMaxLoss(e.target.value)}
              className="w-full h-10 px-3 rounded-lg bg-input border border-border font-num text-sm text-txt-primary"
            />
          </div>
          <div>
            <label className="block text-xs text-txt-muted mb-1.5">
              Pause after repeated API failures
            </label>
            <input
              type="number"
              min="1"
              max="50"
              value={maxApiFailures}
              onChange={(e) => setMaxApiFailures(e.target.value)}
              className="w-full h-10 px-3 rounded-lg bg-input border border-border font-num text-sm text-txt-primary"
            />
          </div>
          <div>
            <label className="block text-xs text-txt-muted mb-1.5">
              Default order slippage (%)
            </label>
            <input
              type="number"
              step="0.01"
              min="0"
              max="5"
              value={defaultSlippage}
              onChange={(e) => setDefaultSlippage(e.target.value)}
              className="w-full h-10 px-3 rounded-lg bg-input border border-border font-num text-sm text-txt-primary"
            />
          </div>
        </div>
        <button
          onClick={() =>
            updateMode({
              daily_max_loss: parseFloat(dailyMaxLoss) || 500,
              max_api_failures: parseInt(maxApiFailures, 10) || 5,
              default_slippage_pct: Math.max(0, Math.min(5, parseFloat(defaultSlippage) || 0)),
            })
          }
          className="px-4 py-2 rounded-lg bg-[#25262B] hover:bg-[#303238] border border-border text-xs font-semibold text-txt-primary"
        >
          Save safety limits
        </button>
      </div>
    </main>
  )
}
