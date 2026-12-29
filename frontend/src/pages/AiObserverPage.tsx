import { useCallback, useEffect, useState } from 'react'
import {
  Sparkles,
  RefreshCw,
  CheckCheck,
  ExternalLink,
  Trash2,
  KeyRound,
  PlugZap,
  Check,
  AlertCircle,
  Clock,
} from 'lucide-react'
import { apiRequest } from '../api/client'
import type { AiAlert, AiStatus } from '../types'
import { useToast } from '../context/ToastContext'

type CategoryTab = 'all' | 'crypto' | 'stocks' | 'rwa' | 'commodities'

const CAT_TABS: { key: CategoryTab; label: string }[] = [
  { key: 'all', label: 'All News' },
  { key: 'crypto', label: 'Crypto' },
  { key: 'stocks', label: 'Stocks' },
  { key: 'rwa', label: 'RWA' },
  { key: 'commodities', label: 'Metals' },
]

export function AiObserverPage() {
  const toast = useToast()
  const [status, setStatus] = useState<AiStatus | null>(null)
  const [alerts, setAlerts] = useState<AiAlert[]>([])
  const [tab, setTab] = useState<CategoryTab>('all')
  const [highOnly, setHighOnly] = useState(false)
  const [loading, setLoading] = useState(true)
  const [scanning, setScanning] = useState(false)

  // Settings form
  const [apiKey, setApiKey] = useState('')
  const [model, setModel] = useState('gemini-2.5-flash')
  const [intervalMin, setIntervalMin] = useState('30')
  const [saving, setSaving] = useState(false)
  const [testing, setTesting] = useState(false)
  const [testNote, setTestNote] = useState<{ ok: boolean; msg: string } | null>(null)

  const loadAll = useCallback(async () => {
    try {
      const [st, al] = await Promise.all([
        apiRequest<AiStatus>('/api/ai/status'),
        apiRequest<{ alerts: AiAlert[] }>(
          `/api/ai/alerts?category=${tab}&impact=${highOnly ? 'high' : 'all'}&limit=80`
        ),
      ])
      setStatus(st)
      setModel(st.model || 'gemini-2.5-flash')
      setIntervalMin(String(st.interval_minutes || 30))
      setAlerts(al.alerts || [])
    } catch (err: any) {
      toast.error(err?.message || 'Failed to load AI News Observer')
    } finally {
      setLoading(false)
    }
  }, [tab, highOnly, toast])

  useEffect(() => {
    loadAll()
    const iv = setInterval(loadAll, 20000)
    return () => clearInterval(iv)
  }, [loadAll])

  const handleSaveSettings = async (e: React.FormEvent) => {
    e.preventDefault()
    setSaving(true)
    setTestNote(null)
    try {
      const payload: any = {
        model,
        interval_minutes: parseInt(intervalMin, 10) || 30,
      }
      if (apiKey.trim()) payload.gemini_api_key = apiKey.trim()
      const st = await apiRequest<AiStatus>('/api/ai/settings', {
        method: 'POST',
        body: JSON.stringify(payload),
      })
      setStatus(st)
      setApiKey('')
      toast.success(payload.gemini_api_key ? 'Gemini API key encrypted & saved!' : 'AI observer settings updated')
    } catch (err: any) {
      toast.error(err?.message || 'Could not save AI settings')
    } finally {
      setSaving(false)
    }
  }

  const handleToggleEnabled = async () => {
    if (!status) return
    try {
      const st = await apiRequest<AiStatus>('/api/ai/settings', {
        method: 'POST',
        body: JSON.stringify({ enabled: !status.enabled }),
      })
      setStatus(st)
      toast.success(st.enabled ? 'Auto news monitoring ON' : 'Auto news monitoring paused')
    } catch (err: any) {
      toast.error(err?.message || 'Failed toggling observer')
    }
  }

  const handleTestKey = async () => {
    setTesting(true)
    setTestNote(null)
    try {
      const res = await apiRequest<{ ok: boolean; model: string; reply: string }>('/api/ai/test', {
        method: 'POST',
      })
      setTestNote({ ok: true, msg: `Gemini Connected (${res.model}) — reply: ${res.reply}` })
      toast.success('Gemini API key verified!')
    } catch (err: any) {
      setTestNote({ ok: false, msg: err?.message || 'Gemini test failed' })
      toast.error(err?.message || 'Gemini test failed')
    } finally {
      setTesting(false)
    }
  }

  const handleDeleteKey = async () => {
    if (!window.confirm('Remove stored Gemini API key?')) return
    try {
      const st = await apiRequest<AiStatus>('/api/ai/settings/key', { method: 'DELETE' })
      setStatus(st)
      setTestNote(null)
      toast.success('Gemini API key removed')
    } catch (err: any) {
      toast.error(err?.message || 'Failed to delete key')
    }
  }

  const handleScanNow = async () => {
    setScanning(true)
    try {
      const res = await apiRequest<{ new_alerts: number; checked: number; engine: string }>('/api/ai/scan', {
        method: 'POST',
      })
      toast.success(`Scanned ${res.checked} fresh headlines → ${res.new_alerts} new alert(s) (${res.engine})`)
      loadAll()
    } catch (err: any) {
      toast.error(err?.message || 'News scan failed')
    } finally {
      setScanning(false)
    }
  }

  const handleMarkRead = async (id: string) => {
    await apiRequest(`/api/ai/alerts/${id}/read`, { method: 'POST' }).catch(() => {})
    setAlerts((prev) => prev.map((a) => (a.id === id ? { ...a, read: true } : a)))
    setStatus((prev) => (prev ? { ...prev, unread_count: Math.max(0, prev.unread_count - 1) } : prev))
  }

  const handleReadAll = async () => {
    await apiRequest('/api/ai/alerts/read-all', { method: 'POST' }).catch(() => {})
    setAlerts((prev) => prev.map((a) => ({ ...a, read: true })))
    setStatus((prev) => (prev ? { ...prev, unread_count: 0, high_unread_count: 0 } : prev))
    toast.success('All alerts marked read')
  }

  const handleDeleteAlert = async (id: string) => {
    await apiRequest(`/api/ai/alerts/${id}`, { method: 'DELETE' }).catch(() => {})
    setAlerts((prev) => prev.filter((a) => a.id !== id))
  }

  const sentBadge = (s: string) =>
    s === 'bullish'
      ? 'bg-profit/15 text-profit border-profit/30'
      : s === 'bearish'
      ? 'bg-loss/15 text-loss border-loss/30'
      : s === 'volatile'
      ? 'bg-accent/15 text-accent border-accent/30'
      : 'bg-[#25262B] text-txt-muted border-border'

  const impactBadge = (imp: string) =>
    imp === 'high'
      ? 'bg-loss/20 text-loss border-loss/40'
      : imp === 'medium'
      ? 'bg-accent/15 text-accent border-accent/30'
      : 'bg-[#25262B] text-txt-muted border-border'

  return (
    <main className="max-w-[1440px] mx-auto px-4 sm:px-6 pt-8 pb-4 w-full space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-4">
        <div>
          <div className="flex items-center gap-2.5 flex-wrap">
            <h1 className="text-3xl sm:text-4xl font-extrabold tracking-tight text-txt-primary flex items-center gap-2.5">
              <Sparkles className="w-7 h-7 text-accent" />
              AI News Observer
            </h1>
            {status && (
              <span
                className={`text-xs font-semibold px-2.5 py-1 rounded-full border ${
                  status.has_key
                    ? 'bg-profit/15 text-profit border-profit/30'
                    : 'bg-accent/15 text-accent border-accent/30'
                }`}
              >
                {status.has_key ? `Gemini Active (${status.model})` : 'Rule-based preview (add Gemini key)'}
              </span>
            )}
          </div>
          <p className="text-sm sm:text-base text-txt-muted mt-1.5">
            Monitors live Crypto, Stocks, RWA &amp; Metals news and flags long-term effects on your site with on-site notifications.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            onClick={handleScanNow}
            disabled={scanning || status?.scanning}
            className="inline-flex items-center gap-2 px-4 py-2.5 rounded-lg bg-accent hover:bg-accent-hover disabled:opacity-60 text-white font-bold text-sm"
          >
            <RefreshCw className={`w-4 h-4 ${scanning || status?.scanning ? 'animate-spin' : ''}`} />
            <span>{scanning || status?.scanning ? 'Scanning…' : 'Scan News Now'}</span>
          </button>
        </div>
      </div>

      {/* Gemini API Config Card */}
      <div className="bg-card border border-border rounded-2xl p-5 space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <KeyRound className="w-4 h-4 text-accent" />
            <h2 className="text-sm font-bold text-txt-primary">Gemini API Configuration</h2>
            <a
              href="https://aistudio.google.com/apikey"
              target="_blank"
              rel="noreferrer"
              className="text-xs text-accent hover:underline ml-2"
            >
              Get free Gemini API key →
            </a>
          </div>
          <div className="flex items-center gap-3">
            <span className="text-xs text-txt-muted">24/7 Auto-Observe</span>
            <button
              onClick={handleToggleEnabled}
              className={`w-11 h-6 rounded-full p-0.5 transition-colors ${status?.enabled ? 'bg-profit' : 'bg-[#2B2D33]'}`}
              aria-label="Toggle auto observe"
            >
              <span className={`block w-5 h-5 rounded-full bg-white transition-transform ${status?.enabled ? 'translate-x-5' : 'translate-x-0'}`} />
            </button>
          </div>
        </div>

        <form onSubmit={handleSaveSettings} className="grid grid-cols-1 md:grid-cols-12 gap-3 items-end">
          <div className="md:col-span-5">
            <label className="block text-[11px] text-txt-muted mb-1">
              Gemini API Key {status?.has_key ? `(saved: ${status.gemini_api_key_masked})` : '(encrypted at rest)'}
            </label>
            <input
              type="password"
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              placeholder={status?.has_key ? 'Leave blank to keep existing key' : 'AIza...'}
              autoComplete="new-password"
              className="w-full h-10 px-3 rounded-lg bg-input border border-border font-num text-xs text-txt-primary focus:outline-none focus:border-accent"
            />
          </div>
          <div className="md:col-span-3">
            <label className="block text-[11px] text-txt-muted mb-1">Model</label>
            <select
              value={model}
              onChange={(e) => setModel(e.target.value)}
              className="w-full h-10 px-3 rounded-lg bg-input border border-border text-xs text-txt-primary"
            >
              <option value="gemini-2.5-flash">gemini-2.5-flash (Fast &amp; Cheap)</option>
              <option value="gemini-2.0-flash">gemini-2.0-flash</option>
              <option value="gemini-2.5-pro">gemini-2.5-pro (Deep Analysis)</option>
            </select>
          </div>
          <div className="md:col-span-2">
            <label className="block text-[11px] text-txt-muted mb-1">Check every</label>
            <select
              value={intervalMin}
              onChange={(e) => setIntervalMin(e.target.value)}
              className="w-full h-10 px-3 rounded-lg bg-input border border-border text-xs text-txt-primary"
            >
              <option value="15">15 min</option>
              <option value="30">30 min</option>
              <option value="60">60 min</option>
              <option value="120">2 hours</option>
            </select>
          </div>
          <div className="md:col-span-2 flex gap-2">
            <button
              type="submit"
              disabled={saving}
              className="flex-1 h-10 rounded-lg bg-accent hover:bg-accent-hover disabled:opacity-60 text-white text-xs font-bold"
            >
              {saving ? 'Saving…' : 'Save'}
            </button>
          </div>
        </form>

        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex items-center gap-2">
            {status?.has_key && (
              <>
                <button
                  onClick={handleTestKey}
                  disabled={testing}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#25262B] border border-border text-txt-primary font-semibold"
                >
                  <PlugZap className="w-3.5 h-3.5 text-profit" />
                  <span>{testing ? 'Testing…' : 'Test Gemini Key'}</span>
                </button>
                <button
                  onClick={handleDeleteKey}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-loss/15 border border-loss/35 text-loss font-semibold"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                  <span>Delete key</span>
                </button>
              </>
            )}
          </div>
          <span className="text-txt-muted font-num text-[11px] flex items-center gap-1.5">
            <Clock className="w-3.5 h-3.5" />
            Last scan: {status?.last_scan_at ? new Date(status.last_scan_at).toLocaleString() : 'Never'}
          </span>
        </div>

        {testNote && (
          <div className={`rounded-lg border px-3 py-2 text-xs font-num ${testNote.ok ? 'border-profit/40 bg-profit/10 text-profit' : 'border-loss/40 bg-loss/10 text-loss'}`}>
            {testNote.msg}
          </div>
        )}
        {status?.last_error && (
          <div className="rounded-lg border border-loss/40 bg-loss/10 px-3 py-2 text-xs text-loss flex items-start gap-2">
            <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
            <span>{status.last_error}</span>
          </div>
        )}
      </div>

      {/* Alerts Feed */}
      <div className="bg-card border border-border rounded-2xl overflow-hidden">
        <div className="px-5 py-3.5 border-b border-border flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="flex items-center gap-1 overflow-x-auto">
            {CAT_TABS.map((t) => (
              <button
                key={t.key}
                onClick={() => setTab(t.key)}
                className={`relative px-3.5 py-2 text-sm font-semibold whitespace-nowrap ${tab === t.key ? 'text-txt-primary' : 'text-txt-muted hover:text-txt-primary'}`}
              >
                {t.label}
                {tab === t.key && <span className="absolute left-2 right-2 bottom-0 h-[2px] bg-accent rounded-full" />}
              </button>
            ))}
          </div>

          <div className="flex items-center gap-3 text-xs">
            <label className="inline-flex items-center gap-1.5 text-txt-muted cursor-pointer">
              <input type="checkbox" checked={highOnly} onChange={(e) => setHighOnly(e.target.checked)} className="accent-loss" />
              <span>High impact only</span>
            </label>
            <button onClick={handleReadAll} className="inline-flex items-center gap-1 text-accent hover:underline font-semibold whitespace-nowrap">
              <CheckCheck className="w-4 h-4" /> Mark all read
            </button>
          </div>
        </div>

        {loading ? (
          <div className="p-6 space-y-3">
            <div className="h-24 rounded-xl bg-[#1E1F24] animate-pulse" />
            <div className="h-24 rounded-xl bg-[#1E1F24] animate-pulse" />
          </div>
        ) : alerts.length === 0 ? (
          <div className="py-16 px-4 text-center">
            <p className="text-txt-primary font-semibold">No AI news alerts yet</p>
            <p className="text-sm text-txt-muted mt-1">Click <strong>Scan News Now</strong> above to analyze live Crypto, Stocks, RWA &amp; Metals news.</p>
          </div>
        ) : (
          <div className="divide-y divide-border/70">
            {alerts.map((a) => (
              <div key={a.id} className={`p-5 transition-colors ${a.read ? 'opacity-75' : 'bg-[#1A1B20]'}`}>
                <div className="flex flex-col lg:flex-row lg:items-start justify-between gap-3">
                  <div className="space-y-2 min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      {!a.read && <span className="w-2 h-2 rounded-full bg-accent shrink-0" />}
                      <span className={`text-[10px] uppercase font-bold px-2 py-0.5 rounded border ${impactBadge(a.long_term_impact)}`}>
                        {a.long_term_impact} impact
                      </span>
                      <span className={`text-[10px] uppercase font-bold px-2 py-0.5 rounded border ${sentBadge(a.sentiment)}`}>
                        {a.sentiment}
                      </span>
                      <span className="text-[10px] uppercase font-semibold px-2 py-0.5 rounded bg-[#232429] text-txt-muted">
                        {a.category}
                      </span>
                      <span className="text-[10px] font-num px-2 py-0.5 rounded bg-[#1D1E22] text-txt-muted border border-border">
                        Horizon: {a.time_horizon}
                      </span>
                      {a.affected_symbols.map((sym) => (
                        <span key={sym} className="font-num text-[10px] font-bold px-2 py-0.5 rounded bg-accent/15 text-accent">
                          {sym}
                        </span>
                      ))}
                    </div>

                    <h3 className="text-sm sm:text-base font-bold text-txt-primary leading-snug">{a.title}</h3>
                    <p className="text-xs text-txt-muted leading-relaxed">{a.summary}</p>
                    {a.bot_advice && (
                      <p className="text-xs text-txt-primary bg-page border border-border rounded-lg px-3 py-2">
                        <span className="text-accent font-bold">Bot Advice: </span>
                        {a.bot_advice}
                      </p>
                    )}

                    <div className="flex flex-wrap items-center gap-4 text-[11px] text-txt-muted">
                      <span>{new Date(a.created_at).toLocaleString()}</span>
                      <span className="font-num">Engine: {a.engine}</span>
                      {a.source_url && (
                        <a href={a.source_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-accent hover:underline">
                          Read source <ExternalLink className="w-3 h-3" />
                        </a>
                      )}
                    </div>
                  </div>

                  <div className="flex items-center gap-1.5 shrink-0">
                    {!a.read && (
                      <button
                        onClick={() => handleMarkRead(a.id)}
                        className="p-2 rounded-lg bg-[#232429] border border-border text-profit hover:bg-[#2D2F36]"
                        title="Mark read"
                      >
                        <Check className="w-3.5 h-3.5" />
                      </button>
                    )}
                    <button
                      onClick={() => handleDeleteAlert(a.id)}
                      className="p-2 rounded-lg bg-[#232429] border border-border text-txt-muted hover:text-loss"
                      title="Delete alert"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </main>
  )
}
