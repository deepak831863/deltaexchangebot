import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { ArrowLeft, Square, PlusCircle, RefreshCw, Pause, Play, ShieldCheck, ExternalLink, Sparkles, Infinity as InfinityIcon, RotateCcw } from 'lucide-react'
import type { SeriesMarker, UTCTimestamp } from 'lightweight-charts'
import { apiRequest, fmtDuration, fmtPrice, fmtUsd } from '../api/client'
import type { BotFill, BotSummary, Candle, GridOrder } from '../types'
import { ChartGridPreview } from '../components/ChartGridPreview'
import { useLiveTickers } from '../hooks/useLiveTickers'
import { useToast } from '../context/ToastContext'

export function BotDetailsPage() {
  const { id } = useParams<{ id: string }>()
  const toast = useToast()
  const { ticks } = useLiveTickers(true)

  const [bot, setBot] = useState<BotSummary | null>(null)
  const [levels, setLevels] = useState<number[]>([])
  const [openOrders, setOpenOrders] = useState<GridOrder[]>([])
  const [fills, setFills] = useState<BotFill[]>([])
  const [candles, setCandles] = useState<Candle[]>([])
  const [tab, setTab] = useState<'open' | 'fills'>('open')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [stopOpen, setStopOpen] = useState(false)
  const [closePos, setClosePos] = useState(true)
  const [aiChecking, setAiChecking] = useState(false)
  const [resettingGrid, setResettingGrid] = useState(false)

  const handleResetGrid = async () => {
    if (!bot) return
    setResettingGrid(true)
    try {
      const res = await apiRequest<{ result: { cancelled: number; placed: number } }>(`/api/bots/${bot.id}/reset-grid`, { method: 'POST' })
      toast.success(`Grid reset around live price (cancelled ${res.result.cancelled}, placed ${res.result.placed})`)
      loadDetails()
    } catch (err: any) {
      toast.error(err?.message || 'Failed resetting grid')
    } finally {
      setResettingGrid(false)
    }
  }

  const loadDetails = useCallback(async () => {
    if (!id) return
    try {
      const res = await apiRequest<{
        bot: BotSummary
        levels: number[]
        open_orders: GridOrder[]
        fills: BotFill[]
      }>(`/api/bots/${id}`)
      setBot(res.bot)
      setLevels(res.levels || [])
      setOpenOrders(res.open_orders || [])
      setFills(res.fills || [])
      setError('')

      const cRes = await apiRequest<{ candles: Candle[] }>(
        `/api/markets/${encodeURIComponent(res.bot.symbol)}/candles?resolution=15m&hours=48`
      ).catch(() => ({ candles: [] }))
      setCandles(cRes.candles || [])
    } catch (err: any) {
      setError(err?.message || 'Failed to load bot details')
    } finally {
      setLoading(false)
    }
  }, [id])

  useEffect(() => {
    loadDetails()
    const iv = setInterval(loadDetails, 5000)
    return () => clearInterval(iv)
  }, [loadDetails])

  const markers: SeriesMarker<UTCTimestamp>[] = useMemo(() => {
    return fills.slice(0, 120).map((f) => {
      const ts = Math.floor(new Date(f.timestamp).getTime() / 1000) as UTCTimestamp
      const isBuy = f.side === 'buy'
      return {
        time: ts,
        position: isBuy ? 'belowBar' : 'aboveBar',
        color: isBuy ? '#5CC98A' : '#E05260',
        shape: isBuy ? 'arrowUp' : 'arrowDown',
        text: isBuy ? `B ${f.price}` : `S ${f.price}`,
      }
    })
  }, [fills])

  const handleStop = async () => {
    if (!bot) return
    try {
      const res = await apiRequest<{
        ok: boolean
        cancelled_count?: number
        remaining_orders?: number
        position_closed?: boolean
        remaining_position?: number | null
        errors?: string[]
      }>(`/api/bots/${bot.id}/stop`, {
        method: 'POST',
        body: JSON.stringify({ close_position: closePos }),
      })
      if (res.ok === false || (res.remaining_orders ?? 0) > 0 || (closePos && res.position_closed === false)) {
        const errDetail = res.errors?.slice(0, 2).join('; ') || `Remaining orders: ${res.remaining_orders ?? 0}, position: ${res.remaining_position ?? 'unknown'}`
        toast.error(`Stopped ${bot.symbol} with issues — ${errDetail}`)
      } else if (typeof res.cancelled_count === 'number') {
        toast.success(`Stopped ${bot.symbol} — cancelled ${res.cancelled_count} order(s)${closePos ? ', position closed' : ''}`)
      } else {
        toast.success(`Bot ${bot.symbol} stopped`)
      }
      setStopOpen(false)
      loadDetails()
    } catch (err: any) {
      toast.error(err?.message || 'Failed to stop bot')
    }
  }

  const handleAddMargin = async () => {
    if (!bot) return
    const val = window.prompt('Add margin amount (USDT):', '50')
    if (!val) return
    const amt = parseFloat(val)
    if (!amt || amt <= 0) return
    try {
      await apiRequest(`/api/bots/${bot.id}/add-margin`, {
        method: 'POST',
        body: JSON.stringify({ amount: amt }),
      })
      toast.success(`Added ${fmtUsd(amt)} margin`)
      loadDetails()
    } catch (err: any) {
      toast.error(err?.message || 'Failed to add margin')
    }
  }

  if (loading) {
    return (
      <main className="max-w-[1440px] mx-auto px-4 sm:px-6 py-10 w-full space-y-4">
        <div className="h-10 w-64 rounded-lg bg-card animate-pulse" />
        <div className="h-80 rounded-2xl bg-card animate-pulse" />
      </main>
    )
  }

  if (error || !bot) {
    return (
      <main className="max-w-[1440px] mx-auto px-4 sm:px-6 py-10 w-full">
        <Link to="/bots" className="inline-flex items-center gap-1.5 text-sm text-txt-muted hover:text-txt-primary mb-4">
          <ArrowLeft className="w-4 h-4" /> Back to My Bots
        </Link>
        <div className="bg-card border border-loss/40 rounded-2xl p-6 text-loss text-sm">
          {error || 'Bot not found'}
        </div>
      </main>
    )
  }

  const isRunning = ['running', 'opening_position', 'placing_grid', 'closing', 'waiting_trigger', 'paused'].includes(bot.status)

  const handleToggleAiMonitor = async () => {
    if (!bot) return
    try {
      const next = !bot.ai_monitor_enabled
      await apiRequest(`/api/bots/${bot.id}/ai-monitor`, {
        method: 'POST',
        body: JSON.stringify({ enabled: next }),
      })
      toast.success(next ? 'AI Auto-Guard (30m) enabled' : 'AI Auto-Guard paused')
      loadDetails()
    } catch (err: any) {
      toast.error(err?.message || 'Failed toggling AI Auto-Guard')
    }
  }

  const handleAiCheckNow = async () => {
    if (!bot) return
    setAiChecking(true)
    try {
      const res = await apiRequest<{ verdict: { action: string; confidence: number; impact_scope: string; reason: string; auto_stopped?: boolean } }>(`/api/bots/${bot.id}/ai-check`, {
        method: 'POST',
      })
      const v = res.verdict
      if (v.auto_stopped) {
        toast.error(`AI Auto-Guard STOPPED ${bot.symbol}: ${v.reason}`)
      } else {
        toast.success(`AI Check: ${v.action} (${v.confidence}%, ${v.impact_scope})`)
      }
      loadDetails()
    } catch (err: any) {
      toast.error(err?.message || 'AI check failed')
    } finally {
      setAiChecking(false)
    }
  }

  const handleTogglePause = async () => {
    try {
      const action = bot.status === 'paused' ? 'resume' : 'pause'
      await apiRequest(`/api/bots/${bot.id}/${action}`, { method: 'POST' })
      toast.success(action === 'pause' ? `Paused ${bot.symbol}` : `Resumed ${bot.symbol}`)
      loadDetails()
    } catch (err: any) {
      toast.error(err?.message || 'Failed to update bot state')
    }
  }

  return (
    <main className="max-w-[1440px] mx-auto px-4 sm:px-6 pt-8 pb-4 w-full space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <Link to="/bots" className="inline-flex items-center gap-1.5 text-xs text-txt-muted hover:text-txt-primary mb-2">
            <ArrowLeft className="w-3.5 h-3.5" /> Back to My Bots
          </Link>
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-3xl font-extrabold font-num text-txt-primary">{bot.symbol}</h1>
            <span
              className={`text-xs uppercase font-bold px-2.5 py-0.5 rounded ${
                bot.direction === 'long'
                  ? 'bg-profit/15 text-profit'
                  : bot.direction === 'short'
                  ? 'bg-loss/15 text-loss'
                  : bot.direction === 'hedged'
                  ? 'bg-[#1D2430] text-[#7FB3F5] border border-[#7FB3F5]/30'
                  : 'bg-accent/15 text-accent'
              }`}
            >
              {bot.direction === 'hedged' ? `HEDGED L+S · ${(bot.bot_mode || 'mode_c').replace('_', ' ')}` : bot.direction} · {bot.leverage}x
            </span>
            <span className="text-xs uppercase font-semibold px-2.5 py-0.5 rounded bg-[#232429] text-txt-muted">
              {bot.status.replace('_', ' ')}
            </span>
          </div>
          <p className="text-xs text-txt-muted mt-1 font-num">
            Range {fmtPrice(bot.lower_price, bot.tick_size)} – {fmtPrice(bot.upper_price, bot.tick_size)} · {bot.grid_count} grids · Slippage {(bot.slippage_pct ?? 0).toFixed(2)}% · Running {fmtDuration(bot.started_at, bot.stopped_at)}
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            onClick={loadDetails}
            className="p-2.5 rounded-lg bg-card border border-border text-txt-muted hover:text-txt-primary"
            title="Refresh"
          >
            <RefreshCw className="w-4 h-4" />
          </button>
          {isRunning && (
            <>
              {(bot.status === 'running' || bot.status === 'paused') && (
                <button
                  onClick={handleTogglePause}
                  className="inline-flex items-center gap-1.5 px-3.5 py-2.5 rounded-lg bg-card border border-border text-xs font-semibold text-txt-primary hover:bg-[#1E1F24]"
                >
                  {bot.status === 'paused' ? (
                    <>
                      <Play className="w-3.5 h-3.5 text-profit" /> Resume
                    </>
                  ) : (
                    <>
                      <Pause className="w-3.5 h-3.5 text-accent" /> Pause
                    </>
                  )}
                </button>
              )}
              <button
                onClick={handleAddMargin}
                className="inline-flex items-center gap-1.5 px-3.5 py-2.5 rounded-lg bg-card border border-border text-xs font-semibold text-txt-primary hover:bg-[#1E1F24]"
              >
                <PlusCircle className="w-4 h-4 text-profit" /> Add margin
              </button>
              <button
                onClick={() => setStopOpen(true)}
                className="inline-flex items-center gap-1.5 px-3.5 py-2.5 rounded-lg bg-loss/15 border border-loss/40 text-xs font-semibold text-loss hover:bg-loss/25"
              >
                <Square className="w-3.5 h-3.5 fill-loss" /> Stop Bot
              </button>
            </>
          )}
        </div>
      </div>

      {/* Adaptive Infinity Grid Telemetry Card */}
      {bot.bot_type === 'adaptive_infinity_grid' && (
        <div className="bg-card border border-cyan-500/35 rounded-2xl p-4 sm:p-5 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 flex-wrap">
              <InfinityIcon className="w-4 h-4 text-cyan-400" />
              <h2 className="text-sm font-bold text-txt-primary">Hybrid Adaptive Infinity Telemetry</h2>
              <span className="text-[10px] uppercase font-bold px-2 py-0.5 rounded-full bg-cyan-500/15 text-cyan-300 border border-cyan-500/30">
                Vol: {bot.volatility_regime || 'normal'}
              </span>
              <span className="text-[10px] uppercase font-bold px-2 py-0.5 rounded-full bg-[#25262B] text-txt-primary">
                Shift: {bot.shift_direction || 'sideways'} ({bot.shift_count ?? 0})
              </span>
            </div>
            {isRunning && (
              <button
                onClick={handleResetGrid}
                disabled={resettingGrid}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-cyan-500/15 hover:bg-cyan-500/25 border border-cyan-500/40 text-cyan-300 text-xs font-bold"
              >
                <RotateCcw className={`w-3.5 h-3.5 ${resettingGrid ? 'animate-spin' : ''}`} />
                {resettingGrid ? 'Resetting…' : 'Reset Grid'}
              </button>
            )}
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-6 gap-2.5 text-xs font-num">
            <div className="bg-page border border-border rounded-lg p-2.5">
              <span className="font-sans text-[10px] text-txt-muted block">Active Range</span>
              <span className="text-txt-primary font-bold">${fmtPrice(bot.lower_price, bot.tick_size)}–${fmtPrice(bot.upper_price, bot.tick_size)}</span>
            </div>
            <div className="bg-page border border-border rounded-lg p-2.5">
              <span className="font-sans text-[10px] text-txt-muted block">Previous Range</span>
              <span className="text-txt-muted">{bot.previous_lower_price && bot.previous_upper_price ? `$${fmtPrice(bot.previous_lower_price, bot.tick_size)}–$${fmtPrice(bot.previous_upper_price, bot.tick_size)}` : '—'}</span>
            </div>
            <div className="bg-page border border-border rounded-lg p-2.5">
              <span className="font-sans text-[10px] text-txt-muted block">Dynamic Spacing</span>
              <span className="text-cyan-300 font-bold">{(bot.current_spacing_pct ?? 0).toFixed(3)}%</span>
            </div>
            <div className="bg-page border border-border rounded-lg p-2.5">
              <span className="font-sans text-[10px] text-txt-muted block">ATR ({bot.atr_period ?? 14})</span>
              <span className="text-txt-primary">{bot.current_atr ? `$${fmtPrice(bot.current_atr, bot.tick_size)} (${(bot.current_atr_pct ?? 0).toFixed(2)}%)` : '—'}</span>
            </div>
            <div className="bg-page border border-border rounded-lg p-2.5">
              <span className="font-sans text-[10px] text-txt-muted block">Open Buys / Sells</span>
              <span className="text-txt-primary">
                <span className="text-profit font-bold">{openOrders.filter((o) => o.side === 'buy').length}</span>
                {' / '}
                <span className="text-loss font-bold">{openOrders.filter((o) => o.side === 'sell').length}</span>
              </span>
            </div>
            <div className="bg-page border border-border rounded-lg p-2.5">
              <span className="font-sans text-[10px] text-txt-muted block">Active / Max Levels</span>
              <span className="text-txt-primary font-bold">{openOrders.length} / {bot.max_active_grid_levels ?? bot.grid_count}</span>
            </div>
          </div>
          {bot.shift_history && bot.shift_history.length > 0 && (
            <div className="space-y-1 max-h-32 overflow-y-auto pr-1">
              <span className="text-[10px] uppercase font-bold text-txt-muted block">Shift History</span>
              {bot.shift_history.slice().reverse().slice(0, 6).map((s) => (
                <div key={s.id} className="flex flex-wrap items-center justify-between gap-2 text-[11px] bg-page/60 rounded px-2.5 py-1 font-num">
                  <span className={s.direction === 'up' ? 'text-profit font-bold uppercase' : s.direction === 'down' ? 'text-loss font-bold uppercase' : 'text-cyan-300 font-bold uppercase'}>{s.direction}</span>
                  <span className="text-txt-muted">${fmtPrice(s.previous_lower, bot.tick_size)}–${fmtPrice(s.previous_upper, bot.tick_size)} → <span className="text-txt-primary">${fmtPrice(s.new_lower, bot.tick_size)}–${fmtPrice(s.new_upper, bot.tick_size)}</span></span>
                  <span className="text-[10px] text-txt-muted">space {s.spacing_pct.toFixed(2)}% · cxl {s.cancelled_count} / add {s.placed_count}</span>
                </div>
              ))}
            </div>
          )}
          {bot.risk_events && bot.risk_events.length > 0 && (
            <div className="rounded-lg border border-loss/35 bg-loss/10 p-2.5 text-[11px] text-loss space-y-0.5">
              {bot.risk_events.slice(-3).map((re, i) => (
                <p key={i}>• [{re.code}] {re.message}</p>
              ))}
            </div>
          )}
        </div>
      )}

      {/* AI Auto-Guard (30-Minute Monitor) Card */}
      <div className="bg-card border border-accent/30 rounded-2xl p-4 sm:p-5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2 flex-wrap">
            <ShieldCheck className="w-4 h-4 text-accent" />
            <h2 className="text-sm font-bold text-txt-primary">AI Auto-Guard (30-Minute Monitor)</h2>
            <span
              className={`text-[10px] uppercase font-bold px-2 py-0.5 rounded-full border ${
                bot.ai_monitor_enabled
                  ? 'bg-profit/15 text-profit border-profit/30'
                  : 'bg-[#25262B] text-txt-muted border-border'
              }`}
            >
              {bot.ai_monitor_enabled ? 'Active · Every 30 min' : 'Off'}
            </span>
          </div>
          <div className="flex items-center gap-2">
            {isRunning && (
              <>
                <button
                  onClick={handleToggleAiMonitor}
                  className="px-3 py-1.5 rounded-lg bg-[#25262B] border border-border text-xs font-semibold text-txt-primary hover:border-accent/50"
                >
                  {bot.ai_monitor_enabled ? 'Disable Auto-Guard' : 'Enable Auto-Guard'}
                </button>
                <button
                  onClick={handleAiCheckNow}
                  disabled={aiChecking}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-accent hover:bg-accent-hover disabled:opacity-60 text-white text-xs font-bold"
                >
                  <Sparkles className={`w-3.5 h-3.5 ${aiChecking ? 'animate-spin' : ''}`} />
                  {aiChecking ? 'Checking…' : 'Check Now'}
                </button>
              </>
            )}
          </div>
        </div>
        <p className="text-[11px] text-txt-muted">
          Checks trade health and high-impact market-wide news every 30 min (ignores normal minor news). Stops &amp; closes ONLY when Gemini reports <strong className="text-txt-primary">STOP_CLOSE</strong> with confidence ≥ 80% and market-wide or sector scope.
        </p>
        {bot.ai_last_verdict && (
          <div className="rounded-xl bg-page border border-border p-3 space-y-1.5 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 flex-wrap">
                <span className={`font-bold px-2 py-0.5 rounded text-[10px] ${bot.ai_last_verdict.action === 'STOP_CLOSE' ? 'bg-loss/20 text-loss' : 'bg-profit/15 text-profit'}`}>
                  {bot.ai_last_verdict.action}
                </span>
                <span className="font-num text-[11px] text-txt-muted">
                  {bot.ai_last_verdict.confidence}% conf · scope: {bot.ai_last_verdict.impact_scope} · {bot.ai_last_verdict.key_signal}
                </span>
              </div>
              <span className="font-num text-[10px] text-txt-muted">
                {new Date(bot.ai_last_verdict.checked_at).toLocaleString('en-IN', {
                  day: '2-digit', month: 'short', year: 'numeric',
                  hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: true,
                })}
              </span>
            </div>
            <p className="text-xs text-txt-primary">{bot.ai_last_verdict.reason}</p>
            {bot.ai_last_verdict.web_sources && bot.ai_last_verdict.web_sources.length > 0 && (
              <div className="flex flex-wrap gap-1.5 pt-0.5">
                {bot.ai_last_verdict.web_sources.map((s, i) => (
                  <a key={i} href={s.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-card border border-border text-[10px] text-txt-muted hover:text-accent max-w-[200px] truncate">
                    <span className="truncate">{s.title}</span>
                    <ExternalLink className="w-2.5 h-2.5 shrink-0" />
                  </a>
                ))}
              </div>
            )}
          </div>
        )}
        {bot.ai_monitor_history && bot.ai_monitor_history.length > 1 && (
          <div className="space-y-1 max-h-36 overflow-y-auto pr-1">
            {bot.ai_monitor_history.slice().reverse().slice(1, 8).map((h, i) => (
              <div key={i} className="flex flex-wrap items-center justify-between gap-2 text-[11px] bg-page/60 rounded px-2.5 py-1.5 font-num">
                <span className={h.action === 'STOP_CLOSE' ? 'text-loss font-bold' : 'text-profit font-semibold'}>
                  {h.action} ({h.confidence}% · {h.impact_scope})
                </span>
                <span className="font-sans text-txt-muted truncate max-w-[420px]">{h.reason}</span>
                <span className="text-[10px] text-txt-muted">
                  {new Date(h.checked_at).toLocaleString('en-IN', {
                    day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', hour12: true,
                  })}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Final Trading Report (when stopped) */}
      {bot.final_report && (
        <div className="bg-card border border-accent/40 rounded-2xl p-5 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-base font-bold text-accent">Final Trading Report</h2>
            <span className="text-xs font-num text-txt-muted">
              Reason: {bot.final_report.reason} · Exit: ${fmtPrice(bot.final_report.exit_price, bot.tick_size)}
            </span>
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-3 text-xs font-num">
            <div className="bg-page border border-border rounded-lg p-3">
              <span className="font-sans text-txt-muted block">Long Realized</span>
              <span className={bot.final_report.long_realized_pnl >= 0 ? 'text-profit font-bold' : 'text-loss font-bold'}>
                {fmtUsd(bot.final_report.long_realized_pnl, true)}
              </span>
            </div>
            <div className="bg-page border border-border rounded-lg p-3">
              <span className="font-sans text-txt-muted block">Short Realized</span>
              <span className={bot.final_report.short_realized_pnl >= 0 ? 'text-profit font-bold' : 'text-loss font-bold'}>
                {fmtUsd(bot.final_report.short_realized_pnl, true)}
              </span>
            </div>
            <div className="bg-page border border-border rounded-lg p-3">
              <span className="font-sans text-txt-muted block">Trading Fees</span>
              <span className="text-loss">-{fmtUsd(bot.final_report.trading_fees)}</span>
            </div>
            <div className="bg-page border border-border rounded-lg p-3">
              <span className="font-sans text-txt-muted block">Funding Fees</span>
              <span className={bot.final_report.funding_fees > 0 ? 'text-loss' : 'text-profit'}>
                {fmtUsd(-bot.final_report.funding_fees, true)}
              </span>
            </div>
            <div className="bg-page border border-border rounded-lg p-3">
              <span className="font-sans text-txt-muted block">Slippage Cost</span>
              <span className="text-accent">-{fmtUsd(bot.final_report.slippage_cost)}</span>
            </div>
            <div className="bg-page border border-border rounded-lg p-3">
              <span className="font-sans text-txt-muted block">Net Profit</span>
              <span className={bot.final_report.net_pnl >= 0 ? 'text-profit font-extrabold' : 'text-loss font-extrabold'}>
                {fmtUsd(bot.final_report.net_pnl, true)}
              </span>
            </div>
            <div className="bg-page border border-border rounded-lg p-3">
              <span className="font-sans text-txt-muted block">Trades / Restarts</span>
              <span className="text-txt-primary font-bold">
                {bot.final_report.completed_trades} / {bot.final_report.restart_count}
              </span>
            </div>
          </div>
        </div>
      )}

      {/* DCA Bot Specific Card */}
      {bot.bot_type === 'futures_dca' && (
        <div className="bg-card border border-profit/30 rounded-2xl p-4 sm:p-5 grid grid-cols-2 sm:grid-cols-5 gap-3 text-xs font-num">
          <div>
            <span className="font-sans text-txt-muted block">Base / Safety Size</span>
            <strong className="text-txt-primary">{bot.base_order_size ?? 1} / {bot.safety_order_size ?? 1}</strong>
          </div>
          <div>
            <span className="font-sans text-txt-muted block">Safety Orders Filled</span>
            <strong className="text-accent">{bot.safety_orders_filled ?? 0} / {bot.max_safety_orders ?? 5}</strong>
          </div>
          <div>
            <span className="font-sans text-txt-muted block">Avg Entry Price</span>
            <strong className="text-txt-primary">{bot.entry_price > 0 ? `$${fmtPrice(bot.entry_price, bot.tick_size)}` : '—'}</strong>
          </div>
          <div>
            <span className="font-sans text-txt-muted block">Single TP Exit</span>
            <strong className="text-profit">{bot.dca_tp_price ? `$${fmtPrice(bot.dca_tp_price, bot.tick_size)}` : '—'}</strong>
          </div>
          <div>
            <span className="font-sans text-txt-muted block">Cycles Completed</span>
            <strong className="text-txt-primary">{bot.restart_count ?? 0} ({bot.repeat_cycles ? 'Auto-repeat' : 'Single'})</strong>
          </div>
        </div>
      )}

      {/* Dual-Side Independent Long & Short Cards */}
      {bot.direction === 'hedged' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <div className="bg-card border border-profit/30 rounded-2xl p-5 space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold text-profit uppercase tracking-wide">Long Position (BUY Leg)</h3>
              <span className="font-num text-xs text-txt-muted">Size: <strong className="text-txt-primary">{bot.long_size ?? 0}</strong></span>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs font-num">
              <div><span className="font-sans text-txt-muted block">Entry</span>{bot.long_entry_price ? `$${fmtPrice(bot.long_entry_price, bot.tick_size)}` : '—'}</div>
              <div><span className="font-sans text-txt-muted block">Liq. Price</span><span className="text-accent">{bot.long_liq_price ? `$${fmtPrice(bot.long_liq_price, bot.tick_size)}` : '—'}</span></div>
              <div><span className="font-sans text-txt-muted block">Realized P&amp;L</span><span className={(bot.long_realized_pnl ?? 0) >= 0 ? 'text-profit font-bold' : 'text-loss font-bold'}>{fmtUsd(bot.long_realized_pnl ?? 0, true)}</span></div>
              <div><span className="font-sans text-txt-muted block">Unrealized</span><span className={(bot.long_unrealized_pnl ?? 0) >= 0 ? 'text-profit font-bold' : 'text-loss font-bold'}>{fmtUsd(bot.long_unrealized_pnl ?? 0, true)}</span></div>
            </div>
          </div>

          <div className="bg-card border border-loss/30 rounded-2xl p-5 space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold text-loss uppercase tracking-wide">Short Position (SELL Leg)</h3>
              <span className="font-num text-xs text-txt-muted">Size: <strong className="text-txt-primary">{bot.short_size ?? 0}</strong></span>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs font-num">
              <div><span className="font-sans text-txt-muted block">Entry</span>{bot.short_entry_price ? `$${fmtPrice(bot.short_entry_price, bot.tick_size)}` : '—'}</div>
              <div><span className="font-sans text-txt-muted block">Liq. Price</span><span className="text-accent">{bot.short_liq_price ? `$${fmtPrice(bot.short_liq_price, bot.tick_size)}` : '—'}</span></div>
              <div><span className="font-sans text-txt-muted block">Realized P&amp;L</span><span className={(bot.short_realized_pnl ?? 0) >= 0 ? 'text-profit font-bold' : 'text-loss font-bold'}>{fmtUsd(bot.short_realized_pnl ?? 0, true)}</span></div>
              <div><span className="font-sans text-txt-muted block">Unrealized</span><span className={(bot.short_unrealized_pnl ?? 0) >= 0 ? 'text-profit font-bold' : 'text-loss font-bold'}>{fmtUsd(bot.short_unrealized_pnl ?? 0, true)}</span></div>
            </div>
          </div>
        </div>
      )}

      {/* Honest Net P&L & Costs Strip */}
      <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-6 gap-3">
        <div className="bg-card border border-border rounded-xl p-3.5 text-xs">
          <span className="text-txt-muted block">Full Range / Min Margin</span>
          <span className="font-num text-txt-primary font-semibold mt-0.5 block">
            {fmtUsd(bot.full_range_notional ?? 0)} / {fmtUsd(bot.min_required_margin ?? bot.allocated_margin)}
          </span>
        </div>
        <div className="bg-card border border-border rounded-xl p-3.5 text-xs">
          <span className="text-txt-muted block">Reserved / Used Margin</span>
          <span className="font-num text-txt-primary font-semibold mt-0.5 block">
            {fmtUsd(bot.reserved_margin ?? bot.actual_investment)} / {fmtUsd(bot.margin_used ?? 0)}
          </span>
        </div>
        <div className="bg-card border border-border rounded-xl p-3.5 text-xs">
          <span className="text-txt-muted block">Trading Fees</span>
          <span className="font-num text-loss font-semibold mt-0.5 block">
            -{fmtUsd(bot.trading_fees ?? 0)}
          </span>
        </div>
        <div className="bg-card border border-border rounded-xl p-3.5 text-xs">
          <span className="text-txt-muted block">Funding Fees</span>
          <span className={`font-num font-semibold mt-0.5 block ${(bot.funding_fees ?? 0) > 0 ? 'text-loss' : 'text-profit'}`}>
            {fmtUsd(-(bot.funding_fees ?? 0), true)}
          </span>
        </div>
        <div className="bg-card border border-border rounded-xl p-3.5 text-xs">
          <span className="text-txt-muted block">Slippage Cost</span>
          <span className="font-num text-accent font-semibold mt-0.5 block">
            -{fmtUsd(bot.total_slippage_cost ?? 0)}
          </span>
        </div>
        <div className="bg-card border border-border rounded-xl p-3.5 text-xs">
          <span className="text-txt-muted block">Trades / Restarts</span>
          <span className="font-num text-txt-primary font-semibold mt-0.5 block">
            {bot.fills_count} / {bot.restart_count ?? 0}
          </span>
        </div>
      </div>

      {/* Mode B Cycle Restart Reports */}
      {bot.cycle_reports && bot.cycle_reports.length > 0 && (
        <div className="bg-card border border-border rounded-2xl overflow-hidden">
          <div className="px-5 py-3 border-b border-border text-sm font-bold text-txt-primary">
            Mode B Restart Cycle History ({bot.cycle_reports.length})
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs font-num">
              <thead className="bg-[#131417] text-txt-muted uppercase text-[10px] font-sans">
                <tr>
                  <th className="py-2.5 px-4">Cycle</th>
                  <th className="py-2.5 px-3">Reason</th>
                  <th className="py-2.5 px-3 text-right">Exit Px</th>
                  <th className="py-2.5 px-3 text-right">Long P&amp;L</th>
                  <th className="py-2.5 px-3 text-right">Short P&amp;L</th>
                  <th className="py-2.5 px-3 text-right">Fees+Fund+Slip</th>
                  <th className="py-2.5 px-4 text-right">Net P&amp;L</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/60">
                {bot.cycle_reports.map((cr, i) => (
                  <tr key={i}>
                    <td className="py-2 px-4">#{cr.cycle ?? i + 1}</td>
                    <td className="py-2 px-3 font-sans text-txt-muted">{cr.reason}</td>
                    <td className="py-2 px-3 text-right">${fmtPrice(cr.exit_price, bot.tick_size)}</td>
                    <td className="py-2 px-3 text-right">{fmtUsd(cr.long_realized_pnl, true)}</td>
                    <td className="py-2 px-3 text-right">{fmtUsd(cr.short_realized_pnl, true)}</td>
                    <td className="py-2 px-3 text-right text-loss">-{fmtUsd(cr.trading_fees + cr.funding_fees + cr.slippage_cost)}</td>
                    <td className={`py-2 px-4 text-right font-bold ${cr.net_pnl >= 0 ? 'text-profit' : 'text-loss'}`}>{fmtUsd(cr.net_pnl, true)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Metrics Strip */}
      <div className="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-6 gap-3">
        <div className="bg-card border border-border rounded-xl p-4">
          <span className="text-[11px] text-txt-muted block">Grid Profit</span>
          <span className="font-num text-lg font-bold text-accent mt-0.5 block">
            {fmtUsd(bot.grid_profit, true)}
          </span>
        </div>
        <div className="bg-card border border-border rounded-xl p-4">
          <span className="text-[11px] text-txt-muted block">Total PnL</span>
          <span
            className={`font-num text-lg font-bold mt-0.5 block ${
              bot.total_pnl >= 0 ? 'text-profit' : 'text-loss'
            }`}
          >
            {fmtUsd(bot.total_pnl, true)}
          </span>
        </div>
        <div className="bg-card border border-border rounded-xl p-4">
          <span className="text-[11px] text-txt-muted block">Position Size</span>
          <span className="font-num text-lg font-bold text-txt-primary mt-0.5 block">
            {bot.position_size}
          </span>
        </div>
        <div className="bg-card border border-border rounded-xl p-4">
          <span className="text-[11px] text-txt-muted block">Entry Price</span>
          <span className="font-num text-lg font-bold text-txt-primary mt-0.5 block">
            {bot.entry_price > 0 ? `$${fmtPrice(bot.entry_price, bot.tick_size)}` : '—'}
          </span>
        </div>
        <div className="bg-card border border-border rounded-xl p-4">
          <span className="text-[11px] text-txt-muted block">Est. Liq. Price</span>
          <span className="font-num text-lg font-bold text-accent mt-0.5 block">
            {bot.liquidation_price ? `$${fmtPrice(bot.liquidation_price, bot.tick_size)}` : '—'}
          </span>
        </div>
        <div className="bg-card border border-border rounded-xl p-4">
          <span className="text-[11px] text-txt-muted block">Unrealized / Slippage</span>
          <span
            className={`font-num text-lg font-bold mt-0.5 block ${
              bot.unrealized_pnl >= 0 ? 'text-profit' : 'text-loss'
            }`}
          >
            {fmtUsd(bot.unrealized_pnl, true)}
          </span>
          <span className="font-num text-[10px] text-txt-muted">
            Slip: {fmtUsd(bot.total_slippage_cost ?? 0)}
          </span>
        </div>
      </div>

      {/* Chart with Grid Lines + Buy/Sell Markers */}
      <div className="bg-card border border-border rounded-2xl p-5 space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-bold text-txt-primary">Grid Levels & Executed Fills (Live)</h2>
          <span className="font-num text-xs text-txt-muted">
            Mark:{' '}
            <span className="text-profit font-semibold">
              ${fmtPrice(ticks[bot.symbol.toUpperCase()]?.mark_price || bot.mark_price, bot.tick_size)}
            </span>
          </span>
        </div>
        <ChartGridPreview
          candles={candles}
          gridLevels={levels}
          showGrids={true}
          markPrice={ticks[bot.symbol.toUpperCase()]?.mark_price || bot.mark_price}
          livePrice={ticks[bot.symbol.toUpperCase()]?.mark_price || bot.mark_price}
          resolution="15m"
          stopLoss={bot.stop_loss}
          takeProfit={bot.take_profit}
          markers={markers}
          height={360}
        />
      </div>

      {/* Orders & Fills Tabs */}
      <div className="bg-card border border-border rounded-2xl overflow-hidden">
        <div className="px-5 py-3.5 border-b border-border flex items-center gap-6">
          <button
            onClick={() => setTab('open')}
            className={`relative pb-2 pt-1 text-sm font-semibold ${
              tab === 'open' ? 'text-txt-primary' : 'text-txt-muted'
            }`}
          >
            Open Orders ({openOrders.length})
            {tab === 'open' && (
              <span className="absolute left-0 right-0 -bottom-[14px] h-[2px] bg-accent rounded-full" />
            )}
          </button>
          <button
            onClick={() => setTab('fills')}
            className={`relative pb-2 pt-1 text-sm font-semibold ${
              tab === 'fills' ? 'text-txt-primary' : 'text-txt-muted'
            }`}
          >
            Filled Orders ({fills.length})
            {tab === 'fills' && (
              <span className="absolute left-0 right-0 -bottom-[14px] h-[2px] bg-accent rounded-full" />
            )}
          </button>
        </div>

        {tab === 'open' ? (
          openOrders.length === 0 ? (
            <div className="py-12 text-center text-sm text-txt-muted">No open orders on this bot.</div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-[#131417] text-txt-muted uppercase text-[10px]">
                  <tr>
                    <th className="py-3 px-4">Client ID</th>
                    <th className="py-3 px-3">Level</th>
                    <th className="py-3 px-3">Side</th>
                    <th className="py-3 px-3 text-right">Price</th>
                    <th className="py-3 px-3 text-right">Size</th>
                    <th className="py-3 px-3">Flags</th>
                    <th className="py-3 px-4">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border/60 font-num">
                  {openOrders.map((o) => (
                    <tr key={o.client_order_id}>
                      <td className="py-2.5 px-4 text-txt-muted">{o.client_order_id}</td>
                      <td className="py-2.5 px-3">
                        #{o.level_index}
                        {o.leg && (
                          <span className={`ml-1.5 text-[10px] px-1 rounded font-bold ${o.leg === 'L' ? 'bg-profit/15 text-profit' : 'bg-loss/15 text-loss'}`}>
                            {o.leg}
                          </span>
                        )}
                      </td>
                      <td className={`py-2.5 px-3 uppercase font-bold ${o.side === 'buy' ? 'text-profit' : 'text-loss'}`}>
                        {o.side}
                      </td>
                      <td className="py-2.5 px-3 text-right">${fmtPrice(o.price, bot.tick_size)}</td>
                      <td className="py-2.5 px-3 text-right">
                        {o.filled_size}/{o.size}
                      </td>
                      <td className="py-2.5 px-3 font-sans text-[11px] text-txt-muted">
                        {[o.post_only ? 'post-only' : '', o.reduce_only ? 'reduce-only' : '']
                          .filter(Boolean)
                          .join(', ') || '—'}
                      </td>
                      <td className="py-2.5 px-4 uppercase text-txt-primary">{o.status}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        ) : fills.length === 0 ? (
          <div className="py-12 text-center text-sm text-txt-muted">No fills recorded yet.</div>
        ) : (
          <div className="space-y-2">
            <p className="px-4 pt-3 text-[11px] text-txt-muted">
              <strong className="text-profit">Grid Pair Profit</strong> matches each buy/sell pair directly (like Pionex — positive whenever spread beats fees).{' '}
              <strong className="text-txt-primary">Avg-Entry PnL</strong> compares against the average price of all open contracts, so one closing fill can look negative while the remaining contracts hold an equal unrealized gain.
            </p>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-[#131417] text-txt-muted uppercase text-[10px]">
                  <tr>
                    <th className="py-3 px-4">Time</th>
                    <th className="py-3 px-3">Side</th>
                    <th className="py-3 px-3 text-right">Fill Price</th>
                    <th className="py-3 px-3 text-right">Size</th>
                    <th className="py-3 px-3 text-right">Fee</th>
                    <th className="py-3 px-3 text-right">Slippage</th>
                    <th className="py-3 px-3 text-right">Grid Pair Profit</th>
                    <th className="py-3 px-4 text-right">Avg-Entry PnL</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border/60 font-num">
                  {fills.map((f) => {
                    const pairPnl = f.grid_profit_delta
                    return (
                      <tr key={f.id}>
                        <td className="py-2.5 px-4 text-txt-muted">
                          {new Date(f.timestamp).toLocaleString()}
                        </td>
                        <td className={`py-2.5 px-3 uppercase font-bold ${f.side === 'buy' ? 'text-profit' : 'text-loss'}`}>
                          {f.side}
                        </td>
                        <td className="py-2.5 px-3 text-right">${fmtPrice(f.price, bot.tick_size)}</td>
                        <td className="py-2.5 px-3 text-right">{f.size}</td>
                        <td className="py-2.5 px-3 text-right text-txt-muted">${(f.fee ?? 0).toFixed(4)}</td>
                        <td className="py-2.5 px-3 text-right text-accent">${(f.slippage_cost ?? 0).toFixed(4)}</td>
                        <td
                          className={`py-2.5 px-3 text-right font-bold ${
                            pairPnl == null
                              ? 'text-txt-muted'
                              : pairPnl > 0
                              ? 'text-profit'
                              : pairPnl < 0
                              ? 'text-loss'
                              : 'text-txt-muted'
                          }`}
                          title={f.paired_entry_price ? `Paired with $${fmtPrice(f.paired_entry_price, bot.tick_size)}` : 'Opening order (no closed pair yet)'}
                        >
                          {pairPnl == null ? 'Open' : `${pairPnl >= 0 ? '+' : '-'}$${Math.abs(pairPnl).toFixed(4)}`}
                        </td>
                        <td
                          className={`py-2.5 px-4 text-right font-semibold ${
                            f.realized_pnl > 0 ? 'text-profit' : f.realized_pnl < 0 ? 'text-loss' : 'text-txt-muted'
                          }`}
                        >
                          {fmtUsd(f.realized_pnl, true)}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>

      {/* Stop Modal */}
      {stopOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
          <div className="bg-card border border-border rounded-2xl max-w-md w-full p-6 space-y-4">
            <h3 className="text-base font-bold text-txt-primary">Stop {bot.symbol} bot?</h3>
            <p className="text-xs text-txt-muted">Cancels all open grid orders for this bot.</p>
            <label className="flex items-start gap-2.5 text-xs bg-page border border-border rounded-xl p-3 cursor-pointer">
              <input
                type="checkbox"
                checked={closePos}
                onChange={(e) => setClosePos(e.target.checked)}
                className="accent-loss mt-0.5"
              />
              <span>Also close current position ({bot.position_size} contracts)</span>
            </label>
            <div className="flex gap-2.5">
              <button
                onClick={() => setStopOpen(false)}
                className="flex-1 h-10 rounded-lg border border-border bg-input text-sm"
              >
                Cancel
              </button>
              <button
                onClick={handleStop}
                className="flex-1 h-10 rounded-lg bg-loss text-white text-sm font-bold"
              >
                Confirm Stop
              </button>
            </div>
          </div>
        </div>
      )}
    </main>
  )
}
