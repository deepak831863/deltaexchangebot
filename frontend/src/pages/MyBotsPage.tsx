import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { Layers, OctagonX, PlusCircle, Eye, Square, Activity, RefreshCw, BookmarkPlus, Wallet } from 'lucide-react'
import { apiRequest, fmtDuration, fmtPrice, fmtUsd } from '../api/client'
import type { BotSummary, CrossMarginPool, PortfolioSnapshot, WalletBreakdown } from '../types'

const BOT_TYPE_BADGE: Record<string, { label: string; cls: string }> = {
  futures_grid: { label: 'Futures Grid Bot', cls: 'bg-accent/15 text-accent border border-accent/25' },
  cross_margin_grid: { label: 'Cross Margin Grid', cls: 'bg-[#1D2430] text-[#7FB3F5] border border-[#7FB3F5]/30' },
  futures_dca: { label: 'Futures DCA Bot', cls: 'bg-profit/15 text-profit border border-profit/25' },
  futures_moon: { label: 'Futures Moon', cls: 'bg-[#241E30] text-[#B695F8] border border-[#B695F8]/30' },
  adaptive_infinity_grid: { label: 'Adaptive Infinity', cls: 'bg-cyan-500/15 text-cyan-400 border border-cyan-500/30' },
}
import { PortfolioChart } from '../components/PortfolioChart'
import { StrategyManagerModal } from '../components/StrategyManagerModal'
import { BulkRwaModal } from './BulkRwaModal'
import { useToast } from '../context/ToastContext'

type RangeKey = '1h' | '24h' | '7d' | 'all'

