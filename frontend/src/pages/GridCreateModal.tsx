import { useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Sparkles, AlertTriangle, CheckCircle2, Info, ShieldAlert, BookmarkPlus, Plus } from 'lucide-react'
import { Modal } from '../components/Modal'
import { ChartGridPreview } from '../components/ChartGridPreview'
import { StrategyManagerModal } from '../components/StrategyManagerModal'
import { apiRequest, fmtPct, fmtPrice, fmtUsd } from '../api/client'
import type { Candle, Market, Preset, WalletBreakdown } from '../types'
import { useToast } from '../context/ToastContext'
import { useSettings } from '../context/SettingsContext'

interface GridCreateModalProps {
  market: Market
  onClose: () => void
}

function snapToTick(val: number, tickSize: number): number {
  if (!tickSize || tickSize <= 0) return Number(val.toFixed(4))
  const decimals = (tickSize.toFixed(10).replace(/0+$/, '').split('.')[1] || '').length
  return Number((Math.round(val / tickSize) * tickSize).toFixed(decimals))
}

function computeLevels(
  low: number,
  high: number,
  grids: number,
  tickSize: number,
  spacingType: 'arithmetic' | 'geometric' = 'arithmetic'
): number[] {
  if (low <= 0 || high <= low || grids < 2 || grids > 1000) return []
  const out: number[] = []
  if (spacingType === 'geometric') {
    const ratio = Math.pow(high / low, 1 / grids)
    for (let i = 0; i <= grids; i++) {
      out.push(snapToTick(low * Math.pow(ratio, i), tickSize))
    }
    return out
  }
  const step = (high - low) / grids
  for (let i = 0; i <= grids; i++) {
    out.push(snapToTick(low + i * step, tickSize))
  }
  return out
}

