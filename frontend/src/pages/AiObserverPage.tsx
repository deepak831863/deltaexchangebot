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
  Trophy,
  Rocket,
  ShieldAlert,
  Newspaper,
} from 'lucide-react'
import { apiRequest, fmtPrice } from '../api/client'
import type {
  AiAlert,
  AiStatus,
  Market,
  RecommendationPick,
  RecommendationsPayload,
} from '../types'
import { useToast } from '../context/ToastContext'
import { GridCreateModal } from './GridCreateModal'

type CategoryTab = 'all' | 'crypto' | 'stocks' | 'rwa' | 'commodities'
type PageView = 'setups' | 'news'

const CAT_TABS: { key: CategoryTab; label: string }[] = [
  { key: 'all', label: 'All News' },
  { key: 'crypto', label: 'Crypto' },
  { key: 'stocks', label: 'Stocks' },
  { key: 'rwa', label: 'RWA' },
  { key: 'commodities', label: 'Metals' },
]

const BOT_LABELS: Record<string, string> = {
  futures_grid: 'Futures Grid Bot',
  cross_margin_grid: 'Cross Margin Grid',
  futures_dca: 'Futures DCA Bot',
  futures_moon: 'Futures Moon',
  adaptive_infinity_grid: 'Adaptive Infinity Grid',
}

function formatDateTime(val?: string | null): string {
  if (!val) return '—'
  const d = new Date(val)
  if (Number.isNaN(d.getTime())) return val
  return d.toLocaleString('en-IN', {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: true,
  })
}