export function MyBotsPage() {
  const toast = useToast()
  const [tab, setTab] = useState<'running' | 'history'>('running')
  const [range, setRange] = useState<RangeKey>('all')
  const [bots, setBots] = useState<BotSummary[]>([])
  const [portfolio, setPortfolio] = useState<PortfolioSnapshot[]>([])
  const [wallet, setWallet] = useState<WalletBreakdown | null>(null)
  const [crossPool, setCrossPool] = useState<CrossMarginPool | null>(null)
  const [wsStatus, setWsStatus] = useState<string>('Live stream idle (no live bots)')
  const [rwaCount, setRwaCount] = useState<number>(0)
  const [loading, setLoading] = useState(true)
  const [bulkOpen, setBulkOpen] = useState(false)
  const [strategiesOpen, setStrategiesOpen] = useState(false)

  // Stop confirmation modal state
  const [stopTarget, setStopTarget] = useState<BotSummary | null>(null)
  const [closePosOnStop, setClosePosOnStop] = useState(true)
  const [stopping, setStopping] = useState(false)

  // Add margin modal state
  const [marginTarget, setMarginTarget] = useState<BotSummary | null>(null)
  const [marginAmount, setMarginAmount] = useState('50')
  const [addingMargin, setAddingMargin] = useState(false)

  // Emergency stop all confirmation
  const [stopAllOpen, setStopAllOpen] = useState(false)

  const loadData = useCallback(async () => {
    try {
      const [botsRes, portRes, walRes, poolRes] = await Promise.all([
        apiRequest<{ bots: BotSummary[]; ws_status?: string }>('/api/bots'),
        apiRequest<{ snapshots: PortfolioSnapshot[] }>(`/api/portfolio/pnl?range=${range}`),
        apiRequest<WalletBreakdown>('/api/bots/balance').catch(() => null),
        apiRequest<CrossMarginPool>('/api/bots/cross-margin-pool').catch(() => null),
      ])
      setBots(botsRes.bots || [])
      setWsStatus(botsRes.ws_status || 'Live stream idle (no live bots)')
      setPortfolio(portRes.snapshots || [])
      if (walRes) setWallet(walRes)
      if (poolRes) setCrossPool(poolRes)
    } catch {
      // keep existing state cleanly if endpoints not mounted yet
    } finally {
      setLoading(false)
    }
  }, [range])

  const handleAddWalletFunds = async () => {
    const val = window.prompt('Add funds to Paper Wallet (USDT/Rs). Any queued "waiting_funds" bots that now have enough FREE balance will auto-start immediately:', '10')
    if (!val) return
    const amt = parseFloat(val)
    if (!amt || amt <= 0) return
    try {
      const res = await apiRequest<WalletBreakdown & { activated_bots?: number }>('/api/bots/wallet/add', {
        method: 'POST',
        body: JSON.stringify({ amount: amt }),
      })
      toast.success(
        res.activated_bots
          ? `Added ${fmtUsd(amt)} — ${res.activated_bots} queued bot(s) auto-started!`
          : `Added ${fmtUsd(amt)} (Free: ${fmtUsd(res.free_balance)})`
      )
      loadData()
    } catch (err: any) {
      toast.error(err?.message || 'Failed to add wallet funds')
    }
  }

  useEffect(() => {
    loadData()
    apiRequest<{ counts: { rwa: number } }>('/api/markets?tab=rwa')
      .then((r) => setRwaCount(r.counts?.rwa || 0))
      .catch(() => {})
    const iv = setInterval(loadData, 5000)
    return () => clearInterval(iv)
  }, [loadData])

  const runningBots = bots.filter((b) =>
    ['running', 'opening_position', 'placing_grid', 'closing', 'waiting_trigger', 'waiting_funds', 'paused'].includes(b.status)
  )
  const historyBots = bots.filter((b) => ['stopped', 'error'].includes(b.status))
  const shown = tab === 'running' ? runningBots : historyBots

  const totalInvestment = bots.reduce((acc, b) => acc + (b.actual_investment || 0), 0)
  const totalPnl = bots.reduce((acc, b) => acc + (b.total_pnl || 0), 0)
  const totalGridProfit = bots.reduce((acc, b) => acc + (b.grid_profit || 0), 0)

  const handleStopConfirm = async () => {
    if (!stopTarget) return
    setStopping(true)
    try {
      const res = await apiRequest<{
        ok: boolean
        cancelled_count?: number
        remaining_orders?: number
        position_closed?: boolean
        remaining_position?: number | null
        errors?: string[]
      }>(`/api/bots/${stopTarget.id}/stop`, {
        method: 'POST',
        body: JSON.stringify({ close_position: closePosOnStop }),
      })
      if (res.ok === false || (res.remaining_orders ?? 0) > 0 || (closePosOnStop && res.position_closed === false)) {
        const errDetail = res.errors?.slice(0, 2).join('; ') || `Remaining orders: ${res.remaining_orders ?? 0}, position: ${res.remaining_position ?? 'unknown'}`
        toast.error(`Stopped ${stopTarget.symbol} with issues — ${errDetail}`)
      } else if (typeof res.cancelled_count === 'number') {
        toast.success(`Stopped ${stopTarget.symbol} — cancelled ${res.cancelled_count} order(s)${closePosOnStop ? ', position closed' : ''}`)
      } else {
        toast.success(`Stopped ${stopTarget.symbol} bot`)
      }
      setStopTarget(null)
      loadData()
    } catch (err: any) {
      toast.error(err?.message || 'Failed to stop bot')
    } finally {
      setStopping(false)
    }
  }

  const handleAddMargin = async () => {
    if (!marginTarget) return
    const amt = parseFloat(marginAmount)
    if (!amt || amt <= 0) {
      toast.error('Enter a positive margin amount')
      return
    }
    setAddingMargin(true)
    try {
      await apiRequest(`/api/bots/${marginTarget.id}/add-margin`, {
        method: 'POST',
        body: JSON.stringify({ amount: amt }),
      })
      toast.success(`Added ${fmtUsd(amt)} margin to ${marginTarget.symbol}`)
      setMarginTarget(null)
      loadData()
    } catch (err: any) {
      toast.error(err?.message || 'Failed to add margin')
    } finally {
      setAddingMargin(false)
    }
  }

  const handleStopAll = async () => {
    try {
      const res = await apiRequest<{
        ok: boolean
        stopped_count?: number
        remaining_orders?: number
        remaining_positions?: number
        errors?: string[]
      }>('/api/bots/stop-all', {
        method: 'POST',
        body: JSON.stringify({ close_position: true }),
      })
      if (res.ok === false || (res.remaining_orders ?? 0) > 0 || (res.remaining_positions ?? 0) > 0) {
        toast.error(`Stop All finished with warnings — ${res.errors?.[0] || `${res.remaining_orders ?? 0} orders / ${res.remaining_positions ?? 0} pos open`}`)
      } else {
        toast.success(`Emergency Stop All halted ${res.stopped_count ?? 0} bot(s)`)
      }
      setStopAllOpen(false)
      loadData()
    } catch (err: any) {
      toast.error(err?.message || 'Stop all failed')
    }
  }

  const hasLiveBots = runningBots.some((b) => b.mode === 'live')

  return (
    <main className="max-w-[1440px] mx-auto px-4 sm:px-6 pt-8 pb-4 w-full space-y-6">
      {/* Header row */}
      <div className="flex flex-col lg:flex-row lg:items-end justify-between gap-5">
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-3xl sm:text-4xl font-extrabold tracking-tight text-txt-primary">
              My Bots
            </h1>
            <span
              className={`inline-flex items-center gap-2 px-3 py-1 rounded-full border text-xs font-semibold ${
                hasLiveBots
                  ? 'bg-profit/15 text-profit border-profit/30'
                  : 'bg-[#1D1E22] text-txt-muted border-border'
              }`}
            >
              <Activity className="w-3.5 h-3.5" />
              <span>{hasLiveBots ? wsStatus : 'Live stream idle (no live bots)'}</span>
            </span>
          </div>
          <p className="text-sm text-txt-muted">
            Monitor active perpetual grid bots, cumulative grid profit, and full execution history.
          </p>
        </div>

        {/* Right Totals + Actions */}
        <div className="flex flex-col sm:flex-row sm:items-center gap-3 flex-wrap">
          {wallet && (
            <div className="flex items-center gap-4 bg-card border border-border rounded-xl px-4 py-2.5 text-xs">
              <div>
                <span className="text-[10px] uppercase text-txt-muted block">Total Wallet</span>
                <span className="font-num font-bold text-txt-primary">{fmtUsd(wallet.total_balance)}</span>
              </div>
              <div className="h-7 w-px bg-border" />
              <div>
                <span className="text-[10px] uppercase text-txt-muted block">Locked</span>
                <span className="font-num font-bold text-loss">{fmtUsd(wallet.locked_balance)}</span>
              </div>
              <div className="h-7 w-px bg-border" />
              <div>
                <span className="text-[10px] uppercase text-txt-muted block">Free</span>
                <span className="font-num font-bold text-profit">{fmtUsd(wallet.free_balance)}</span>
              </div>
              {wallet.mode === 'paper' && (
                <button
                  onClick={handleAddWalletFunds}
                  className="ml-1 inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-profit/15 hover:bg-profit/25 border border-profit/35 text-profit font-semibold text-[11px] whitespace-nowrap"
                  title="Add funds to Paper Wallet"
                >
                  <Wallet className="w-3.5 h-3.5" />
                  <span>+ Funds</span>
                </button>
              )}
            </div>
          )}

          <div className="flex items-center gap-6 bg-card border border-border rounded-xl px-5 py-3">
            <div>
              <span className="text-[11px] uppercase tracking-wider text-txt-muted block">
                Total Investment
              </span>
              <span className="font-num text-xl font-bold text-txt-primary">
                {fmtUsd(totalInvestment)}
              </span>
            </div>
            <div className="h-8 w-px bg-border" />
            <div>
              <span className="text-[11px] uppercase tracking-wider text-txt-muted block">
                Total PnL
              </span>
              <span
                className={`font-num text-xl font-bold ${
                  totalPnl > 0 ? 'text-profit' : totalPnl < 0 ? 'text-loss' : 'text-txt-primary'
                }`}
              >
                {fmtUsd(totalPnl, true)}
              </span>
            </div>
          </div>

          <div className="flex items-center gap-2 flex-wrap">
            <button
              onClick={() => setStrategiesOpen(true)}
              className="inline-flex items-center gap-2 px-3.5 py-2.5 rounded-lg bg-card hover:bg-[#1E1F24] border border-border text-txt-primary font-semibold text-xs sm:text-sm transition-colors whitespace-nowrap"
            >
              <BookmarkPlus className="w-4 h-4 text-accent" />
              <span>Strategies</span>
            </button>
            <button
              onClick={() => setBulkOpen(true)}
              className="inline-flex items-center gap-2 px-4 py-2.5 rounded-lg bg-accent hover:bg-accent-hover text-white font-semibold text-xs sm:text-sm transition-colors whitespace-nowrap"
            >
              <Layers className="w-4 h-4" />
              <span>Bulk create on RWA markets</span>
            </button>
            {runningBots.length > 0 && (
              <button
                onClick={() => setStopAllOpen(true)}
                className="inline-flex items-center gap-1.5 px-3.5 py-2.5 rounded-lg bg-loss/15 hover:bg-loss/25 border border-loss/40 text-loss font-semibold text-xs sm:text-sm transition-colors whitespace-nowrap"
                title="Emergency stop all running bots"
              >
                <OctagonX className="w-4 h-4" />
                <span>Stop all</span>
              </button>
            )}
          </div>
        </div>
      </div>

      {/* Cross Margin Shared Pool Card */}
      {crossPool && crossPool.active_count > 0 && (
        <div className="bg-card border border-[#7FB3F5]/30 rounded-2xl p-4 sm:p-5 flex flex-col md:flex-row md:items-center justify-between gap-4">
          <div>
            <h2 className="text-sm font-bold text-[#7FB3F5]">Cross Margin Shared Pool ({crossPool.active_count} active grids)</h2>
            <p className="text-xs text-txt-muted mt-0.5">
              {crossPool.long_count} Long · {crossPool.short_count} Short · {crossPool.neutral_count} Neutral — unrealized gains buffer opposing losses in one shared pool.
            </p>
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-4 text-xs font-num">
            <div><span className="font-sans text-txt-muted block">Pool Margin</span><strong>{fmtUsd(crossPool.pool_total)}</strong></div>
            <div><span className="font-sans text-txt-muted block">Long uPnL</span><strong className={crossPool.long_upnl >= 0 ? 'text-profit' : 'text-loss'}>{fmtUsd(crossPool.long_upnl, true)}</strong></div>
            <div><span className="font-sans text-txt-muted block">Short uPnL</span><strong className={crossPool.short_upnl >= 0 ? 'text-profit' : 'text-loss'}>{fmtUsd(crossPool.short_upnl, true)}</strong></div>
            <div><span className="font-sans text-txt-muted block">Effective Equity</span><strong className="text-txt-primary">{fmtUsd(crossPool.effective_equity)} ({crossPool.buffer_pct.toFixed(1)}%)</strong></div>
          </div>
        </div>
      )}

      {/* Portfolio Profit Chart Card */}
      <div className="bg-card border border-border rounded-2xl p-5 space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-bold text-txt-primary">Portfolio profit (all bots)</h2>
            <div className="flex items-center gap-4 text-xs text-txt-muted mt-1">
              <span className="inline-flex items-center gap-1.5">
                <span className="w-3 h-0.5 bg-accent inline-block rounded" />
                Grid profit: <span className="font-num text-txt-primary">{fmtUsd(totalGridProfit, true)}</span>
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span
                  className={`w-3 h-2 inline-block rounded-sm ${
                    totalPnl >= 0 ? 'bg-profit/60' : 'bg-loss/60'
                  }`}
                />
                Total PnL: <span className={`font-num ${totalPnl >= 0 ? 'text-profit' : 'text-loss'}`}>{fmtUsd(totalPnl, true)}</span>
              </span>
            </div>
          </div>

          <div className="inline-flex items-center bg-page border border-border rounded-lg p-1 self-start sm:self-auto">
            {(['1h', '24h', '7d', 'all'] as RangeKey[]).map((k) => (
              <button
                key={k}
                onClick={() => setRange(k)}
                className={`px-3 py-1 rounded-md text-xs font-semibold uppercase transition-colors ${
                  range === k
                    ? 'bg-[#25262B] text-txt-primary'
                    : 'text-txt-muted hover:text-txt-primary'
                }`}
              >
                {k === 'all' ? 'All' : k.toUpperCase()}
              </button>
            ))}
          </div>
        </div>

        <PortfolioChart data={portfolio} height={240} />
      </div>

      {/* Bots List Card */}
      <div className="bg-card border border-border rounded-2xl overflow-hidden">
        <div className="px-5 py-3.5 border-b border-border flex items-center justify-between gap-4">
          <div className="flex items-center gap-4">
            <button
              onClick={() => setTab('running')}
              className={`relative pb-2 pt-1 text-sm font-semibold transition-colors ${
                tab === 'running' ? 'text-txt-primary' : 'text-txt-muted hover:text-txt-primary'
              }`}
            >
              Running Bots
              <span className="ml-1.5 font-num text-[11px] px-1.5 py-0.5 rounded bg-[#212226] text-txt-muted">
                {runningBots.length}
              </span>
              {tab === 'running' && (
                <span className="absolute left-0 right-0 -bottom-[14px] h-[2px] bg-accent rounded-full" />
              )}
            </button>
            <button
              onClick={() => setTab('history')}
              className={`relative pb-2 pt-1 text-sm font-semibold transition-colors ${
                tab === 'history' ? 'text-txt-primary' : 'text-txt-muted hover:text-txt-primary'
              }`}
            >
              History
              <span className="ml-1.5 font-num text-[11px] px-1.5 py-0.5 rounded bg-[#212226] text-txt-muted">
                {historyBots.length}
              </span>
              {tab === 'history' && (
                <span className="absolute left-0 right-0 -bottom-[14px] h-[2px] bg-accent rounded-full" />
              )}
            </button>
          </div>

          <button
            onClick={loadData}
            className="text-txt-muted hover:text-txt-primary p-1.5 rounded-lg hover:bg-[#25262B]"
            title="Refresh bots"
          >
            <RefreshCw className="w-4 h-4" />
          </button>
        </div>

        {loading ? (
          <div className="p-6 space-y-3">
            <div className="h-20 rounded-xl bg-[#1E1F24] animate-pulse" />
            <div className="h-20 rounded-xl bg-[#1E1F24] animate-pulse" />
          </div>
        ) : shown.length === 0 ? (
          <div className="py-16 px-4 text-center">
            <p className="text-base font-semibold text-txt-primary">
              {tab === 'running' ? 'No running grid bots' : 'No stopped bots in history'}
            </p>
            <p className="text-sm text-txt-muted mt-1">
              {tab === 'running'
                ? 'Head to Markets to configure a new perpetual grid bot.'
                : 'Stopped or completed bots remain recorded here permanently.'}
            </p>
            {tab === 'running' && (
              <Link
                to="/"
                className="inline-flex items-center gap-2 mt-4 px-4 py-2 rounded-lg bg-accent hover:bg-accent-hover text-white font-semibold text-sm"
              >
                Browse Markets
              </Link>
            )}
          </div>
        ) : (
          <div className="divide-y divide-border/70">
            {shown.map((b) => {
              const pnlColor = b.total_pnl > 0 ? 'text-profit' : b.total_pnl < 0 ? 'text-loss' : 'text-txt-primary'
              const isRunning = ['running', 'waiting_trigger', 'waiting_funds', 'paused'].includes(b.status)
              return (
                <div
                  key={b.id}
                  className="p-5 hover:bg-[#1A1B1F] transition-colors flex flex-col xl:flex-row xl:items-center justify-between gap-4"
                >
                  <div className="space-y-2 min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-num text-base font-bold text-txt-primary">{b.symbol}</span>
                      {(() => {
                        const meta = BOT_TYPE_BADGE[b.bot_type || 'futures_grid'] || BOT_TYPE_BADGE.futures_grid
                        return (
                          <span className={`text-[10px] font-bold px-2 py-0.5 rounded ${meta.cls}`}>
                            {meta.label}
                          </span>
                        )
                      })()}
                      <span
                        className={`text-[10px] uppercase font-bold px-2 py-0.5 rounded ${
                          b.direction === 'long'
                            ? 'bg-profit/15 text-profit'
                            : b.direction === 'short'
                            ? 'bg-loss/15 text-loss'
                            : b.direction === 'hedged'
                            ? 'bg-[#1D2430] text-[#7FB3F5] border border-[#7FB3F5]/30'
                            : 'bg-accent/15 text-accent'
                        }`}
                      >
                        {b.direction === 'hedged' ? `Hedged L+S · ${(b.bot_mode || 'mode_c').replace('_', ' ')}` : b.direction}
                      </span>
                      <span className="font-num text-[11px] px-2 py-0.5 rounded bg-[#232429] text-txt-primary">
                        {b.leverage}x
                      </span>
                      <span
                        className={`text-[10px] uppercase font-semibold px-2 py-0.5 rounded border ${
                          b.mode === 'paper'
                            ? 'border-accent/30 bg-accent/10 text-accent'
                            : b.testnet
                            ? 'border-profit/30 bg-profit/10 text-profit'
                            : 'border-loss/30 bg-loss/10 text-loss'
                        }`}
                      >
                        {b.mode === 'paper' ? 'Paper' : b.testnet ? 'Testnet' : 'Live'}
                      </span>
                      <span
                        className={`text-[10px] uppercase font-semibold px-2 py-0.5 rounded ${
                          b.status === 'running'
                            ? 'bg-profit/15 text-profit'
                            : b.status === 'waiting_trigger' || b.status === 'waiting_funds'
                            ? 'bg-accent/15 text-accent border border-accent/30'
                            : b.status === 'error'
                            ? 'bg-loss/15 text-loss'
                            : 'bg-[#25262B] text-txt-muted'
                        }`}
                      >
                        {b.status.replace('_', ' ')}
                      </span>
                    </div>
                    {b.status === 'waiting_funds' && b.status_reason && (
                      <p className="text-[11px] text-accent font-medium">{b.status_reason}</p>
                    )}

                    <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-xs">
                      <div>
                        <span className="text-txt-muted block">Range</span>
                        <span className="font-num text-txt-primary">
                          {fmtPrice(b.lower_price, b.tick_size)} – {fmtPrice(b.upper_price, b.tick_size)}
                        </span>
                      </div>
                      <div>
                        <span className="text-txt-muted block">Grids</span>
                        <span className="font-num text-txt-primary">{b.grid_count}</span>
                      </div>
                      <div>
                        <span className="text-txt-muted block">Investment</span>
                        <span className="font-num text-txt-primary">{fmtUsd(b.actual_investment)}</span>
                      </div>
                      <div>
                        <span className="text-txt-muted block">Running Time</span>
                        <span className="font-num text-txt-primary">
                          {fmtDuration(b.started_at, b.stopped_at)}
                        </span>
                      </div>
                      <div>
                        <span className="text-txt-muted block">Grid Profit</span>
                        <span className="font-num text-accent">{fmtUsd(b.grid_profit, true)}</span>
                      </div>
                      <div>
                        <span className="text-txt-muted block">Total PnL</span>
                        <span className={`font-num font-bold ${pnlColor}`}>
                          {fmtUsd(b.total_pnl, true)}
                        </span>
                      </div>
                    </div>
                  </div>

                  {/* Actions */}
                  <div className="flex flex-wrap items-center gap-2 shrink-0">
                    <Link
                      to={`/bots/${b.id}`}
                      className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg bg-[#232429] hover:bg-[#2C2E34] border border-border text-xs font-semibold text-txt-primary"
                    >
                      <Eye className="w-3.5 h-3.5" />
                      <span>Details</span>
                    </Link>
                    {isRunning && (
                      <>
                        <button
                          onClick={() => {
                            setMarginTarget(b)
                            setMarginAmount('50')
                          }}
                          className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg bg-[#232429] hover:bg-[#2C2E34] border border-border text-xs font-semibold text-txt-primary"
                        >
                          <PlusCircle className="w-3.5 h-3.5 text-profit" />
                          <span>Add margin</span>
                        </button>
                        <button
                          onClick={() => {
                            setStopTarget(b)
                            setClosePosOnStop(true)
                          }}
                          className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg bg-loss/15 hover:bg-loss/25 border border-loss/35 text-xs font-semibold text-loss"
                        >
                          <Square className="w-3 h-3 fill-loss" />
                          <span>Stop</span>
                        </button>
                      </>
                    )}
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </div>

      {/* Bulk RWA Modal */}
      {bulkOpen && (
        <BulkRwaModal
          open={bulkOpen}
          onClose={() => setBulkOpen(false)}
          rwaCount={rwaCount}
          onCreated={loadData}
        />
      )}

      {/* Strategy Manager Modal */}
      <StrategyManagerModal
        open={strategiesOpen}
        onClose={() => setStrategiesOpen(false)}
      />

      {/* Stop Bot Modal */}
      {stopTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
          <div className="bg-card border border-border rounded-2xl max-w-md w-full p-6 space-y-4">
            <h3 className="text-base font-bold text-txt-primary">
              Stop {stopTarget.symbol} bot?
            </h3>
            <p className="text-xs text-txt-muted">
              All open grid orders for this bot will be cancelled immediately.
            </p>
            <label className="flex items-start gap-2.5 text-xs text-txt-primary bg-page border border-border rounded-xl p-3 cursor-pointer">
              <input
                type="checkbox"
                checked={closePosOnStop}
                onChange={(e) => setClosePosOnStop(e.target.checked)}
                className="accent-loss mt-0.5"
              />
              <span>
                Also close current position ({stopTarget.position_size} contracts, est. unrealized PnL{' '}
                <span className={stopTarget.unrealized_pnl >= 0 ? 'text-profit' : 'text-loss'}>
                  {fmtUsd(stopTarget.unrealized_pnl, true)}
                </span>
                )
              </span>
            </label>
            <div className="flex gap-2.5">
              <button
                onClick={() => setStopTarget(null)}
                className="flex-1 h-10 rounded-lg border border-border bg-input text-sm font-medium"
              >
                Cancel
              </button>
              <button
                onClick={handleStopConfirm}
                disabled={stopping}
                className="flex-1 h-10 rounded-lg bg-loss hover:opacity-90 text-white text-sm font-bold"
              >
                {stopping ? 'Stopping…' : 'Confirm Stop'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Add Margin Modal */}
      {marginTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
          <div className="bg-card border border-border rounded-2xl max-w-sm w-full p-6 space-y-4">
            <h3 className="text-base font-bold text-txt-primary">
              Add Margin — {marginTarget.symbol}
            </h3>
            <div>
              <label className="block text-xs text-txt-muted mb-1.5">Amount (USDT)</label>
              <input
                type="number"
                min="1"
                step="any"
                value={marginAmount}
                onChange={(e) => setMarginAmount(e.target.value)}
                className="w-full h-10 px-3 rounded-lg bg-input border border-border font-num text-sm text-txt-primary"
              />
            </div>
            <div className="flex gap-2.5">
              <button
                onClick={() => setMarginTarget(null)}
                className="flex-1 h-10 rounded-lg border border-border bg-input text-sm font-medium"
              >
                Cancel
              </button>
              <button
                onClick={handleAddMargin}
                disabled={addingMargin}
                className="flex-1 h-10 rounded-lg bg-accent hover:bg-accent-hover text-white text-sm font-bold"
              >
                {addingMargin ? 'Adding…' : 'Add Margin'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Emergency Stop All Modal */}
      {stopAllOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
          <div className="bg-card border border-loss/40 rounded-2xl max-w-md w-full p-6 space-y-4">
            <h3 className="text-base font-bold text-loss flex items-center gap-2">
              <OctagonX className="w-5 h-5" />
              Emergency Stop All Bots
            </h3>
            <p className="text-xs text-txt-muted">
              This will immediately cancel all open orders across all {runningBots.length} running bots and close any open positions.
            </p>
            <div className="flex gap-2.5">
              <button
                onClick={() => setStopAllOpen(false)}
                className="flex-1 h-10 rounded-lg border border-border bg-input text-sm font-medium"
              >
                Cancel
              </button>
              <button
                onClick={handleStopAll}
                className="flex-1 h-10 rounded-lg bg-loss hover:opacity-90 text-white text-sm font-bold"
              >
                Stop All Now
              </button>
            </div>
          </div>
        </div>
      )}
    </main>
  )
}