export function GridCreateModal({ market, onClose }: GridCreateModalProps) {
  const toast = useToast()
  const navigate = useNavigate()
  const { settings, badgeLabel } = useSettings()

  const [modeTab, setModeTab] = useState<'copy' | 'customize'>('customize')
  const [direction, setDirection] = useState<'long' | 'short' | 'neutral' | 'hedged'>('long')
  const [spacingType, setSpacingType] = useState<'arithmetic' | 'geometric'>('arithmetic')
  const [botMode, setBotMode] = useState<'mode_a' | 'mode_b' | 'mode_c'>('mode_a')
  const [maxLossUsd, setMaxLossUsd] = useState('')
  const [queueIfInsufficient, setQueueIfInsufficient] = useState(false)
  const [lowerPrice, setLowerPrice] = useState(() =>
    String(snapToTick(market.mark_price * 0.95, market.tick_size))
  )
  const [upperPrice, setUpperPrice] = useState(() =>
    String(snapToTick(market.mark_price * 1.05, market.tick_size))
  )
  const [gridCount, setGridCount] = useState('12')
  const [contractsPerGrid, setContractsPerGrid] = useState('1')
  const [investment, setInvestment] = useState('250')
  const [leverage, setLeverage] = useState(Math.min(2, market.max_leverage))
  const [marginMode, setMarginMode] = useState<'isolated' | 'cross'>('isolated')
  const [autoReserve, setAutoReserve] = useState(true)
  const [openInitialPosition, setOpenInitialPosition] = useState(false)
  const [previewGrids, setPreviewGrids] = useState(true)
  const [triggerPrice, setTriggerPrice] = useState('')
  const [stopLoss, setStopLoss] = useState('')
  const [takeProfit, setTakeProfit] = useState('')
  const [slippagePct, setSlippagePct] = useState(() =>
    String(settings?.default_slippage_pct ?? 0.05)
  )
  const [strategyModalOpen, setStrategyModalOpen] = useState(false)
  const [strategyDraft, setStrategyDraft] = useState<Partial<Preset> | null>(null)

  const [candles, setCandles] = useState<Candle[]>([])
  const [resolution, setResolution] = useState<'1m' | '5m' | '15m' | '1h' | '4h' | '1d'>('1h')
  const [presets, setPresets] = useState<Preset[]>([])
  const [wallet, setWallet] = useState<WalletBreakdown>({
    mode: 'paper',
    total_balance: 10000,
    locked_balance: 0,
    free_balance: 10000,
    available: 10000,
    active_bots: [],
  })
  const availableBalance = wallet.free_balance
  const [smartLoading, setSmartLoading] = useState(false)
  const [smartNote, setSmartNote] = useState('')
  const [confirmOpen, setConfirmOpen] = useState(false)
  const [submitting, setSubmitting] = useState(false)

  useEffect(() => {
    const hours = resolution === '1m' ? 6 : resolution === '5m' ? 24 : resolution === '15m' ? 48 : resolution === '4h' ? 336 : resolution === '1d' ? 1440 : 168
    const fetchCandles = () =>
      apiRequest<{ candles: Candle[] }>(
        `/api/markets/${encodeURIComponent(market.symbol)}/candles?resolution=${resolution}&hours=${hours}`
      )
        .then((r) => setCandles(r.candles || []))
        .catch(() => {})
    fetchCandles()
    const iv = setInterval(fetchCandles, 60000)
    return () => clearInterval(iv)
  }, [market.symbol, resolution])

  useEffect(() => {
    apiRequest<{ presets: Preset[] }>('/api/presets')
      .then((r) => setPresets(r.presets || []))
      .catch(() => {
        // Fallback built-in preset display during Phase 1
        setPresets([
          {
            id: 'preset-slvonusd-long',
            name: 'SLVON Silver Long Grid',
            description: 'Long perpetual grid across 49–55 with 0.50 step size, 1 contract per grid, 2x isolated leverage.',
            symbol: 'SLVONUSD',
            direction: 'long',
            lower_price: 49,
            upper_price: 55,
            step_size: 0.5,
            grid_count: 12,
            contracts_per_grid: 1,
            leverage: 2,
            margin_mode: 'isolated',
            open_initial_position: false,
            is_builtin: true,
          },
        ])
      })

    apiRequest<WalletBreakdown>('/api/bots/balance')
      .then((r) => {
        if (r && typeof r.free_balance === 'number') {
          setWallet(r)
        } else {
          setWallet((prev) => ({ ...prev, total_balance: r.available, free_balance: r.available, available: r.available }))
        }
      })
      .catch(() => {
        if (settings?.paper_balance !== undefined) {
          setWallet((prev) => ({
            ...prev,
            total_balance: settings.paper_balance!,
            free_balance: settings.paper_balance!,
            available: settings.paper_balance!,
          }))
        }
      })
  }, [market.symbol, settings?.paper_balance])

  const numLow = parseFloat(lowerPrice) || 0
  const numHigh = parseFloat(upperPrice) || 0
  const numGrids = Math.min(1000, Math.max(0, parseInt(gridCount, 10) || 0))
  const numContracts = Math.max(1, parseInt(contractsPerGrid, 10) || 1)
  const numInvest = parseFloat(investment) || 0
  const numTrigger = triggerPrice ? parseFloat(triggerPrice) : null
  const numSL = stopLoss ? parseFloat(stopLoss) : null
  const numTP = takeProfit ? parseFloat(takeProfit) : null
  const numSlippage = Math.max(0, Math.min(5, parseFloat(slippagePct) || 0))

  const levels = useMemo(
    () => computeLevels(numLow, numHigh, numGrids, market.tick_size, spacingType),
    [numLow, numHigh, numGrids, market.tick_size, spacingType]
  )

  const calc = useMemo(() => {
    const validRange = numLow > 0 && numHigh > numLow && numGrids >= 2 && numGrids <= 1000
    const step = validRange ? (numHigh - numLow) / numGrids : 0
    const mid = validRange ? (numLow + numHigh) / 2 : market.mark_price
    const profitGrossPct = mid > 0 ? (step / mid) * 100 : 0
    const feeRoundTripPct = 2 * market.maker_fee * 100
    const profitNetPct = profitGrossPct - feeRoundTripPct

    const cv = market.contract_value || 1
    const sideMult = direction === 'hedged' ? 2 : 1
    const singleSideNotional = levels.reduce((acc, p) => acc + p * numContracts * cv, 0)
    const fullRangeNotional = singleSideNotional * sideMult
    const minRequiredMargin = leverage > 0 ? fullRangeNotional / leverage : fullRangeNotional
    const singleOrderNotional = mid * numContracts * cv
    const reserveMargin = autoReserve ? minRequiredMargin * 0.1 : 0
    const recommendedMinInvest = minRequiredMargin + reserveMargin

    const actualInvestment = Math.max(numInvest, minRequiredMargin)
    const extraMargin = Math.max(0, numInvest - minRequiredMargin)
    const positionValue = numInvest * leverage
    const requiredTotal = Math.max(minRequiredMargin, numInvest)
    const insufficientFunds = requiredTotal > availableBalance
    const shortfall = Math.max(0, requiredTotal - availableBalance)

    let liqPrice: number | null = null
    if (market.mark_price > 0 && leverage >= 1) {
      const maint = (market.maintenance_margin || 0.5) / 100
      if (direction === 'short') {
        liqPrice = market.mark_price * (1 + 1 / leverage - maint)
      } else {
        liqPrice = Math.max(0, market.mark_price * (1 - 1 / leverage + maint))
      }
    }

    const outOfRange =
      validRange &&
      market.mark_price > 0 &&
      (market.mark_price < numLow || market.mark_price > numHigh)

    const blockers: string[] = []
    if (!validRange) blockers.push('Price range must be valid (low < high) with 2–1000 grids.')
    if (numContracts < (market.min_size || 1)) {
      blockers.push(`Contracts per grid must be at least ${market.min_size || 1}.`)
    }
    if (numInvest <= 0) blockers.push('Enter an investment amount greater than $0.')
    if (numInvest < minRequiredMargin) {
      blockers.push(
        `Investment (${fmtUsd(numInvest)}) is below minimum required margin (${fmtUsd(minRequiredMargin)}) for ${direction === 'hedged' ? 'both Long+Short legs across ' : ''}${numGrids} grids × ${numContracts} contract(s).`
      )
    }
    if (insufficientFunds && !queueIfInsufficient) {
      blockers.push(
        `Insufficient FREE balance (${fmtUsd(availableBalance)} free of ${fmtUsd(wallet.total_balance)} total; ${fmtUsd(wallet.locked_balance)} locked by other bots). Need +${fmtUsd(shortfall)} more — or enable "Queue & Wait for Funds".`
      )
    }

    return {
      step,
      profitGrossPct,
      profitNetPct,
      feeRoundTripPct,
      fullRangeNotional,
      singleOrderNotional,
      minRequiredMargin,
      recommendedMinInvest,
      actualInvestment,
      extraMargin,
      positionValue,
      shortfall,
      insufficientFunds,
      liqPrice,
      outOfRange,
      blockers,
      canCreate: blockers.length === 0,
    }
  }, [
    numLow,
    numHigh,
    numGrids,
    numContracts,
    numInvest,
    leverage,
    autoReserve,
    direction,
    levels,
    market,
    availableBalance,
    wallet.total_balance,
    wallet.locked_balance,
    queueIfInsufficient,
  ])

  const handleSmartParams = async () => {
    setSmartLoading(true)
    setSmartNote('')
    try {
      const res = await apiRequest<{
        lower_price: number
        upper_price: number
        recommended_grids: number
        source: string
        band_pct: number
      }>(`/api/markets/${encodeURIComponent(market.symbol)}/smart-params`)
      setLowerPrice(String(res.lower_price))
      setUpperPrice(String(res.upper_price))
      setGridCount(String(res.recommended_grids))
      setSmartNote(
        res.source === 'atr_14'
          ? `ATR-14 range applied (±${res.band_pct}%)`
          : `Fallback ±5% range applied (insufficient candles)`
      )
      toast.success('Smart parameters applied')
    } catch (err: any) {
      setLowerPrice(String(snapToTick(market.mark_price * 0.95, market.tick_size)))
      setUpperPrice(String(snapToTick(market.mark_price * 1.05, market.tick_size)))
      setSmartNote('Fallback ±5% applied')
      toast.info(err?.message || 'Used fallback ±5% range')
    } finally {
      setSmartLoading(false)
    }
  }

  const handleRecommendedGrids = () => {
    if (numLow <= 0 || numHigh <= numLow) return
    const mid = (numLow + numHigh) / 2
    const pct = (numHigh - numLow) / mid
    // Aim for net positive ~0.5% per grid well above round-trip maker fees
    const targetStepPct = Math.max(0.004, market.maker_fee * 6)
    const rec = Math.max(4, Math.min(200, Math.round(pct / targetStepPct)))
    setGridCount(String(rec))
    toast.info(`Recommended ${rec} grids for ~${(targetStepPct * 100).toFixed(2)}% spacing`)
  }

  const applyPreset = (p: Preset) => {
    setDirection(p.direction)
    setLowerPrice(String(p.lower_price))
    setUpperPrice(String(p.upper_price))
    setGridCount(String(p.grid_count))
    setContractsPerGrid(String(p.contracts_per_grid))
    setLeverage(Math.min(p.leverage, market.max_leverage))
    setMarginMode(p.margin_mode)
    setOpenInitialPosition(p.open_initial_position)
    if (p.slippage_pct !== undefined) setSlippagePct(String(p.slippage_pct))
    setTriggerPrice(p.trigger_price ? String(p.trigger_price) : '')
    setStopLoss(p.stop_loss ? String(p.stop_loss) : '')
    setTakeProfit(p.take_profit ? String(p.take_profit) : '')
    setModeTab('customize')
    toast.info(`Loaded preset: ${p.name}`)
  }

  const openSaveCurrentAsStrategy = () => {
    setStrategyDraft({
      name: `${market.symbol} ${direction.toUpperCase()} Grid`,
      symbol: market.symbol,
      direction,
      lower_price: numLow,
      upper_price: numHigh,
      grid_count: numGrids || 12,
      contracts_per_grid: numContracts,
      leverage,
      margin_mode: marginMode,
      slippage_pct: numSlippage,
      open_initial_position: openInitialPosition,
      trigger_price: numTrigger,
      stop_loss: numSL,
      take_profit: numTP,
    })
    setStrategyModalOpen(true)
  }

  const openNewStrategy = () => {
    setStrategyDraft(null)
    setStrategyModalOpen(true)
  }

  const handleConfirmCreate = async () => {
    setSubmitting(true)
    try {
      const payload = {
        symbol: market.symbol,
        direction,
        lower_price: numLow,
        upper_price: numHigh,
        grid_count: numGrids,
        contracts_per_grid: numContracts,
        investment: numInvest,
        leverage,
        margin_mode: marginMode,
        spacing_type: spacingType,
        bot_mode: botMode,
        auto_reserve: autoReserve,
        open_initial_position: openInitialPosition,
        trigger_price: numTrigger,
        stop_loss: numSL,
        take_profit: numTP,
        max_loss_usd: maxLossUsd ? parseFloat(maxLossUsd) : null,
        slippage_pct: numSlippage,
        queue_if_insufficient_funds: queueIfInsufficient,
      }
      const res = await apiRequest<{
        id: string
        symbol: string
        status: string
        order_placement?: { placed: number; failed: number; errors?: string[]; endpoint?: string }
      }>('/api/bots', {
        method: 'POST',
        body: JSON.stringify(payload),
      })
      const placed = res.order_placement?.placed ?? 0
      const failed = res.order_placement?.failed ?? 0
      if (res.status === 'waiting_funds') {
        toast.info(`${res.symbol} queued (waiting for funds — 0 orders placed yet)`)
      } else if (settings?.trading_mode === 'live') {
        toast.success(
          `Placed ${placed} order(s) directly on Delta (${settings.env_label})${failed > 0 ? ` · ${failed} rejected` : ''}`
        )
      } else {
        toast.success(`Paper bot started for ${res.symbol} (${placed} simulated orders)`)
      }
      setConfirmOpen(false)
      onClose()
      navigate(`/bots/${res.id}`)
    } catch (err: any) {
      toast.error(err?.message || 'Failed to create grid bot')
    } finally {
      setSubmitting(false)
    }
  }

  const changePos = market.change_24h >= 0

  return (
    <Modal
      open={true}
      onClose={onClose}
      title={`${market.symbol} Grid Bot`}
      subtitle={market.name}
      maxWidthClass="max-w-5xl"
    >
      <div className="grid grid-cols-1 lg:grid-cols-12 divide-y lg:divide-y-0 lg:divide-x divide-border">
        {/* Left: Chart + Live Price */}
        <div className="lg:col-span-6 p-5 space-y-4">
          <div className="flex items-center justify-between gap-3">
            <div>
              <p className="text-[11px] uppercase tracking-wider text-txt-muted">Live Mark Price</p>
              <div className="flex items-baseline gap-2.5 mt-0.5">
                <span className="font-num text-2xl font-bold text-txt-primary">
                  ${fmtPrice(market.mark_price, market.tick_size)}
                </span>
                <span
                  className={`font-num text-sm font-semibold ${
                    changePos ? 'text-profit' : 'text-loss'
                  }`}
                >
                  {fmtPct(market.change_24h)}
                </span>
              </div>
            </div>
            <div className="flex items-center gap-3">
              <div className="inline-flex items-center bg-page border border-border rounded-lg p-0.5 text-[10px] font-semibold">
                {(['1m', '5m', '15m', '1h', '4h', '1d'] as const).map((tf) => (
                  <button
                    key={tf}
                    type="button"
                    onClick={() => setResolution(tf)}
                    className={`px-2 py-1 rounded ${
                      resolution === tf ? 'bg-[#25262B] text-accent' : 'text-txt-muted hover:text-txt-primary'
                    }`}
                  >
                    {tf}
                  </button>
                ))}
              </div>
              <label className="inline-flex items-center gap-2 text-xs text-txt-muted cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={previewGrids}
                  onChange={(e) => setPreviewGrids(e.target.checked)}
                  className="accent-accent w-4 h-4"
                />
                <span>Preview Grids</span>
              </label>
            </div>
          </div>

          <ChartGridPreview
            candles={candles}
            gridLevels={levels}
            showGrids={previewGrids}
            markPrice={market.mark_price}
            livePrice={market.mark_price}
            resolution={resolution}
            stopLoss={numSL}
            takeProfit={numTP}
            height={320}
          />

          {/* Out-of-range warning */}
          {calc.outOfRange && (
            <div className="rounded-xl border border-accent/40 bg-accent/10 px-3.5 py-2.5 flex items-start gap-2.5 text-xs text-accent">
              <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
              <span>
                Live mark price (<span className="font-num font-semibold">${fmtPrice(market.mark_price, market.tick_size)}</span>) is outside your grid range ({fmtPrice(numLow, market.tick_size)} – {fmtPrice(numHigh, market.tick_size)}). Orders will wait until price enters the range (or unless you open an initial position).
              </span>
            </div>
          )}

          {/* Specs Summary */}
          <div className="grid grid-cols-3 gap-2.5 text-xs">
            <div className="rounded-lg bg-page border border-border p-3">
              <span className="text-txt-muted block">Tick Size</span>
              <span className="font-num text-txt-primary font-semibold mt-0.5 block">
                {market.tick_size}
              </span>
            </div>
            <div className="rounded-lg bg-page border border-border p-3">
              <span className="text-txt-muted block">Contract Val</span>
              <span className="font-num text-txt-primary font-semibold mt-0.5 block">
                {market.contract_value} {market.contract_unit_currency || ''}
              </span>
            </div>
            <div className="rounded-lg bg-page border border-border p-3">
              <span className="text-txt-muted block">Maker Fee</span>
              <span className="font-num text-txt-primary font-semibold mt-0.5 block">
                {(market.maker_fee * 100).toFixed(3)}%
              </span>
            </div>
          </div>

          {/* Profit Per Grid */}
          <div className="rounded-xl bg-[#1C1D22] border border-border p-3.5 flex items-center justify-between">
            <div>
              <p className="text-xs text-txt-muted">Profit per grid (after fees)</p>
              <p className="text-[11px] text-txt-muted mt-0.5 font-num">
                step/price ({calc.profitGrossPct.toFixed(3)}%) − 2×fee ({calc.feeRoundTripPct.toFixed(3)}%)
              </p>
            </div>
            <span
              className={`font-num text-lg font-bold ${
                calc.profitNetPct > 0 ? 'text-profit' : 'text-loss'
              }`}
            >
              {calc.profitNetPct >= 0 ? '+' : ''}
              {calc.profitNetPct.toFixed(3)}%
            </span>
          </div>
        </div>

        {/* Right: Config Form */}
        <div className="lg:col-span-6 p-5 space-y-4">
          {/* Copy strategy vs Customize */}
          <div className="flex border-b border-border gap-4">
            <button
              onClick={() => setModeTab('copy')}
              className={`relative pb-2.5 text-sm font-semibold transition-colors ${
                modeTab === 'copy' ? 'text-txt-primary' : 'text-txt-muted hover:text-txt-primary'
              }`}
            >
              Copy strategy
              {modeTab === 'copy' && (
                <span className="absolute left-0 right-0 bottom-0 h-[2px] bg-accent rounded-full" />
              )}
            </button>
            <button
              onClick={() => setModeTab('customize')}
              className={`relative pb-2.5 text-sm font-semibold transition-colors ${
                modeTab === 'customize' ? 'text-txt-primary' : 'text-txt-muted hover:text-txt-primary'
              }`}
            >
              Customize
              {modeTab === 'customize' && (
                <span className="absolute left-0 right-0 bottom-0 h-[2px] bg-accent rounded-full" />
              )}
            </button>
          </div>

          {modeTab === 'copy' ? (
            <div className="space-y-3">
              <div className="flex items-center justify-between gap-2">
                <p className="text-xs text-txt-muted">
                  Apply a saved strategy preset directly to this form.
                </p>
                <button
                  type="button"
                  onClick={openNewStrategy}
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-accent hover:bg-accent-hover text-white text-[11px] font-bold shrink-0"
                >
                  <Plus className="w-3.5 h-3.5" />
                  <span>Add Strategy</span>
                </button>
              </div>
              {presets.map((p) => (
                <div
                  key={p.id}
                  className="rounded-xl border border-border bg-page p-4 space-y-2.5"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <h3 className="text-sm font-bold text-txt-primary">{p.name}</h3>
                      <p className="text-xs text-txt-muted mt-0.5">{p.description}</p>
                    </div>
                    <span className="font-num text-[11px] px-2 py-0.5 rounded bg-accent/15 text-accent font-semibold uppercase shrink-0">
                      {p.direction}
                    </span>
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs font-num">
                    <div>
                      <span className="text-txt-muted block font-sans">Symbol</span>
                      {p.symbol}
                    </div>
                    <div>
                      <span className="text-txt-muted block font-sans">Range</span>
                      {p.lower_price}–{p.upper_price}
                    </div>
                    <div>
                      <span className="text-txt-muted block font-sans">Grids</span>
                      {p.grid_count} (step {p.step_size})
                    </div>
                    <div>
                      <span className="text-txt-muted block font-sans">Leverage</span>
                      {p.leverage}x · {p.contracts_per_grid}c · {(p.slippage_pct ?? 0.05).toFixed(2)}% slip
                    </div>
                  </div>
                  {p.symbol !== market.symbol && (
                    <p className="text-[11px] text-accent">
                      Note: Preset targets {p.symbol}; applying will fill its parameters onto {market.symbol}.
                    </p>
                  )}
                  <button
                    onClick={() => applyPreset(p)}
                    className="w-full py-2 rounded-lg bg-accent hover:bg-accent-hover text-white font-semibold text-xs transition-colors"
                  >
                    Use this strategy
                  </button>
                </div>
              ))}
            </div>
          ) : (
            <div className="space-y-4">
              {/* Direction */}
              <div>
                <label className="block text-xs font-medium text-txt-muted mb-1.5">Direction</label>
                <div className="grid grid-cols-4 gap-1.5">
                  {(['long', 'short', 'neutral', 'hedged'] as const).map((d) => {
                    const active = direction === d
                    const activeCls =
                      d === 'long'
                        ? 'bg-profit/15 border-profit text-profit'
                        : d === 'short'
                        ? 'bg-loss/15 border-loss text-loss'
                        : d === 'hedged'
                        ? 'bg-[#1D2430] border-[#7FB3F5] text-[#7FB3F5]'
                        : 'bg-accent/15 border-accent text-accent'
                    return (
                      <button
                        key={d}
                        onClick={() => setDirection(d)}
                        className={`py-2 rounded-lg border text-xs font-semibold capitalize transition-colors ${
                          active
                            ? activeCls
                            : 'bg-input border-border text-txt-muted hover:text-txt-primary'
                        }`}
                      >
                        {d === 'hedged' ? 'Hedged (L+S)' : d}
                      </button>
                    )
                  })}
                </div>
              </div>

              {/* Spacing & Hedged Bot Mode */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                <div>
                  <label className="block text-[11px] font-medium text-txt-muted mb-1">Grid spacing</label>
                  <select
                    value={spacingType}
                    onChange={(e) => setSpacingType(e.target.value as 'arithmetic' | 'geometric')}
                    className="w-full h-9 px-2.5 rounded-lg bg-input border border-border text-xs text-txt-primary"
                  >
                    <option value="arithmetic">Arithmetic (equal $ step)</option>
                    <option value="geometric">Geometric (equal % step)</option>
                  </select>
                </div>
                {direction === 'hedged' ? (
                  <div>
                    <label className="block text-[11px] font-medium text-txt-muted mb-1">Hedged Bot Mode</label>
                    <select
                      value={botMode}
                      onChange={(e) => setBotMode(e.target.value as 'mode_a' | 'mode_b' | 'mode_c')}
                      className="w-full h-9 px-2.5 rounded-lg bg-input border border-border text-xs text-txt-primary"
                    >
                      <option value="mode_a">Mode A — Stop & Close at Boundary</option>
                      <option value="mode_b">Mode B — Close & Auto-Restart Grid</option>
                      <option value="mode_c">Mode C — Independent Continuous</option>
                    </select>
                  </div>
                ) : (
                  <div>
                    <label className="block text-[11px] font-medium text-txt-muted mb-1">Max Loss Limit (opt. $)</label>
                    <input
                      type="number"
                      min="1"
                      step="any"
                      value={maxLossUsd}
                      onChange={(e) => setMaxLossUsd(e.target.value)}
                      placeholder="e.g. 50"
                      className="w-full h-9 px-2.5 rounded-lg bg-input border border-border font-num text-xs text-txt-primary"
                    />
                  </div>
                )}
              </div>

              {direction === 'hedged' && (
                <div className="rounded-lg border border-[#7FB3F5]/30 bg-[#1D2430]/50 px-3 py-2 text-[11px] text-txt-muted leading-snug space-y-1.5">
                  <p>
                    <span className="text-[#7FB3F5] font-semibold">Dual-Side Hedge Mode:</span> Places BOTH a Long BUY and Short SELL at every level. Actual Net P&amp;L subtracts trading fees, funding fees &amp; slippage — <span className="text-txt-primary">no guaranteed profit</span>.
                  </p>
                  {settings?.trading_mode === 'live' && (
                    <p className={settings.has_hedge_short_keys ? 'text-profit font-semibold' : 'text-accent font-semibold'}>
                      {settings.has_hedge_short_keys
                        ? `Live Dual Sub-Account READY: Long → primary key, Short → ${settings.hedge_short_key_masked || 'sub-account'}`
                        : 'Live Hedged (L+S) needs a 2nd Short Sub-Account API key in Settings (Delta nets opposite orders on a single account).'}
                    </p>
                  )}
                  <div className="flex items-center gap-2 pt-0.5">
                    <span className="text-txt-muted">Max Loss ($):</span>
                    <input
                      type="number"
                      min="1"
                      step="any"
                      value={maxLossUsd}
                      onChange={(e) => setMaxLossUsd(e.target.value)}
                      placeholder="e.g. 100"
                      className="w-24 h-7 px-2 rounded bg-input border border-border font-num text-[11px] text-txt-primary"
                    />
                  </div>
                </div>
              )}

              {/* Price Range */}
              <div>
                <div className="flex items-center justify-between mb-1.5">
                  <label className="text-xs font-medium text-txt-muted">Price range (USD)</label>
                  <button
                    onClick={handleSmartParams}
                    disabled={smartLoading}
                    className="inline-flex items-center gap-1 text-xs font-semibold text-accent hover:text-accent-hover"
                  >
                    <Sparkles className="w-3.5 h-3.5" />
                    <span>{smartLoading ? 'Calculating…' : 'Smart parameters'}</span>
                  </button>
                </div>
                <div className="grid grid-cols-2 gap-2.5">
                  <div>
                    <input
                      type="number"
                      step="any"
                      value={lowerPrice}
                      onChange={(e) => setLowerPrice(e.target.value)}
                      placeholder="Lowest price"
                      className="w-full h-10 px-3 rounded-lg bg-input border border-border font-num text-sm text-txt-primary focus:outline-none focus:border-accent"
                    />
                    <span className="text-[10px] text-txt-muted mt-0.5 block">Lowest price</span>
                  </div>
                  <div>
                    <input
                      type="number"
                      step="any"
                      value={upperPrice}
                      onChange={(e) => setUpperPrice(e.target.value)}
                      placeholder="Highest price"
                      className="w-full h-10 px-3 rounded-lg bg-input border border-border font-num text-sm text-txt-primary focus:outline-none focus:border-accent"
                    />
                    <span className="text-[10px] text-txt-muted mt-0.5 block">Highest price</span>
                  </div>
                </div>
                {smartNote && <p className="text-[11px] text-profit mt-1">{smartNote}</p>}
              </div>

              {/* Grids & Contracts */}
              <div className="grid grid-cols-2 gap-2.5">
                <div>
                  <div className="flex items-center justify-between mb-1.5">
                    <label className="text-xs font-medium text-txt-muted">Grids (2–1000)</label>
                    <button
                      onClick={handleRecommendedGrids}
                      className="text-[11px] font-semibold text-accent hover:text-accent-hover"
                    >
                      Recommended
                    </button>
                  </div>
                  <input
                    type="number"
                    min={2}
                    max={1000}
                    value={gridCount}
                    onChange={(e) => setGridCount(e.target.value)}
                    className="w-full h-10 px-3 rounded-lg bg-input border border-border font-num text-sm text-txt-primary focus:outline-none focus:border-accent"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-txt-muted mb-1.5">
                    Contracts / grid
                  </label>
                  <input
                    type="number"
                    min={1}
                    step={1}
                    value={contractsPerGrid}
                    onChange={(e) => setContractsPerGrid(e.target.value)}
                    className="w-full h-10 px-3 rounded-lg bg-input border border-border font-num text-sm text-txt-primary focus:outline-none focus:border-accent"
                  />
                </div>
              </div>

              {/* Investment + Margin Mode */}
              <div className="grid grid-cols-2 gap-2.5">
                <div>
                  <label className="block text-xs font-medium text-txt-muted mb-1.5">
                    Investment (USDT)
                  </label>
                  <input
                    type="number"
                    min={0}
                    step="any"
                    value={investment}
                    onChange={(e) => setInvestment(e.target.value)}
                    className="w-full h-10 px-3 rounded-lg bg-input border border-border font-num text-sm text-txt-primary focus:outline-none focus:border-accent"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-txt-muted mb-1.5">Margin mode</label>
                  <select
                    value={marginMode}
                    onChange={(e) => setMarginMode(e.target.value as 'isolated' | 'cross')}
                    className="w-full h-10 px-3 rounded-lg bg-input border border-border text-sm text-txt-primary focus:outline-none focus:border-accent"
                  >
                    <option value="isolated">Isolated</option>
                    <option value="cross">Cross</option>
                  </select>
                </div>
              </div>

              {/* Leverage Slider */}
              <div>
                <div className="flex items-center justify-between text-xs mb-1.5">
                  <span className="text-txt-muted font-medium">Leverage</span>
                  <span className="font-num font-bold text-accent">
                    {leverage}x <span className="text-txt-muted font-normal">/ {market.max_leverage}x</span>
                  </span>
                </div>
                <input
                  type="range"
                  min={1}
                  max={market.max_leverage}
                  step={1}
                  value={leverage}
                  onChange={(e) => setLeverage(parseInt(e.target.value, 10))}
                  className="w-full accent-slider"
                />
              </div>

              {/* Toggles */}
              <div className="flex flex-wrap items-center gap-4 text-xs">
                <label className="inline-flex items-center gap-2 cursor-pointer select-none text-txt-primary">
                  <input
                    type="checkbox"
                    checked={autoReserve}
                    onChange={(e) => setAutoReserve(e.target.checked)}
                    className="accent-accent w-4 h-4"
                  />
                  <span>Auto reserve (10% buffer)</span>
                </label>
                <label className="inline-flex items-center gap-2 cursor-pointer select-none text-txt-primary">
                  <input
                    type="checkbox"
                    checked={openInitialPosition}
                    onChange={(e) => setOpenInitialPosition(e.target.checked)}
                    className="accent-accent w-4 h-4"
                  />
                  <span>Open initial position</span>
                </label>
              </div>

              {/* Optional Trigger / SL / TP / Slippage */}
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                <div>
                  <label className="block text-[11px] text-txt-muted mb-1">Slippage (%)</label>
                  <input
                    type="number"
                    step="0.01"
                    min="0"
                    max="5"
                    value={slippagePct}
                    onChange={(e) => setSlippagePct(e.target.value)}
                    placeholder="0.05"
                    className="w-full h-9 px-2.5 rounded-lg bg-input border border-border font-num text-xs text-txt-primary focus:outline-none focus:border-accent"
                  />
                </div>
                <div>
                  <label className="block text-[11px] text-txt-muted mb-1">Trigger (opt.)</label>
                  <input
                    type="number"
                    step="any"
                    value={triggerPrice}
                    onChange={(e) => setTriggerPrice(e.target.value)}
                    placeholder="—"
                    className="w-full h-9 px-2.5 rounded-lg bg-input border border-border font-num text-xs text-txt-primary focus:outline-none focus:border-accent"
                  />
                </div>
                <div>
                  <label className="block text-[11px] text-txt-muted mb-1">Stop-Loss (opt.)</label>
                  <input
                    type="number"
                    step="any"
                    value={stopLoss}
                    onChange={(e) => setStopLoss(e.target.value)}
                    placeholder="—"
                    className="w-full h-9 px-2.5 rounded-lg bg-input border border-border font-num text-xs text-txt-primary focus:outline-none focus:border-loss"
                  />
                </div>
                <div>
                  <label className="block text-[11px] text-txt-muted mb-1">Take-Profit (opt.)</label>
                  <input
                    type="number"
                    step="any"
                    value={takeProfit}
                    onChange={(e) => setTakeProfit(e.target.value)}
                    placeholder="—"
                    className="w-full h-9 px-2.5 rounded-lg bg-input border border-border font-num text-xs text-txt-primary focus:outline-none focus:border-profit"
                  />
                </div>
              </div>

              {/* Full Wallet & Margin Reservation Summary */}
              <div className="rounded-xl bg-page border border-border p-3.5 space-y-1.5 text-xs">
                <div className="flex justify-between">
                  <span className="text-txt-muted">Full range notional (low → high)</span>
                  <span className="font-num text-txt-primary">{fmtUsd(calc.fullRangeNotional)}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-txt-muted">Min money required{direction === 'hedged' ? ' (L+S)' : ''}</span>
                  <span className="font-num text-accent font-semibold">{fmtUsd(calc.minRequiredMargin)}</span>
                </div>
                <div className="flex justify-between border-t border-border/60 pt-1.5">
                  <span className="text-txt-muted">Total wallet balance</span>
                  <span className="font-num text-txt-primary">{fmtUsd(wallet.total_balance)}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-txt-muted">Locked by running bots ({wallet.active_bots.length})</span>
                  <span className="font-num text-loss">-{fmtUsd(wallet.locked_balance)}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-txt-muted font-semibold">Free available for new bot</span>
                  <span className={`font-num font-bold ${calc.insufficientFunds ? 'text-loss' : 'text-profit'}`}>
                    {fmtUsd(availableBalance)}
                  </span>
                </div>
                <div className="flex justify-between border-t border-border/60 pt-1.5">
                  <span className="text-txt-muted">Actual investment / Extra margin</span>
                  <span className="font-num text-txt-primary">
                    {fmtUsd(calc.actualInvestment)} / <span className="text-profit">{fmtUsd(calc.extraMargin)}</span>
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-txt-muted">Position value after leverage</span>
                  <span className="font-num text-txt-primary">{fmtUsd(calc.positionValue)}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-txt-muted">Est. liquidation price</span>
                  <span className="font-num text-accent">
                    {calc.liqPrice ? `$${fmtPrice(calc.liqPrice, market.tick_size)}` : '—'}
                  </span>
                </div>
              </div>

              {calc.insufficientFunds && (
                <label className="flex items-start gap-2.5 rounded-lg border border-accent/40 bg-accent/10 p-3 text-xs text-accent cursor-pointer">
                  <input
                    type="checkbox"
                    checked={queueIfInsufficient}
                    onChange={(e) => setQueueIfInsufficient(e.target.checked)}
                    className="accent-accent mt-0.5"
                  />
                  <span>
                    <span className="font-semibold">Queue &amp; wait for funds (shortfall {fmtUsd(calc.shortfall)}).</span>{' '}
                    Bot will NOT place any orders or touch running bots&apos; locked margin. It auto-starts once you add {fmtUsd(calc.shortfall)}+.
                  </span>
                </label>
              )}

              {/* Blockers */}
              {calc.blockers.length > 0 && (
                <div className="rounded-lg border border-loss/35 bg-loss/10 p-3 space-y-1">
                  {calc.blockers.map((b, i) => (
                    <p key={i} className="text-xs text-loss flex items-start gap-1.5">
                      <ShieldAlert className="w-3.5 h-3.5 shrink-0 mt-0.5" />
                      <span>{b}</span>
                    </p>
                  ))}
                </div>
              )}

              {/* Exact Execution Destination Banner */}
              <div
                className={`rounded-lg border px-3 py-2 text-xs font-semibold flex items-center justify-between gap-2 ${
                  settings?.trading_mode === 'live'
                    ? settings.testnet
                      ? 'border-profit/40 bg-profit/10 text-profit'
                      : 'border-loss/40 bg-loss/10 text-loss'
                    : 'border-accent/40 bg-accent/10 text-accent'
                }`}
              >
                <span>
                  {settings?.trading_mode === 'live'
                    ? settings.testnet
                      ? `Direct DEMO order → ${settings.env_label}`
                      : `Direct REAL order → ${settings.env_label}`
                    : 'Paper simulation (no real order)'}
                </span>
                <span className="font-num text-[10px] opacity-80 truncate max-w-[190px]">
                  {settings?.trading_mode === 'live' ? settings.active_endpoint : 'local paper'}
                </span>
              </div>

              {/* Create + Save Strategy Buttons */}
              <div className="flex items-center gap-2.5">
                <button
                  type="button"
                  onClick={openSaveCurrentAsStrategy}
                  className="h-11 px-3.5 rounded-xl bg-[#25262B] hover:bg-[#303238] border border-border text-txt-primary font-semibold text-xs inline-flex items-center gap-1.5 whitespace-nowrap"
                  title="Save current settings as a reusable strategy"
                >
                  <BookmarkPlus className="w-4 h-4 text-accent" />
                  <span className="hidden sm:inline">Save Strategy</span>
                </button>
                <button
                  onClick={() => setConfirmOpen(true)}
                  disabled={!calc.canCreate}
                  className="flex-1 h-11 rounded-xl bg-accent hover:bg-accent-hover disabled:opacity-45 disabled:cursor-not-allowed text-white font-bold text-sm transition-colors"
                >
                  Create {direction.toUpperCase()} Grid Bot
                </button>
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Confirmation Popup before any order */}
      {confirmOpen && (
        <div className="fixed inset-0 z-[70] flex items-center justify-center bg-black/80 p-4">
          <div className="bg-card border border-border rounded-2xl max-w-md w-full p-6 shadow-2xl space-y-4">
            <div className="flex items-start gap-3">
              <Info className="w-5 h-5 text-accent shrink-0 mt-0.5" />
              <div>
                <h3 className="text-base font-bold text-txt-primary">Confirm Grid Bot Order</h3>
                <p className="text-xs text-txt-muted mt-0.5">
                  Mode: <span className="font-semibold text-txt-primary">{badgeLabel}</span>
                </p>
              </div>
            </div>

            <div className="rounded-xl bg-page border border-border p-3.5 space-y-1.5 text-xs">
              <div className="flex justify-between">
                <span className="text-txt-muted">Symbol</span>
                <span className="font-num font-bold text-txt-primary">{market.symbol}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-txt-muted">Direction</span>
                <span className="uppercase font-semibold text-accent">{direction}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-txt-muted">Range</span>
                <span className="font-num">
                  {fmtPrice(numLow, market.tick_size)} – {fmtPrice(numHigh, market.tick_size)}
                </span>
              </div>
              <div className="flex justify-between">
                <span className="text-txt-muted">Grids / Size</span>
                <span className="font-num">
                  {numGrids} grids × {numContracts} contract(s)
                </span>
              </div>
              <div className="flex justify-between">
                <span className="text-txt-muted">Investment / Leverage</span>
                <span className="font-num">
                  {fmtUsd(numInvest)} · {leverage}x {marginMode}
                </span>
              </div>
              <div className="flex justify-between">
                <span className="text-txt-muted">Slippage limit / sim</span>
                <span className="font-num">{numSlippage.toFixed(2)}%</span>
              </div>
              <div className="flex justify-between">
                <span className="text-txt-muted">Initial Position</span>
                <span>{openInitialPosition ? 'Yes (slippage-protected IOC)' : 'No (grid orders only)'}</span>
              </div>
            </div>

            <div className="flex items-center gap-2.5 pt-1">
              <button
                onClick={() => setConfirmOpen(false)}
                disabled={submitting}
                className="flex-1 h-10 rounded-lg border border-border bg-input text-txt-primary text-sm font-medium hover:bg-[#2A2B30]"
              >
                Cancel
              </button>
              <button
                onClick={handleConfirmCreate}
                disabled={submitting}
                className="flex-1 h-10 rounded-lg bg-accent hover:bg-accent-hover disabled:opacity-60 text-white text-sm font-bold inline-flex items-center justify-center gap-1.5"
              >
                <CheckCircle2 className="w-4 h-4" />
                <span>{submitting ? 'Creating…' : 'Confirm & Start'}</span>
              </button>
            </div>
          </div>
        </div>
      )}
      <StrategyManagerModal
        open={strategyModalOpen}
        onClose={() => setStrategyModalOpen(false)}
        initialDraft={strategyDraft}
        onChanged={(next) => setPresets(next)}
      />
    </Modal>
  )
}