export function AiObserverPage() {
  const toast = useToast()
  const [view, setView] = useState<PageView>('setups')
  const [status, setStatus] = useState<AiStatus | null>(null)
  const [alerts, setAlerts] = useState<AiAlert[]>([])
  const [recs, setRecs] = useState<RecommendationsPayload | null>(null)
  const [recsLoading, setRecsLoading] = useState(true)
  const [recsRefreshing, setRecsRefreshing] = useState(false)
  const [launchMarket, setLaunchMarket] = useState<Market | null>(null)
  const [launchSetup, setLaunchSetup] = useState<RecommendationPick['setup'] | null>(null)

  const [tab, setTab] = useState<CategoryTab>('all')
  const [highOnly, setHighOnly] = useState(false)
  const [loading, setLoading] = useState(true)
  const [scanning, setScanning] = useState(false)

  // Gemini Settings form
  const [apiKey, setApiKey] = useState('')
  const [model, setModel] = useState('gemini-3.5-flash-lite')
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
      setModel(st.model || 'gemini-3.5-flash-lite')
      setIntervalMin(String(st.interval_minutes || 30))
      setAlerts(al.alerts || [])
    } catch (err: any) {
      toast.error(err?.message || 'Failed to load AI News Observer')
    } finally {
      setLoading(false)
    }
  }, [tab, highOnly, toast])

  const loadRecs = useCallback(async () => {
    setRecsLoading(true)
    try {
      const data = await apiRequest<RecommendationsPayload>('/api/ai/recommendations')
      setRecs(data)
    } catch (err: any) {
      toast.error(err?.message || 'Failed to load AI setups')
    } finally {
      setRecsLoading(false)
    }
  }, [toast])

  useEffect(() => {
    loadAll()
    loadRecs()
    const iv = setInterval(loadAll, 20000)
    return () => clearInterval(iv)
  }, [loadAll, loadRecs])

  const handleRefreshRecs = async () => {
    setRecsRefreshing(true)
    try {
      const data = await apiRequest<RecommendationsPayload>('/api/ai/recommendations/refresh', {
        method: 'POST',
      })
      setRecs(data)
      toast.success(`Analyzed ${data.total_scanned} live tokens (${data.summary_engine})`)
    } catch (err: any) {
      toast.error(err?.message || 'Could not refresh recommendations')
    } finally {
      setRecsRefreshing(false)
    }
  }

  const handleLaunchPick = async (pick: RecommendationPick) => {
    try {
      const m = await apiRequest<Market>(`/api/markets/${encodeURIComponent(pick.symbol)}`)
      setLaunchSetup(pick.setup)
      setLaunchMarket(m)
    } catch (err: any) {
      toast.error(err?.message || `Could not open ${pick.symbol}`)
    }
  }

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
    loadAll()
  }

  const handleClearRead = async () => {
    if (!window.confirm('Delete all read news alerts to free memory?')) return
    try {
      const res = await apiRequest<{ deleted: number }>('/api/ai/alerts/clear/read', { method: 'DELETE' })
      toast.success(`Deleted ${res.deleted} read alert(s)`)
      loadAll()
    } catch (err: any) {
      toast.error(err?.message || 'Failed deleting read alerts')
    }
  }

  const handleDeleteAllAlerts = async () => {
    if (!window.confirm('Delete ALL saved news alerts to free memory?')) return
    try {
      const res = await apiRequest<{ deleted: number }>('/api/ai/alerts/clear/all', { method: 'DELETE' })
      setAlerts([])
      setStatus((prev) => (prev ? { ...prev, unread_count: 0, high_unread_count: 0 } : prev))
      toast.success(`Deleted all ${res.deleted} alert(s)`)
    } catch (err: any) {
      toast.error(err?.message || 'Failed deleting all alerts')
    }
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
              AI Strategist &amp; News
            </h1>
            {status && (
              <span
                className={`text-xs font-semibold px-2.5 py-1 rounded-full border ${
                  status.has_key
                    ? 'bg-profit/15 text-profit border-profit/30'
                    : 'bg-accent/15 text-accent border-accent/30'
                }`}
              >
                {status.has_key ? `Gemini Active (${status.model})` : 'Quant Engine Active (add Gemini key for AI thesis)'}
              </span>
            )}
          </div>
          <p className="text-sm sm:text-base text-txt-muted mt-1.5">
            Live 30-day quantitative scoring + AI long-term news analysis across Crypto, Metals &amp; RWA Stocks.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            onClick={view === 'setups' ? handleRefreshRecs : handleScanNow}
            disabled={recsRefreshing || scanning}
            className="inline-flex items-center gap-2 px-4 py-2.5 rounded-lg bg-accent hover:bg-accent-hover disabled:opacity-60 text-white font-bold text-sm"
          >
            <RefreshCw className={`w-4 h-4 ${recsRefreshing || scanning ? 'animate-spin' : ''}`} />
            <span>
              {view === 'setups'
                ? recsRefreshing ? 'Scoring Markets…' : 'Refresh Live Analysis'
                : scanning ? 'Scanning…' : 'Scan News Now'}
            </span>
          </button>
        </div>
      </div>

      {/* Main View Switcher */}
      <div className="inline-flex items-center bg-card border border-border rounded-xl p-1 gap-1">
        <button
          onClick={() => setView('setups')}
          className={`inline-flex items-center gap-2 px-4 py-2 rounded-lg text-sm font-bold transition-colors ${
            view === 'setups' ? 'bg-accent text-white' : 'text-txt-muted hover:text-txt-primary'
          }`}
        >
          <Trophy className="w-4 h-4" />
          <span>Best 1W–1M Setups</span>
        </button>
        <button
          onClick={() => setView('news')}
          className={`inline-flex items-center gap-2 px-4 py-2 rounded-lg text-sm font-bold transition-colors ${
            view === 'news' ? 'bg-accent text-white' : 'text-txt-muted hover:text-txt-primary'
          }`}
        >
          <Newspaper className="w-4 h-4" />
          <span>Live News Alerts</span>
          {status && status.unread_count > 0 && (
            <span className="font-num text-[10px] px-1.5 py-0.5 rounded-full bg-page/60">
              {status.unread_count}
            </span>
          )}
        </button>
      </div>

      {/* Gemini API Config Card (always accessible) */}
      <div className="bg-card border border-border rounded-2xl p-5 space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="flex items-center gap-2 flex-wrap">
            <KeyRound className="w-4 h-4 text-accent" />
            <h2 className="text-sm font-bold text-txt-primary">Gemini API Configuration</h2>
            <span className="text-[11px] text-txt-muted">· powers News Observer &amp; live web search in 1W–1M Recommendations</span>
            <a href="https://aistudio.google.com/apikey" target="_blank" rel="noreferrer" className="text-xs text-accent hover:underline ml-1">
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
            <select value={model} onChange={(e) => setModel(e.target.value)} className="w-full h-10 px-3 rounded-lg bg-input border border-border text-xs text-txt-primary">
              <option value="gemini-3.5-flash-lite">gemini-3.5-flash-lite (Recommended · Fast &amp; Cheap)</option>
              <option value="gemini-3.5-flash">gemini-3.5-flash (Balanced)</option>
              <option value="gemini-3.5-pro">gemini-3.5-pro (Deep Analysis)</option>
            </select>
          </div>
          <div className="md:col-span-2">
            <label className="block text-[11px] text-txt-muted mb-1">Check every</label>
            <select value={intervalMin} onChange={(e) => setIntervalMin(e.target.value)} className="w-full h-10 px-3 rounded-lg bg-input border border-border text-xs text-txt-primary">
              <option value="15">15 min</option>
              <option value="30">30 min</option>
              <option value="60">60 min</option>
              <option value="120">2 hours</option>
            </select>
          </div>
          <div className="md:col-span-2">
            <button type="submit" disabled={saving} className="w-full h-10 rounded-lg bg-accent hover:bg-accent-hover disabled:opacity-60 text-white text-xs font-bold">
              {saving ? 'Saving…' : 'Save'}
            </button>
          </div>
        </form>

        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex items-center gap-2">
            {status?.has_key && (
              <>
                <button onClick={handleTestKey} disabled={testing} className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#25262B] border border-border text-txt-primary font-semibold">
                  <PlugZap className="w-3.5 h-3.5 text-profit" />
                  <span>{testing ? 'Testing…' : 'Test Gemini Key'}</span>
                </button>
                <button onClick={handleDeleteKey} className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-loss/15 border border-loss/35 text-loss font-semibold">
                  <Trash2 className="w-3.5 h-3.5" />
                  <span>Delete key</span>
                </button>
              </>
            )}
          </div>
          <span className="text-txt-muted font-num text-[11px] flex items-center gap-1.5">
            <Clock className="w-3.5 h-3.5" />
            Last news scan: {status?.last_scan_at ? formatDateTime(status.last_scan_at) : 'Never'}
          </span>
        </div>

        {testNote && (
          <div className={`rounded-lg border px-3 py-2 text-xs font-num ${testNote.ok ? 'border-profit/40 bg-profit/10 text-profit' : 'border-loss/40 bg-loss/10 text-loss'}`}>
            {testNote.msg}
          </div>
        )}
      </div>

      {/* === VIEW 1: BEST 1W–1M SETUPS === */}
      {view === 'setups' ? (
        <div className="space-y-5">
          {recs?.summary && (
            <div className="bg-card border border-accent/35 rounded-2xl p-5 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-sm font-bold text-accent flex items-center gap-2">
                  <Trophy className="w-4 h-4" />
                  1-Week to 1-Month Portfolio Recommendation
                </h2>
                <div className="flex flex-wrap items-center gap-2 text-[11px] font-num">
                  <span className="px-2.5 py-1 rounded-full bg-page border border-border text-txt-muted">
                    {recs.summary_engine === 'gemini_web_search'
                      ? 'Gemini + Live Web Search'
                      : recs.summary_engine === 'gemini'
                      ? 'Gemini AI'
                      : 'Quant Engine (add Gemini key for Web Search)'}
                  </span>
                  <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-accent/15 border border-accent/30 text-accent font-semibold">
                    <Clock className="w-3.5 h-3.5" />
                    {formatDateTime(recs.generated_at)}
                  </span>
                </div>
              </div>
              <p className="text-xs sm:text-sm text-txt-primary leading-relaxed">{recs.summary}</p>
              {recs.web_sources && recs.web_sources.length > 0 && (
                <div className="flex flex-wrap items-center gap-2 pt-1">
                  <span className="text-[10px] uppercase tracking-wider text-txt-muted font-semibold">Web Sources:</span>
                  {recs.web_sources.map((src, i) => (
                    <a
                      key={i}
                      href={src.url}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-page border border-border text-[11px] text-txt-primary hover:border-accent/50 hover:text-accent max-w-[220px] truncate"
                      title={src.title}
                    >
                      <span className="truncate">{src.title}</span>
                      <ExternalLink className="w-2.5 h-2.5 shrink-0" />
                    </a>
                  ))}
                </div>
              )}
              <p className="text-[11px] text-txt-muted flex items-center gap-1.5">
                <ShieldAlert className="w-3.5 h-3.5 text-accent shrink-0" />
                Scores measure liquidity, fee edge, 30d swing, Kaufman trend ratio, funding &amp; news — never guaranteed profit. Always paper-test first.
              </p>
            </div>
          )}

          {recsLoading && !recs ? (
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              {Array.from({ length: 4 }).map((_, i) => (
                <div key={i} className="h-56 rounded-2xl bg-card animate-pulse" />
              ))}
            </div>
          ) : (
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              {(recs?.picks || []).map((p, idx) => {
                const scoreCls = p.score >= 78 ? 'text-profit border-profit/40 bg-profit/15' : p.score >= 60 ? 'text-accent border-accent/40 bg-accent/15' : 'text-loss border-loss/40 bg-loss/15'
                const riskCls = p.risk_level === 'Low' ? 'text-profit' : p.risk_level === 'Medium' ? 'text-accent' : 'text-loss'
                return (
                  <div key={p.symbol} className="bg-card border border-border rounded-2xl p-5 flex flex-col gap-3.5">
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-num text-xs font-bold text-txt-muted">#{idx + 1}</span>
                          <span className="font-num text-lg font-extrabold text-txt-primary">{p.symbol}</span>
                          <span className="text-[10px] uppercase font-bold px-2 py-0.5 rounded bg-[#232429] text-txt-muted">{p.category}</span>
                          <span className={`text-[10px] uppercase font-bold ${riskCls}`}>{p.risk_level} Risk</span>
                        </div>
                        <p className="text-xs text-txt-muted mt-0.5">
                          {p.name} · Live: <span className="font-num text-txt-primary">${fmtPrice(p.mark_price, p.tick_size)}</span>
                          {recs?.generated_at && (
                            <span className="font-num text-[10px] text-txt-muted ml-2">· {formatDateTime(recs.generated_at)}</span>
                          )}
                        </p>
                      </div>
                      <div className={`px-3 py-1.5 rounded-xl border text-center shrink-0 ${scoreCls}`}>
                        <span className="font-num text-lg font-extrabold block leading-none">{p.score}</span>
                        <span className="text-[9px] uppercase font-bold opacity-80">Score</span>
                      </div>
                    </div>

                    {/* Recommended Bot Setup Strip */}
                    <div className="rounded-xl bg-page border border-border p-3.5 grid grid-cols-2 sm:grid-cols-4 gap-2.5 text-xs font-num">
                      <div>
                        <span className="font-sans text-[10px] text-txt-muted block">Recommended Bot</span>
                        <span className="font-sans font-bold text-accent">{BOT_LABELS[p.setup.bot_type] || p.setup.bot_type}</span>
                      </div>
                      <div>
                        <span className="font-sans text-[10px] text-txt-muted block">Direction / Lev</span>
                        <span className="uppercase font-bold text-txt-primary">{p.setup.direction} · {p.setup.leverage}x</span>
                      </div>
                      <div>
                        <span className="font-sans text-[10px] text-txt-muted block">
                          {p.setup.bot_type === 'futures_dca' ? 'DCA Safety Orders' : 'Price Range'}
                        </span>
                        <span className="text-txt-primary">
                          {p.setup.bot_type === 'futures_dca'
                            ? `${p.setup.dca?.max_safety_orders} SOs (${p.setup.dca?.price_deviation_pct}% dev)`
                            : `$${fmtPrice(p.setup.lower_price, p.tick_size)}–$${fmtPrice(p.setup.upper_price, p.tick_size)}`}
                        </span>
                      </div>
                      <div>
                        <span className="font-sans text-[10px] text-txt-muted block">
                          {p.setup.bot_type === 'futures_dca' ? 'TP Bounce' : 'Grids / Net Step'}
                        </span>
                        <span className="text-profit font-bold">
                          {p.setup.bot_type === 'futures_dca'
                            ? `${p.setup.dca?.take_profit_pct}%`
                            : `${p.setup.grid_count} (~${p.setup.net_profit_per_grid_pct.toFixed(2)}%)`}
                        </span>
                      </div>
                    </div>

                    {/* 30d Live Quant Stats */}
                    <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] font-num text-txt-muted">
                      <span>30d: <strong className={p.stats_30d.change_pct >= 0 ? 'text-profit' : 'text-loss'}>{p.stats_30d.change_pct >= 0 ? '+' : ''}{p.stats_30d.change_pct}%</strong></span>
                      <span>Swing: <strong className="text-txt-primary">{p.stats_30d.swing_pct}%</strong></span>
                      <span>Regime: <strong className="text-txt-primary">{p.stats_30d.regime}</strong> (ER {p.stats_30d.efficiency_ratio})</span>
                      <span>Vol: <strong className="text-txt-primary">${p.stats_30d.volume_24h_m}M</strong></span>
                      <span>Fund/8h: <strong className="text-txt-primary">{p.stats_30d.funding_8h_pct >= 0 ? '+' : ''}{p.stats_30d.funding_8h_pct}%</strong></span>
                      {p.setup.stop_loss && <span>SL: <strong className="text-loss">${fmtPrice(p.setup.stop_loss, p.tick_size)}</strong></span>}
                    </div>

                    {/* Reasons & Risks */}
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-[11px]">
                      <div className="space-y-1">
                        {p.reasons.map((r, i) => (
                          <p key={i} className="text-profit leading-snug">• {r}</p>
                        ))}
                      </div>
                      <div className="space-y-1">
                        {p.risks.map((r, i) => (
                          <p key={i} className="text-txt-muted leading-snug">⚠ {r}</p>
                        ))}
                      </div>
                    </div>

                    <button
                      onClick={() => handleLaunchPick(p)}
                      className="mt-auto w-full h-10 rounded-xl bg-accent hover:bg-accent-hover text-white font-bold text-xs inline-flex items-center justify-center gap-2 transition-colors"
                    >
                      <Rocket className="w-4 h-4" />
                      <span>Launch This Setup ({p.symbol}) →</span>
                    </button>
                  </div>
                )
              })}
            </div>
          )}
        </div>
      ) : (
        /* === VIEW 2: LIVE NEWS ALERTS === */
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
            <div className="flex flex-wrap items-center gap-3 text-xs">
              <span className="font-num text-[11px] text-txt-muted">{alerts.length} saved</span>
              <label className="inline-flex items-center gap-1.5 text-txt-muted cursor-pointer">
                <input type="checkbox" checked={highOnly} onChange={(e) => setHighOnly(e.target.checked)} className="accent-loss" />
                <span>High impact only</span>
              </label>
              <button onClick={handleReadAll} className="inline-flex items-center gap-1 text-accent hover:underline font-semibold whitespace-nowrap">
                <CheckCheck className="w-4 h-4" /> Mark all read
              </button>
              <button
                onClick={handleClearRead}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-[#232429] hover:bg-[#2E3037] border border-border text-txt-muted hover:text-txt-primary font-semibold whitespace-nowrap"
                title="Delete all read alerts to free memory"
              >
                <Trash2 className="w-3.5 h-3.5" /> Clear read
              </button>
              <button
                onClick={handleDeleteAllAlerts}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-loss/15 hover:bg-loss/25 border border-loss/35 text-loss font-semibold whitespace-nowrap"
                title="Delete ALL saved news alerts"
              >
                <Trash2 className="w-3.5 h-3.5" /> Delete all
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
                      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-txt-muted font-num">
                        {a.pub_date && (
                          <span>Published: <strong className="text-txt-primary font-medium">{formatDateTime(a.pub_date)}</strong></span>
                        )}
                        <span>Detected: <strong className="text-txt-primary font-medium">{formatDateTime(a.created_at)}</strong></span>
                        <span>Engine: {a.engine}</span>
                        {a.source_url && (
                          <a href={a.source_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-accent hover:underline font-sans">
                            Read source <ExternalLink className="w-3 h-3" />
                          </a>
                        )}
                      </div>
                    </div>
                    <div className="flex items-center gap-1.5 shrink-0">
                      {!a.read && (
                        <button onClick={() => handleMarkRead(a.id)} className="p-2 rounded-lg bg-[#232429] border border-border text-profit hover:bg-[#2D2F36]" title="Mark read">
                          <Check className="w-3.5 h-3.5" />
                        </button>
                      )}
                      <button onClick={() => handleDeleteAlert(a.id)} className="p-2 rounded-lg bg-[#232429] border border-border text-txt-muted hover:text-loss" title="Delete alert">
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {launchMarket && (
        <GridCreateModal
          market={launchMarket}
          initialSetup={launchSetup}
          onClose={() => {
            setLaunchMarket(null)
            setLaunchSetup(null)
          }}
        />
      )}
    </main>
  )
}
