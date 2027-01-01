import { useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  Sparkles,
  AlertTriangle,
  CheckCircle2,
  Info,
  ShieldAlert,
  BookmarkPlus,
  Plus,
  Grid,
  Layers,
  TrendingDown,
  Rocket,
  ExternalLink,
  Loader2,
  ShieldCheck,
  Infinity as InfinityIcon,
  BarChart3,
  MessageSquare,
  Send,
} from 'lucide-react'
import { Modal } from '../components/Modal'
import { ChartGridPreview } from '../components/ChartGridPreview'
import { GridMechanismCard } from '../components/GridMechanismCard'
import { StrategyManagerModal } from '../components/StrategyManagerModal'
import { apiRequest, fmtPct, fmtPrice, fmtUsd } from '../api/client'
import type { AdaptiveBacktestResult, AiSmartParamsResult, BotType, Candle, Market, Preset, RecommendationPick, WalletBreakdown } from '../types'
import { useToast } from '../context/ToastContext'
import { useSettings } from '../context/SettingsContext'

interface GridCreateModalProps {
  market: Market
  onClose: () => void
  initialSetup?: RecommendationPick['setup'] | null
}

const BOT_TYPE_OPTIONS: {
  id: BotType
  name: string
  desc: string
  icon: any
  color: string
}[] = [
  {
    id: 'futures_grid',
    name: 'Futures Grid Bot',
    desc: 'Buy-low, sell-high limit orders in a set range (Long, Short, or Neutral).',
    icon: Grid,
    color: 'border-accent bg-accent/15 text-accent',
  },
  {
    id: 'cross_margin_grid',
    name: 'Cross Margin Futures Grids',
    desc: 'Multiple Long & Short grids sharing one margin pool so gains buffer losses.',
    icon: Layers,
    color: 'border-[#7FB3F5] bg-[#1D2430] text-[#7FB3F5]',
  },
  {
    id: 'futures_dca',
    name: 'Futures DCA Bot',
    desc: 'Initial entry + scaled safety orders to lower avg entry, exiting on one bounce.',
    icon: TrendingDown,
    color: 'border-profit bg-profit/15 text-profit',
  },
  {
    id: 'futures_moon',
    name: 'Futures Moon',
    desc: 'Pre-configured ultra-wide Long grid (-30% to +150%, geometric) for macro uptrends.',
    icon: Rocket,
    color: 'border-[#B695F8] bg-[#241E30] text-[#B695F8]',
  },
  {
    id: 'adaptive_infinity_grid',
    name: 'Adaptive Infinity Grid',
    desc: 'Self-shifting Infinity grid with ATR dynamic spacing, risk guards & backtester.',
    icon: InfinityIcon,
    color: 'border-cyan-400 bg-cyan-500/15 text-cyan-400',
  },
]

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

export function GridCreateModal({ market, onClose, initialSetup }: GridCreateModalProps) {
  const toast = useToast()
  const navigate = useNavigate()
  const { settings, badgeLabel } = useSettings()

  const [botType, setBotType] = useState<BotType>(initialSetup?.bot_type || 'futures_grid')
  const [modeTab, setModeTab] = useState<'customize' | 'copy'>('customize')
  const [direction, setDirection] = useState<'long' | 'short' | 'neutral'>(initialSetup?.direction || 'long')
  const [spacingType, setSpacingType] = useState<'arithmetic' | 'geometric'>(
    initialSetup?.spacing_type === 'geometric' ? 'geometric' : 'arithmetic'
  )
  const [lowerPrice, setLowerPrice] = useState(() =>
    String(initialSetup?.lower_price || snapToTick(market.mark_price * 0.95, market.tick_size))
  )
  const [upperPrice, setUpperPrice] = useState(() =>
    String(initialSetup?.upper_price || snapToTick(market.mark_price * 1.05, market.tick_size))
  )
  const [gridCount, setGridCount] = useState(String(initialSetup?.grid_count || 12))
  const [contractsPerGrid, setContractsPerGrid] = useState('1')
  const [investment, setInvestment] = useState('250')
  const [leverage, setLeverage] = useState(Math.min(initialSetup?.leverage || 2, market.max_leverage))
  const [marginMode, setMarginMode] = useState<'isolated' | 'cross'>(initialSetup?.margin_mode || 'isolated')
  const [autoReserve, setAutoReserve] = useState(true)
  const [openInitialPosition, setOpenInitialPosition] = useState(
    initialSetup ? initialSetup.open_initial_position : true
  )
  const [showGuide, setShowGuide] = useState(false)
  const [previewGrids, setPreviewGrids] = useState(true)
  const [triggerPrice, setTriggerPrice] = useState('')
  const [stopLoss, setStopLoss] = useState(initialSetup?.stop_loss ? String(initialSetup.stop_loss) : '')
  const [takeProfit, setTakeProfit] = useState(initialSetup?.take_profit ? String(initialSetup.take_profit) : '')
  const [maxLossUsd, setMaxLossUsd] = useState('')
  const [slippagePct, setSlippagePct] = useState(() => String(settings?.default_slippage_pct ?? 0.05))
  const [queueIfInsufficient, setQueueIfInsufficient] = useState(false)

  // Futures DCA specific fields
  const [baseOrderSize, setBaseOrderSize] = useState(String(initialSetup?.dca?.base_order_size || 1))
  const [safetyOrderSize, setSafetyOrderSize] = useState(String(initialSetup?.dca?.safety_order_size || 1))
  const [maxSafetyOrders, setMaxSafetyOrders] = useState(String(initialSetup?.dca?.max_safety_orders || 5))
  const [priceDeviationPct, setPriceDeviationPct] = useState(String(initialSetup?.dca?.price_deviation_pct || 1.5))
  const [stepScale, setStepScale] = useState(String(initialSetup?.dca?.step_scale || 1.2))
  const [volumeScale, setVolumeScale] = useState(String(initialSetup?.dca?.volume_scale || 1.5))
  const [takeProfitPct, setTakeProfitPct] = useState(String(initialSetup?.dca?.take_profit_pct || 1.2))
  const [stopLossPct, setStopLossPct] = useState(initialSetup?.dca?.stop_loss_pct ? String(initialSetup.dca.stop_loss_pct) : '')
  const [repeatCycles, setRepeatCycles] = useState(initialSetup?.dca?.repeat_cycles ?? true)

  // Adaptive Infinity Grid fields
  const [atrPeriod, setAtrPeriod] = useState('14')
  const [volInterval, setVolInterval] = useState<'5m' | '15m' | '1h' | '4h' | '1d'>('1h')
  const [volMultiplier, setVolMultiplier] = useState('0.5')
  const [minSpacingPct, setMinSpacingPct] = useState('0.3')
  const [maxSpacingPct, setMaxSpacingPct] = useState('3.0')
  const [maxActiveLevels, setMaxActiveLevels] = useState('24')
  const [shiftThresholdPct, setShiftThresholdPct] = useState('1.0')
  const [shiftCooldownSec, setShiftCooldownSec] = useState('300')
  const [maxDrawdownPct, setMaxDrawdownPct] = useState('20')
  const [backtestScenario, setBacktestScenario] = useState<'historical' | 'uptrend' | 'downtrend' | 'sideways' | 'high_volatility' | 'crash' | 'spike'>('historical')
  const [backtestLoading, setBacktestLoading] = useState(false)
  const [backtestRes, setBacktestRes] = useState<AdaptiveBacktestResult | null>(null)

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
  const [smartLoading, setSmartLoading] = useState(false)
  const [aiResult, setAiResult] = useState<AiSmartParamsResult | null>(null)
  const [aiMonitorEnabled, setAiMonitorEnabled] = useState(false)
  const [aiThesis, setAiThesis] = useState('')
  // Goal-Based AI Planner state (Invest $ + Target Profit/Grid % -> Range + 1-click Apply)
  const [goalInvest, setGoalInvest] = useState('250')
  const [goalProfitPct, setGoalProfitPct] = useState('0.8')
  const [goalLoading, setGoalLoading] = useState(false)
  const [goalRes, setGoalRes] = useState<any | null>(null)
  // Inline Ask AI Order Assistant chat state
  const [chatOpen, setChatOpen] = useState(false)
  const [chatInput, setChatInput] = useState('')
  const [chatLoading, setChatLoading] = useState(false)
  const [chatMsgs, setChatMsgs] = useState<{ role: 'user' | 'ai'; text: string; engine?: string; sources?: { title: string; url: string }[] }[]>([])
  const [confirmOpen, setConfirmOpen] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [strategyModalOpen, setStrategyModalOpen] = useState(false)
  const [strategyDraft, setStrategyDraft] = useState<Partial<Preset> | null>(null)

  const selectBotType = (next: BotType) => {
    setBotType(next)
    if (next === 'futures_moon') {
      setDirection('long')
      setOpenInitialPosition(true)
      setSpacingType('geometric')
      setMarginMode('isolated')
      setGridCount('60')
      setLeverage(Math.min(2, market.max_leverage))
      if (market.mark_price > 0) {
        setLowerPrice(String(snapToTick(Math.max(market.tick_size, market.mark_price * 0.70), market.tick_size)))
        setUpperPrice(String(snapToTick(market.mark_price * 2.50, market.tick_size)))
      }
      toast.info('Futures Moon preset applied (-30% to +150%, geometric, 60 grids, 2x Long)')
    } else if (next === 'cross_margin_grid') {
      setMarginMode('cross')
      setOpenInitialPosition(direction !== 'neutral')
      toast.info('Cross Margin mode enabled — shared margin pool across active cross grids')
    } else if (next === 'futures_dca') {
      if (direction === 'neutral') setDirection('long')
    } else if (next === 'adaptive_infinity_grid') {
      setDirection('neutral')
      setOpenInitialPosition(false)
      setMarginMode('isolated')
      setGridCount('20')
      setMaxActiveLevels('24')
      toast.info('Hybrid Adaptive Infinity Grid selected — dynamic ATR spacing & auto-shifting')
    } else {
      setMarginMode('isolated')
      setSpacingType('arithmetic')
      setGridCount('12')
      setOpenInitialPosition(direction !== 'neutral')
      if (market.mark_price > 0) {
        setLowerPrice(String(snapToTick(market.mark_price * 0.95, market.tick_size)))
        setUpperPrice(String(snapToTick(market.mark_price * 1.05, market.tick_size)))
      }
    }
  }

  useEffect(() => {
    const hours =
      resolution === '1m' ? 6 : resolution === '5m' ? 24 : resolution === '15m' ? 48 : resolution === '4h' ? 336 : resolution === '1d' ? 1440 : 168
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
      .catch(() => {})

    apiRequest<WalletBreakdown>('/api/bots/balance')
      .then((r) => {
        if (r && typeof r.free_balance === 'number') setWallet(r)
      })
      .catch(() => {})
  }, [market.symbol])

  const numLow = parseFloat(lowerPrice) || 0
  const numHigh = parseFloat(upperPrice) || 0
  const numGrids = Math.min(1000, Math.max(0, parseInt(gridCount, 10) || 0))
  const numContracts = Math.max(1, parseInt(contractsPerGrid, 10) || 1)
  const numInvest = parseFloat(investment) || 0
  const numSlippage = Math.max(0, Math.min(5, parseFloat(slippagePct) || 0))
  const numSL = stopLoss ? parseFloat(stopLoss) : null
  const numTP = takeProfit ? parseFloat(takeProfit) : null
  const numTrigger = triggerPrice ? parseFloat(triggerPrice) : null

  const levels = useMemo(() => {
    if (botType === 'futures_dca') {
      const mp = market.mark_price
      if (mp <= 0) return []
      const dev = Math.max(0.1, parseFloat(priceDeviationPct) || 1.5)
      const sc = Math.max(1.0, parseFloat(stepScale) || 1.2)
      const count = Math.min(20, Math.max(1, parseInt(maxSafetyOrders, 10) || 5))
      const tp = Math.max(0.1, parseFloat(takeProfitPct) || 1.2)
      const out: number[] = []
      let cum = 0
      let step = dev
      for (let i = 1; i <= count; i++) {
        cum += step
        out.push(snapToTick(direction === 'short' ? mp * (1 + cum / 100) : Math.max(market.tick_size, mp * (1 - cum / 100)), market.tick_size))
        step *= sc
      }
      out.push(snapToTick(direction === 'short' ? Math.max(market.tick_size, mp * (1 - tp / 100)) : mp * (1 + tp / 100), market.tick_size))
      return out.sort((a, b) => a - b)
    }
    if (botType === 'adaptive_infinity_grid') {
      const mp = market.mark_price
      if (mp <= 0) return []
      const sp = Math.max(0.1, parseFloat(minSpacingPct) || 0.3) / 100
      const cnt = Math.min(parseInt(maxActiveLevels, 10) || 24, Math.max(4, numGrids || 20))
      const half = Math.floor(cnt / 2)
      return Array.from({ length: half * 2 + 1 }, (_, i) => snapToTick(Math.max(market.tick_size, mp * Math.pow(1 + sp, i - half)), market.tick_size))
    }
    return computeLevels(numLow, numHigh, numGrids, market.tick_size, spacingType)
  }, [botType, numLow, numHigh, numGrids, market.tick_size, market.mark_price, spacingType, priceDeviationPct, stepScale, maxSafetyOrders, takeProfitPct, direction, minSpacingPct, maxActiveLevels])

  const dcaCalc = useMemo(() => {
    const mp = market.mark_price
    const cv = market.contract_value || 1
    const base = Math.max(1, parseInt(baseOrderSize, 10) || 1)
    const so = Math.max(1, parseInt(safetyOrderSize, 10) || 1)
    const maxSo = Math.min(20, Math.max(1, parseInt(maxSafetyOrders, 10) || 5))
    const dev = Math.max(0.1, parseFloat(priceDeviationPct) || 1.5)
    const sScale = Math.max(1, parseFloat(stepScale) || 1.2)
    const vScale = Math.max(1, parseFloat(volumeScale) || 1.5)
    let cumDev = 0
    let curStep = dev
    let curVol = so
    let totalNotional = mp * base * cv
    let totalContracts = base
    const rows: { level: number; px: number; qty: number; dev: number }[] = []
    for (let i = 1; i <= maxSo; i++) {
      cumDev += curStep
      const px = snapToTick(direction === 'short' ? mp * (1 + cumDev / 100) : Math.max(market.tick_size, mp * (1 - cumDev / 100)), market.tick_size)
      const qty = Math.max(1, Math.round(curVol))
      totalNotional += px * qty * cv
      totalContracts += qty
      rows.push({ level: i, px, qty, dev: cumDev })
      curStep *= sScale
      curVol *= vScale
    }
    const minMargin = totalNotional / Math.max(1, leverage)
    return { totalNotional, totalContracts, minMargin, rows }
  }, [market.mark_price, market.contract_value, market.tick_size, baseOrderSize, safetyOrderSize, maxSafetyOrders, priceDeviationPct, stepScale, volumeScale, direction, leverage])

  const calc = useMemo(() => {
    const cv = market.contract_value || 1
    const isDca = botType === 'futures_dca'
    const isAdaptive = botType === 'adaptive_infinity_grid'
    const fullRangeNotional = isDca
      ? dcaCalc.totalNotional
      : levels.reduce((acc, p) => acc + p * numContracts * cv, 0)
    const minRequiredMargin = isAdaptive
      ? Math.max(1, numInvest > 0 ? numInvest : 50)
      : isDca
      ? dcaCalc.minMargin
      : fullRangeNotional / Math.max(1, leverage)
    const validRange = isAdaptive
      ? market.mark_price > 0
      : isDca
      ? market.mark_price > 0
      : numLow > 0 && numHigh > numLow && numGrids >= 2 && numGrids <= 1000
    const step = !isDca && !isAdaptive && validRange ? (numHigh - numLow) / numGrids : 0
    const mid = validRange ? (isDca || isAdaptive ? market.mark_price : (numLow + numHigh) / 2) : market.mark_price
    const profitGrossPct = isAdaptive ? parseFloat(minSpacingPct) || 0.3 : isDca ? parseFloat(takeProfitPct) || 1.2 : mid > 0 ? (step / mid) * 100 : 0
    const feeRoundTripPct = 2 * market.maker_fee * 100
    const profitNetPct = profitGrossPct - feeRoundTripPct

    const requiredTotal = isAdaptive ? Math.max(0, numInvest) : Math.max(minRequiredMargin, numInvest)
    const insufficientFunds = requiredTotal > wallet.free_balance
    const shortfall = Math.max(0, requiredTotal - wallet.free_balance)

    const blockers: string[] = []
    if (!validRange) blockers.push('Price range must be valid (low < high) with 2–1000 grids.')
    if (numInvest <= 0) blockers.push('Enter an investment amount greater than $0.')
    if (!isAdaptive && numInvest < minRequiredMargin) {
      blockers.push(`Investment (${fmtUsd(numInvest)}) is below minimum required (${fmtUsd(minRequiredMargin)}).`)
    }
    if (insufficientFunds && !queueIfInsufficient) {
      blockers.push(`Insufficient free balance (${fmtUsd(wallet.free_balance)} free; shortfall ${fmtUsd(shortfall)}).`)
    }

    let aboveCount = 0
    let belowCount = 0
    if (botType !== 'futures_dca' && levels.length > 0 && market.mark_price > 0) {
      let emptyIdx = 0
      let bestDiff = Infinity
      for (let i = 0; i < levels.length; i++) {
        const diff = Math.abs(levels[i] - market.mark_price)
        if (diff < bestDiff) {
          bestDiff = diff
          emptyIdx = i
        }
      }
      belowCount = emptyIdx
      aboveCount = Math.max(0, levels.length - 1 - emptyIdx)
    }
    const totalSplit = Math.max(1, aboveCount + belowCount)
    const upperPct = (aboveCount / totalSplit) * 100
    const lowerPct = (belowCount / totalSplit) * 100
    const outOfRange =
      !isDca && validRange && market.mark_price > 0 && (market.mark_price < numLow || market.mark_price > numHigh)

    return {
      profitGrossPct,
      profitNetPct,
      feeRoundTripPct,
      fullRangeNotional,
      minRequiredMargin,
      insufficientFunds,
      shortfall,
      blockers,
      aboveCount,
      belowCount,
      upperPct,
      lowerPct,
      outOfRange,
      canCreate: blockers.length === 0,
    }
  }, [botType, dcaCalc, levels, numContracts, leverage, numLow, numHigh, numGrids, numInvest, takeProfitPct, market, wallet.free_balance, queueIfInsufficient])

  const handleSmartParams = async () => {
    setSmartLoading(true)
    setAiResult(null)
    try {
      const res = await apiRequest<AiSmartParamsResult>('/api/ai/smart-params', {
        method: 'POST',
        body: JSON.stringify({
          symbol: market.symbol,
          investment: numInvest > 0 ? numInvest : 250,
          contracts_per_grid: numContracts,
          bot_type: botType,
        }),
      })
      setAiResult(res)
      toast.success(
        res.engine === 'gemini_web_search'
          ? 'AI deep web research complete — review & click Apply!'
          : res.engine === 'gemini'
          ? 'AI research complete — review & click Apply!'
          : '30d quant research ready — add Gemini key for live web research'
      )
    } catch (err: any) {
      toast.error(err?.message || 'AI Smart Parameters failed')
    } finally {
      setSmartLoading(false)
    }
  }

  const handleGoalPlan = async () => {
    const invVal = parseFloat(goalInvest) || numInvest || 250
    const tpVal = parseFloat(goalProfitPct) || 0.8
    setGoalLoading(true)
    setGoalRes(null)
    try {
      const res = await apiRequest<any>('/api/ai/goal-plan', {
        method: 'POST',
        body: JSON.stringify({
          symbol: market.symbol,
          investment: invVal,
          target_profit_pct: tpVal,
          leverage,
          contracts_per_grid: numContracts,
          direction: 'auto',
          bot_type: botType,
        }),
      })
      setGoalRes(res)
      toast.success(`Goal plan ready: ${res.plan.grid_count} grids @ ~${res.plan.actual_net_profit_pct}% net/grid`)
    } catch (err: any) {
      toast.error(err?.message || 'Goal planner failed')
    } finally {
      setGoalLoading(false)
    }
  }

  const handleApplyGoalPlan = () => {
    if (!goalRes?.plan) return
    const p = goalRes.plan
    setInvestment(String(Math.ceil(p.recommended_investment || parseFloat(goalInvest) || 250)))
    setBotType(p.bot_type)
    setDirection(p.direction)
    setSpacingType(p.spacing_type)
    setLowerPrice(String(p.lower_price))
    setUpperPrice(String(p.upper_price))
    setGridCount(String(p.grid_count))
    setLeverage(Math.min(p.leverage, market.max_leverage))
    setOpenInitialPosition(Boolean(p.open_initial_position))
    if (p.stop_loss != null) setStopLoss(String(p.stop_loss))
    if (p.take_profit != null) setTakeProfit(String(p.take_profit))
    if (p.adaptive) {
      setAtrPeriod(String(p.adaptive.atr_period))
      setVolInterval(p.adaptive.volatility_interval)
      setVolMultiplier(String(p.adaptive.volatility_multiplier))
      setMinSpacingPct(String(p.adaptive.min_grid_spacing_pct))
      setMaxSpacingPct(String(p.adaptive.max_grid_spacing_pct))
      setMaxActiveLevels(String(p.adaptive.max_active_grid_levels))
      setShiftThresholdPct(String(p.adaptive.shift_threshold_pct))
      setShiftCooldownSec(String(p.adaptive.shift_cooldown_sec))
      setMaxDrawdownPct(String(p.adaptive.max_drawdown_pct))
    }
    setAiThesis(goalRes.explanation || '')
    setGoalRes(null)
    toast.success('Goal range & settings applied — review and click Create!')
  }

  const handleAskOrderAi = async (presetQ?: string) => {
    const q = (presetQ ?? chatInput).trim()
    if (!q || chatLoading) return
    setChatOpen(true)
    if (!presetQ) setChatInput('')
    const nextHist = [...chatMsgs, { role: 'user' as const, text: q }]
    setChatMsgs(nextHist)
    setChatLoading(true)
    try {
      const res = await apiRequest<{ answer: string; engine: string; web_sources?: { title: string; url: string }[] }>('/api/ai/ask-order', {
        method: 'POST',
        body: JSON.stringify({
          question: q,
          order_context: {
            symbol: market.symbol,
            mark_price: market.mark_price,
            bot_type: botType,
            direction,
            spacing_type: spacingType,
            lower_price: numLow,
            upper_price: numHigh,
            grid_count: numGrids,
            contracts_per_grid: numContracts,
            contract_value: market.contract_value,
            maker_fee_pct: market.maker_fee * 100,
            investment: numInvest,
            leverage,
            margin_mode: marginMode,
            stop_loss: numSL,
            take_profit: numTP,
            slippage_pct: numSlippage,
            profit_net_pct: Number(calc.profitNetPct.toFixed(4)),
            min_required_margin: Number(calc.minRequiredMargin.toFixed(2)),
            free_balance: wallet.free_balance,
          },
          history: chatMsgs.slice(-6).map((m) => ({ role: m.role, text: m.text })),
        }),
      })
      setChatMsgs((prev) => [...prev, { role: 'ai', text: res.answer, engine: res.engine, sources: res.web_sources || [] }])
    } catch (err: any) {
      setChatMsgs((prev) => [...prev, { role: 'ai', text: err?.message || 'AI assistant error', engine: 'error' }])
    } finally {
      setChatLoading(false)
    }
  }

  const handleApplyAiParams = () => {
    if (!aiResult) return
    const p = aiResult.params
    setBotType(p.bot_type)
    setDirection(p.direction)
    setSpacingType(p.spacing_type)
    setLowerPrice(String(p.lower_price))
    setUpperPrice(String(p.upper_price))
    setGridCount(String(p.grid_count))
    setLeverage(Math.min(p.leverage, market.max_leverage))
    setOpenInitialPosition(p.open_initial_position)
    if (p.stop_loss != null) setStopLoss(String(p.stop_loss))
    if (p.take_profit != null) setTakeProfit(String(p.take_profit))
    if (p.dca) {
      setBaseOrderSize(String(p.dca.base_order_size))
      setSafetyOrderSize(String(p.dca.safety_order_size))
      setMaxSafetyOrders(String(p.dca.max_safety_orders))
      setPriceDeviationPct(String(p.dca.price_deviation_pct))
      setStepScale(String(p.dca.step_scale))
      setVolumeScale(String(p.dca.volume_scale))
      setTakeProfitPct(String(p.dca.take_profit_pct))
      setStopLossPct(String(p.dca.stop_loss_pct))
      setRepeatCycles(p.dca.repeat_cycles)
    }
    if (p.adaptive) {
      setAtrPeriod(String(p.adaptive.atr_period))
      setVolInterval(p.adaptive.volatility_interval)
      setVolMultiplier(String(p.adaptive.volatility_multiplier))
      setMinSpacingPct(String(p.adaptive.min_grid_spacing_pct))
      setMaxSpacingPct(String(p.adaptive.max_grid_spacing_pct))
      setMaxActiveLevels(String(p.adaptive.max_active_grid_levels))
      setShiftThresholdPct(String(p.adaptive.shift_threshold_pct))
      setShiftCooldownSec(String(p.adaptive.shift_cooldown_sec))
      setMaxDrawdownPct(String(p.adaptive.max_drawdown_pct))
    }
    if (aiResult.budget_fit && !aiResult.budget_fit.fits_budget && aiResult.budget_fit.recommended_investment > 0) {
      setInvestment(String(Math.ceil(aiResult.budget_fit.recommended_investment)))
    }
    setAiThesis(aiResult.summary)
    setAiMonitorEnabled(true)
    setAiResult(null)
    toast.success('AI parameters & 30m Auto-Guard applied — review and click Create!')
  }

  const handleRunBacktest = async () => {
    setBacktestLoading(true)
    setBacktestRes(null)
    try {
      const res = await apiRequest<AdaptiveBacktestResult>('/api/bots/adaptive-infinity/backtest', {
        method: 'POST',
        body: JSON.stringify({
          symbol: market.symbol,
          scenario: backtestScenario,
          resolution: volInterval,
          investment: numInvest > 0 ? numInvest : 1000,
          leverage,
          grid_count: Math.min(100, Math.max(4, numGrids || 20)),
          max_active_grid_levels: parseInt(maxActiveLevels, 10) || 24,
          contracts_per_grid: numContracts,
          atr_period: parseInt(atrPeriod, 10) || 14,
          volatility_multiplier: parseFloat(volMultiplier) || 0.5,
          min_grid_spacing_pct: parseFloat(minSpacingPct) || 0.3,
          max_grid_spacing_pct: parseFloat(maxSpacingPct) || 3.0,
          shift_threshold_pct: parseFloat(shiftThresholdPct) || 1.0,
        }),
      })
      setBacktestRes(res)
      toast.success(`Backtest done (${res.scenario}): Net ${res.net_profit >= 0 ? '+' : ''}$${res.net_profit.toFixed(2)}`)
    } catch (err: any) {
      toast.error(err?.message || 'Backtest failed')
    } finally {
      setBacktestLoading(false)
    }
  }

  const handleConfirmCreate = async () => {
    setSubmitting(true)
    try {
      const payload = {
        symbol: market.symbol,
        bot_type: botType,
        direction: botType === 'futures_moon' ? 'long' : direction,
        lower_price: botType === 'futures_dca' ? 0 : numLow,
        upper_price: botType === 'futures_dca' ? 0 : numHigh,
        grid_count: numGrids,
        contracts_per_grid: numContracts,
        investment: numInvest,
        leverage,
        margin_mode: botType === 'cross_margin_grid' ? 'cross' : marginMode,
        spacing_type: botType === 'futures_moon' ? 'geometric' : spacingType,
        auto_reserve: autoReserve,
        open_initial_position: openInitialPosition,
        trigger_price: numTrigger,
        stop_loss: numSL,
        take_profit: numTP,
        max_loss_usd: maxLossUsd ? parseFloat(maxLossUsd) : null,
        slippage_pct: numSlippage,
        ai_monitor_enabled: aiMonitorEnabled,
        ai_thesis: aiThesis,
        queue_if_insufficient_funds: queueIfInsufficient,
        base_order_size: parseInt(baseOrderSize, 10) || 1,
        safety_order_size: parseInt(safetyOrderSize, 10) || 1,
        max_safety_orders: parseInt(maxSafetyOrders, 10) || 5,
        price_deviation_pct: parseFloat(priceDeviationPct) || 1.5,
        step_scale: parseFloat(stepScale) || 1.2,
        volume_scale: parseFloat(volumeScale) || 1.5,
        take_profit_pct: parseFloat(takeProfitPct) || 1.2,
        stop_loss_pct: stopLossPct ? parseFloat(stopLossPct) : null,
        repeat_cycles: repeatCycles,
        atr_period: parseInt(atrPeriod, 10) || 14,
        volatility_interval: volInterval,
        volatility_multiplier: parseFloat(volMultiplier) || 0.5,
        min_grid_spacing_pct: parseFloat(minSpacingPct) || 0.3,
        max_grid_spacing_pct: parseFloat(maxSpacingPct) || 3.0,
        max_active_grid_levels: parseInt(maxActiveLevels, 10) || 24,
        shift_threshold_pct: parseFloat(shiftThresholdPct) || 1.0,
        shift_cooldown_sec: parseInt(shiftCooldownSec, 10) || 300,
        max_drawdown_pct: parseFloat(maxDrawdownPct) || 20.0,
      }
      const res = await apiRequest<{
        id: string
        symbol: string
        status: string
        order_placement?: { placed: number; failed: number }
      }>('/api/bots', {
        method: 'POST',
        body: JSON.stringify(payload),
      })
      const placed = res.order_placement?.placed ?? 0
      const failed = res.order_placement?.failed ?? 0
      if (res.status === 'waiting_funds') {
        toast.info(`${res.symbol} queued (waiting for funds)`)
      } else if (settings?.trading_mode === 'live') {
        toast.success(`Placed ${placed} order(s) directly on Delta (${settings.env_label})${failed > 0 ? ` · ${failed} rejected` : ''}`)
      } else {
        toast.success(`Started ${BOT_TYPE_OPTIONS.find((x) => x.id === botType)?.name} on ${res.symbol} (${placed} simulated orders)`)
      }
      setConfirmOpen(false)
      onClose()
      navigate(`/bots/${res.id}`)
    } catch (err: any) {
      toast.error(err?.message || 'Failed to create bot')
    } finally {
      setSubmitting(false)
    }
  }

  const activeType = BOT_TYPE_OPTIONS.find((x) => x.id === botType)!

  return (
    <Modal
      open={true}
      onClose={onClose}
      title={`${market.symbol} — ${activeType.name}`}
      subtitle={activeType.desc}
      maxWidthClass="max-w-5xl"
    >
      <div className="p-4 sm:p-5 border-b border-border bg-[#131417]">
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
          {BOT_TYPE_OPTIONS.map((opt) => {
            const Icon = opt.icon
            const selected = botType === opt.id
            return (
              <button
                key={opt.id}
                type="button"
                onClick={() => selectBotType(opt.id)}
                className={`rounded-xl border p-3 text-left transition-colors ${
                  selected ? opt.color : 'border-border bg-card text-txt-primary hover:border-[#3A3C42]'
                }`}
              >
                <div className="flex items-center gap-2 font-bold text-xs">
                  <Icon className="w-4 h-4 shrink-0" />
                  <span className="truncate">{opt.name}</span>
                </div>
                <p className="text-[10px] text-txt-muted mt-1 leading-snug line-clamp-2">{opt.desc}</p>
              </button>
            )
          })}
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 divide-y lg:divide-y-0 lg:divide-x divide-border">
        {/* Left: Live Chart */}
        <div className="lg:col-span-6 p-5 space-y-4">
          <div className="flex items-center justify-between gap-2 flex-wrap">
            <div>
              <p className="text-[11px] uppercase tracking-wider text-txt-muted">Live Mark Price</p>
              <div className="flex items-baseline gap-2.5 mt-0.5">
                <span className="font-num text-2xl font-bold text-txt-primary">
                  ${fmtPrice(market.mark_price, market.tick_size)}
                </span>
                <span className={`font-num text-sm font-semibold ${market.change_24h >= 0 ? 'text-profit' : 'text-loss'}`}>
                  {fmtPct(market.change_24h)}
                </span>
              </div>
            </div>
            <div className="flex items-center gap-2.5">
              <div className="inline-flex bg-page border border-border rounded-lg p-0.5 text-[10px] font-semibold">
                {(['1m', '5m', '15m', '1h', '4h', '1d'] as const).map((tf) => (
                  <button
                    key={tf}
                    type="button"
                    onClick={() => setResolution(tf)}
                    className={`px-2 py-1 rounded ${resolution === tf ? 'bg-[#25262B] text-accent' : 'text-txt-muted'}`}
                  >
                    {tf}
                  </button>
                ))}
              </div>
              <label className="inline-flex items-center gap-1.5 text-xs text-txt-muted cursor-pointer">
                <input type="checkbox" checked={previewGrids} onChange={(e) => setPreviewGrids(e.target.checked)} className="accent-accent" />
                <span>Levels</span>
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
            height={300}
          />

          {botType === 'futures_dca' ? (
            <div className="rounded-xl bg-page border border-border p-3 space-y-2 max-h-44 overflow-y-auto">
              <p className="text-[11px] font-bold text-txt-primary">DCA Safety Order Ladder ({dcaCalc.totalContracts} total contracts)</p>
              <table className="w-full text-[11px] font-num">
                <thead className="text-txt-muted text-[10px]">
                  <tr>
                    <th className="text-left pb-1">Order</th>
                    <th className="text-right pb-1">Trigger</th>
                    <th className="text-right pb-1">Dev %</th>
                    <th className="text-right pb-1">Size</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border/50">
                  <tr>
                    <td className="py-1 text-profit font-semibold">Base</td>
                    <td className="text-right">${fmtPrice(market.mark_price, market.tick_size)}</td>
                    <td className="text-right">0.00%</td>
                    <td className="text-right">{baseOrderSize}</td>
                  </tr>
                  {dcaCalc.rows.map((r) => (
                    <tr key={r.level}>
                      <td className="py-1 text-txt-muted">SO #{r.level}</td>
                      <td className="text-right">${fmtPrice(r.px, market.tick_size)}</td>
                      <td className="text-right">{r.dev.toFixed(2)}%</td>
                      <td className="text-right">{r.qty}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="space-y-3">
              {/* Live Launch Capital Split Bar */}
              {levels.length > 0 && market.mark_price > 0 && (
                <div className="rounded-xl bg-page border border-border p-3.5 space-y-2">
                  <div className="flex items-center justify-between text-[11px] font-semibold">
                    <span className="text-txt-primary">Launch Capital Split (at ${fmtPrice(market.mark_price, market.tick_size)})</span>
                    <button
                      type="button"
                      onClick={() => setShowGuide((v) => !v)}
                      className="text-accent hover:text-accent-hover underline text-[10px]"
                    >
                      {showGuide ? 'Hide guide' : 'How it works'}
                    </button>
                  </div>
                  <div className="h-2.5 rounded-full overflow-hidden flex border border-border bg-[#212226]">
                    <div
                      className="bg-loss/75 transition-all"
                      style={{ width: `${calc.upperPct}%` }}
                      title={`${calc.aboveCount} upper SELL orders`}
                    />
                    <div
                      className="bg-profit/75 transition-all"
                      style={{ width: `${calc.lowerPct}%` }}
                      title={`${calc.belowCount} lower BUY orders`}
                    />
                  </div>
                  <div className="flex justify-between text-[10px] text-txt-muted font-num gap-2 flex-wrap">
                    <span>
                      <strong className="text-loss">{calc.aboveCount}</strong> upper SELLs ({calc.upperPct.toFixed(0)}%)
                      {direction === 'long' && openInitialPosition
                        ? ' — bought at launch'
                        : direction === 'neutral'
                        ? ' — short entries above'
                        : ''}
                    </span>
                    <span>
                      <strong className="text-profit">{calc.belowCount}</strong> lower BUYs ({calc.lowerPct.toFixed(0)}%)
                      {direction === 'short' && openInitialPosition
                        ? ' — shorted at launch'
                        : ' — USDT reserved'}
                    </span>
                  </div>
                  {calc.outOfRange && (
                    <div className="flex items-start gap-1.5 text-[10px] text-accent pt-1">
                      <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
                      <span>
                        Live price is outside range: {market.mark_price > numHigh ? '100% in USDT (above Upper Limit — waits for re-entry).' : '100% in token/BUY side (below Lower Limit — waits for rebound).'}
                      </span>
                    </div>
                  )}
                </div>
              )}

              <div className="rounded-xl bg-[#1C1D22] border border-border p-3.5 flex items-center justify-between">
                <div>
                  <p className="text-xs text-txt-muted">Profit per grid (after fees)</p>
                  <p className="text-[11px] font-num text-txt-muted mt-0.5">
                    gross {calc.profitGrossPct.toFixed(3)}% − 2×fee {calc.feeRoundTripPct.toFixed(3)}%
                  </p>
                </div>
                <span className={`font-num text-lg font-bold ${calc.profitNetPct > 0 ? 'text-profit' : 'text-loss'}`}>
                  {calc.profitNetPct >= 0 ? '+' : ''}
                  {calc.profitNetPct.toFixed(3)}%
                </span>
              </div>

              {showGuide && <GridMechanismCard compact />}
            </div>
          )}
        </div>

        {/* Right: Parameters */}
        <div className="lg:col-span-6 p-5 space-y-4">
          <div className="flex border-b border-border gap-4">
            <button onClick={() => setModeTab('customize')} className={`relative pb-2 text-sm font-semibold ${modeTab === 'customize' ? 'text-txt-primary' : 'text-txt-muted'}`}>
              Configure
              {modeTab === 'customize' && <span className="absolute left-0 right-0 bottom-0 h-[2px] bg-accent rounded-full" />}
            </button>
            <button onClick={() => setModeTab('copy')} className={`relative pb-2 text-sm font-semibold ${modeTab === 'copy' ? 'text-txt-primary' : 'text-txt-muted'}`}>
              Saved Strategies
              {modeTab === 'copy' && <span className="absolute left-0 right-0 bottom-0 h-[2px] bg-accent rounded-full" />}
            </button>
          </div>

          {modeTab === 'copy' ? (
            <div className="space-y-3">
              <div className="flex justify-between items-center">
                <span className="text-xs text-txt-muted">Apply a saved strategy</span>
                <button type="button" onClick={() => { setStrategyDraft(null); setStrategyModalOpen(true) }} className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-accent text-white text-[11px] font-bold">
                  <Plus className="w-3.5 h-3.5" /> Add Strategy
                </button>
              </div>
              {presets.map((p) => (
                <div key={p.id} className="rounded-xl border border-border bg-page p-3.5 space-y-2">
                  <div className="flex justify-between items-start gap-2">
                    <div>
                      <p className="text-sm font-bold text-txt-primary">{p.name}</p>
                      <p className="text-xs text-txt-muted">{p.description}</p>
                    </div>
                    <span className="text-[10px] uppercase font-bold px-2 py-0.5 rounded bg-accent/15 text-accent">{p.direction}</span>
                  </div>
                  <button
                    onClick={() => {
                      setDirection(p.direction === 'neutral' ? 'neutral' : p.direction === 'short' ? 'short' : 'long')
                      setLowerPrice(String(p.lower_price))
                      setUpperPrice(String(p.upper_price))
                      setGridCount(String(p.grid_count))
                      setContractsPerGrid(String(p.contracts_per_grid))
                      setLeverage(Math.min(p.leverage, market.max_leverage))
                      setMarginMode(p.margin_mode)
                      setModeTab('customize')
                      toast.info(`Loaded ${p.name}`)
                    }}
                    className="w-full py-1.5 rounded-lg bg-accent hover:bg-accent-hover text-white text-xs font-semibold"
                  >
                    Use Strategy
                  </button>
                </div>
              ))}
            </div>
          ) : (
            <div className="space-y-3.5">
              {/* Direction */}
              <div>
                <label className="block text-xs text-txt-muted mb-1.5">Direction</label>
                <div className={`grid gap-2 ${botType === 'futures_moon' ? 'grid-cols-1' : botType === 'futures_dca' || botType === 'adaptive_infinity_grid' ? 'grid-cols-2' : 'grid-cols-3'}`}>
                  {(botType === 'futures_moon' ? (['long'] as const) : botType === 'futures_dca' ? (['long', 'short'] as const) : botType === 'adaptive_infinity_grid' ? (['neutral'] as const) : (['long', 'short', 'neutral'] as const)).map((d) => (
                    <button
                      key={d}
                      type="button"
                      onClick={() => {
                        setDirection(d)
                        setOpenInitialPosition(d !== 'neutral')
                      }}
                      className={`py-2 rounded-lg border text-xs font-bold capitalize ${
                        direction === d
                          ? d === 'long'
                            ? 'bg-profit/15 border-profit text-profit'
                            : d === 'short'
                            ? 'bg-loss/15 border-loss text-loss'
                            : 'bg-accent/15 border-accent text-accent'
                          : 'bg-input border-border text-txt-muted'
                      }`}
                    >
                      {botType === 'futures_moon' ? 'Long Only (Macro Uptrend)' : d}
                    </button>
                  ))}
                </div>
              </div>

              {/* Universal AI Smart Parameters Bar (works for ALL 5 bot types!) */}
              <div className="space-y-2">
                {/* Goal-Based Quick Builder: How much to invest + Target % profit per grid -> exact range */}
                <div className="rounded-xl border border-accent/30 bg-page p-2.5 space-y-2">
                  <div className="flex items-center justify-between text-[11px]">
                    <span className="font-bold text-accent inline-flex items-center gap-1">
                      <Sparkles className="w-3.5 h-3.5" /> AI Goal Builder (Budget + Target %/Grid)
                    </span>
                    <span className="text-[10px] text-txt-muted">1-click apply</span>
                  </div>
                  <div className="grid grid-cols-12 gap-2 items-end">
                    <div className="col-span-4">
                      <label className="block text-[10px] text-txt-muted mb-0.5">Invest ($)</label>
                      <input type="number" min={1} step="any" value={goalInvest} onChange={(e) => setGoalInvest(e.target.value)} className="w-full h-8 px-2 rounded-lg bg-input border border-border font-num text-xs text-txt-primary" />
                    </div>
                    <div className="col-span-4">
                      <label className="block text-[10px] text-txt-muted mb-0.5">Target % / grid</label>
                      <input type="number" min={0.05} max={20} step="0.05" value={goalProfitPct} onChange={(e) => setGoalProfitPct(e.target.value)} className="w-full h-8 px-2 rounded-lg bg-input border border-border font-num text-xs text-txt-primary" />
                    </div>
                    <div className="col-span-4">
                      <button type="button" onClick={handleGoalPlan} disabled={goalLoading} className="w-full h-8 rounded-lg bg-accent hover:bg-accent-hover disabled:opacity-60 text-white text-[11px] font-bold inline-flex items-center justify-center gap-1">
                        {goalLoading ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : null}
                        {goalLoading ? 'Calc…' : 'Get Range'}
                      </button>
                    </div>
                  </div>
                  {goalRes?.plan && (
                    <div className="rounded-lg border border-border bg-card p-2.5 space-y-2 text-[11px]">
                      <div className="grid grid-cols-2 sm:grid-cols-4 gap-1.5 font-num">
                        <div><span className="font-sans text-[10px] text-txt-muted block">Range</span><strong className="text-txt-primary">{fmtPrice(goalRes.plan.lower_price, market.tick_size)}–{fmtPrice(goalRes.plan.upper_price, market.tick_size)}</strong></div>
                        <div><span className="font-sans text-[10px] text-txt-muted block">Grids / Dir</span><strong className="text-accent uppercase">{goalRes.plan.grid_count} · {goalRes.plan.direction}</strong></div>
                        <div><span className="font-sans text-[10px] text-txt-muted block">Net % / Grid</span><strong className="text-profit">+{goalRes.plan.actual_net_profit_pct}%</strong></div>
                        <div><span className="font-sans text-[10px] text-txt-muted block">Min Needed</span><strong className={goalRes.plan.fits_budget ? 'text-profit' : 'text-loss'}>${goalRes.plan.min_investment_required} {goalRes.plan.fits_budget ? '✓' : '↑'}</strong></div>
                      </div>
                      <p className="text-[11px] text-txt-muted leading-relaxed">{goalRes.explanation}</p>
                      <div className="flex gap-2">
                        <button type="button" onClick={handleApplyGoalPlan} className="flex-1 h-8 rounded-lg bg-accent hover:bg-accent-hover text-white font-bold text-xs">
                          Apply Range &amp; Settings
                        </button>
                        <button type="button" onClick={() => setGoalRes(null)} className="h-8 px-3 rounded-lg bg-page border border-border text-xs text-txt-muted">Dismiss</button>
                      </div>
                    </div>
                  )}
                </div>

                <button
                  type="button"
                  onClick={handleSmartParams}
                  disabled={smartLoading}
                  className="w-full h-9 rounded-lg bg-accent/15 hover:bg-accent/25 border border-accent/40 text-accent text-xs font-bold inline-flex items-center justify-center gap-1.5 disabled:opacity-60"
                >
                  {smartLoading ? (
                    <>
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      AI Researching {activeType.name} (1W–1M)…
                    </>
                  ) : (
                    <>
                      <Sparkles className="w-3.5 h-3.5" />
                      AI Smart parameters · Min Investment &amp; Range ({activeType.name})
                    </>
                  )}
                </button>
                {smartLoading && (
                  <div className="rounded-xl border border-accent/35 bg-accent/10 p-3 text-xs text-accent flex items-center gap-2">
                    <Loader2 className="w-4 h-4 animate-spin shrink-0" />
                    <span>Analyzing 30-day candles, news, web catalysts &amp; budget fit for your ${numInvest || 250} investment…</span>
                  </div>
                )}
                {aiResult && (
                  <div className="rounded-xl border border-accent/45 bg-page p-3.5 space-y-2.5 text-xs">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-bold text-accent inline-flex items-center gap-1.5">
                        <Sparkles className="w-3.5 h-3.5" />
                        {aiResult.engine === 'gemini_web_search' ? 'Gemini + Live Web Search' : aiResult.engine === 'gemini' ? 'Gemini AI' : 'Quant Engine (30d)'}
                        <span className="font-num text-[10px] px-1.5 py-0.5 rounded bg-accent/15 border border-accent/30">{aiResult.confidence}% conf</span>
                      </span>
                      <span className="font-num text-[10px] text-txt-muted">
                        {new Date(aiResult.generated_at).toLocaleString('en-IN', { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', hour12: true })}
                      </span>
                    </div>
                    <p className="text-[11px] text-txt-primary leading-relaxed">{aiResult.summary}</p>
                    {aiResult.budget_fit && (
                      <div className={`rounded-lg border p-2 grid grid-cols-2 sm:grid-cols-4 gap-1.5 font-num text-[10px] ${aiResult.budget_fit.fits_budget ? 'border-profit/40 bg-profit/10' : 'border-loss/40 bg-loss/10'}`}>
                        <div><span className="font-sans text-txt-muted block">Your Budget</span><strong className="text-txt-primary">{fmtUsd(aiResult.budget_fit.user_investment)}</strong></div>
                        <div><span className="font-sans text-txt-muted block">Min Needed</span><strong className={aiResult.budget_fit.fits_budget ? 'text-profit' : 'text-loss'}>{fmtUsd(aiResult.budget_fit.min_investment_required)} {aiResult.budget_fit.fits_budget ? '✓' : `(+${fmtUsd(aiResult.budget_fit.shortfall)})`}</strong></div>
                        <div><span className="font-sans text-txt-muted block">1 Level Margin</span><strong className="text-txt-primary">${aiResult.budget_fit.per_level_margin.toFixed(2)}</strong></div>
                        <div><span className="font-sans text-txt-muted block">Max Levels Fit</span><strong className="text-accent">{aiResult.budget_fit.max_affordable_levels} lvls</strong></div>
                      </div>
                    )}
                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-1.5 font-num text-[11px]">
                      <div className="bg-card border border-border rounded-lg p-2">
                        <span className="font-sans text-[10px] text-txt-muted block">Direction / Lev</span>
                        <span className={`uppercase font-bold ${aiResult.params.direction === 'long' ? 'text-profit' : aiResult.params.direction === 'short' ? 'text-loss' : 'text-accent'}`}>{aiResult.params.direction} · {aiResult.params.leverage}x</span>
                      </div>
                      <div className="bg-card border border-border rounded-lg p-2">
                        <span className="font-sans text-[10px] text-txt-muted block">{aiResult.params.dca ? 'DCA SOs / Dev' : aiResult.params.adaptive ? 'Adaptive Space' : 'Range / Grids'}</span>
                        <span className="text-txt-primary">
                          {aiResult.params.dca
                            ? `${aiResult.params.dca.max_safety_orders} SO · ${aiResult.params.dca.price_deviation_pct}%`
                            : aiResult.params.adaptive
                            ? `${aiResult.params.adaptive.min_grid_spacing_pct}%–${aiResult.params.adaptive.max_grid_spacing_pct}% · ${aiResult.params.adaptive.max_active_grid_levels}L`
                            : `${fmtPrice(aiResult.params.lower_price, market.tick_size)}–${fmtPrice(aiResult.params.upper_price, market.tick_size)} · ${aiResult.params.grid_count}`}
                        </span>
                      </div>
                      <div className="bg-card border border-border rounded-lg p-2">
                        <span className="font-sans text-[10px] text-txt-muted block">Instant Buy/Sell</span>
                        <span className="text-accent font-bold">
                          {aiResult.params.open_initial_position ? `${aiResult.launch_split.instant_margin_pct}% (~${aiResult.launch_split.contract_instant_contracts}c)` : '0%'}
                        </span>
                      </div>
                      <div className="bg-card border border-border rounded-lg p-2">
                        <span className="font-sans text-[10px] text-txt-muted block">SL / TP</span>
                        <span className="text-txt-primary">
                          <span className="text-loss">{aiResult.params.stop_loss ? fmtPrice(aiResult.params.stop_loss, market.tick_size) : '—'}</span>
                          {' / '}
                          <span className="text-profit">{aiResult.params.take_profit ? fmtPrice(aiResult.params.take_profit, market.tick_size) : '—'}</span>
                        </span>
                      </div>
                    </div>
                    <div className="space-y-1 text-[11px]">
                      <span className="text-[10px] uppercase font-bold text-txt-muted block">Decision basis:</span>
                      {aiResult.basis.map((b, i) => <p key={i} className="text-txt-primary">• {b}</p>)}
                    </div>
                    {aiResult.catalysts.length > 0 && (
                      <div className="space-y-0.5 text-[11px]">
                        <span className="text-[10px] uppercase font-bold text-profit block">Key 1W–1M Catalysts:</span>
                        {aiResult.catalysts.map((c, i) => <p key={i} className="text-txt-muted">• {c}</p>)}
                      </div>
                    )}
                    {aiResult.risks.length > 0 && (
                      <div className="space-y-0.5 text-[11px]">
                        <span className="text-[10px] uppercase font-bold text-loss block">Key Risks:</span>
                        {aiResult.risks.map((r, i) => <p key={i} className="text-txt-muted">• {r}</p>)}
                      </div>
                    )}
                    {aiResult.web_sources.length > 0 && (
                      <div className="flex flex-wrap gap-1.5 pt-0.5">
                        {aiResult.web_sources.map((s, i) => (
                          <a key={i} href={s.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-card border border-border text-[10px] text-txt-muted hover:text-accent max-w-[190px] truncate">
                            <span className="truncate">{s.title}</span><ExternalLink className="w-2.5 h-2.5 shrink-0" />
                          </a>
                        ))}
                      </div>
                    )}
                    <div className="flex gap-2 pt-1">
                      <button type="button" onClick={handleApplyAiParams} className="flex-1 h-9 rounded-lg bg-accent hover:bg-accent-hover text-white font-bold text-xs">
                        Apply AI Parameters
                      </button>
                      <button type="button" onClick={() => setAiResult(null)} className="h-9 px-3 rounded-lg bg-card border border-border text-xs text-txt-muted hover:text-txt-primary">
                        Dismiss
                      </button>
                    </div>
                  </div>
                )}
              </div>

              {botType === 'adaptive_infinity_grid' ? (
                <div className="space-y-2.5 rounded-xl bg-page border border-cyan-500/30 p-3">
                  <div className="flex items-center justify-between text-[11px] font-semibold text-cyan-400">
                    <span>Adaptive Volatility &amp; Infinity Shifting</span>
                    <span>ATR Dynamic Range</span>
                  </div>
                  <div className="grid grid-cols-3 gap-2">
                    <div>
                      <label className="block text-[10px] text-txt-muted mb-1">ATR Period</label>
                      <input type="number" min={3} max={100} value={atrPeriod} onChange={(e) => setAtrPeriod(e.target.value)} className="w-full h-8 px-2 rounded-lg bg-input border border-border font-num text-xs" />
                    </div>
                    <div>
                      <label className="block text-[10px] text-txt-muted mb-1">Vol Interval</label>
                      <select value={volInterval} onChange={(e) => setVolInterval(e.target.value as any)} className="w-full h-8 px-2 rounded-lg bg-input border border-border text-xs">
                        <option value="5m">5m</option>
                        <option value="15m">15m</option>
                        <option value="1h">1h</option>
                        <option value="4h">4h</option>
                        <option value="1d">1d</option>
                      </select>
                    </div>
                    <div>
                      <label className="block text-[10px] text-txt-muted mb-1">Vol Multiplier</label>
                      <input type="number" step="0.1" min="0.05" value={volMultiplier} onChange={(e) => setVolMultiplier(e.target.value)} className="w-full h-8 px-2 rounded-lg bg-input border border-border font-num text-xs" />
                    </div>
                  </div>
                  <div className="grid grid-cols-3 gap-2">
                    <div>
                      <label className="block text-[10px] text-txt-muted mb-1">Min Space %</label>
                      <input type="number" step="0.05" min="0.1" value={minSpacingPct} onChange={(e) => setMinSpacingPct(e.target.value)} className="w-full h-8 px-2 rounded-lg bg-input border border-border font-num text-xs" />
                    </div>
                    <div>
                      <label className="block text-[10px] text-txt-muted mb-1">Max Space %</label>
                      <input type="number" step="0.1" min="0.2" value={maxSpacingPct} onChange={(e) => setMaxSpacingPct(e.target.value)} className="w-full h-8 px-2 rounded-lg bg-input border border-border font-num text-xs" />
                    </div>
                    <div>
                      <label className="block text-[10px] text-txt-muted mb-1">Max Levels</label>
                      <input type="number" min={4} max={100} value={maxActiveLevels} onChange={(e) => setMaxActiveLevels(e.target.value)} className="w-full h-8 px-2 rounded-lg bg-input border border-border font-num text-xs" />
                    </div>
                  </div>
                  <div className="grid grid-cols-3 gap-2">
                    <div>
                      <label className="block text-[10px] text-txt-muted mb-1">Shift Thresh %</label>
                      <input type="number" step="0.1" min="0.1" value={shiftThresholdPct} onChange={(e) => setShiftThresholdPct(e.target.value)} className="w-full h-8 px-2 rounded-lg bg-input border border-border font-num text-xs" />
                    </div>
                    <div>
                      <label className="block text-[10px] text-txt-muted mb-1">Cooldown (s)</label>
                      <input type="number" min={10} value={shiftCooldownSec} onChange={(e) => setShiftCooldownSec(e.target.value)} className="w-full h-8 px-2 rounded-lg bg-input border border-border font-num text-xs" />
                    </div>
                    <div>
                      <label className="block text-[10px] text-txt-muted mb-1">Max DD %</label>
                      <input type="number" min={1} max={95} value={maxDrawdownPct} onChange={(e) => setMaxDrawdownPct(e.target.value)} className="w-full h-8 px-2 rounded-lg bg-input border border-border font-num text-xs" />
                    </div>
                  </div>
                  <div className="pt-1 border-t border-border/60 flex items-center gap-2">
                    <select value={backtestScenario} onChange={(e) => setBacktestScenario(e.target.value as any)} className="flex-1 h-8 px-2 rounded-lg bg-input border border-border text-xs">
                      <option value="historical">Historical Delta Candles</option>
                      <option value="uptrend">Stress: Strong Uptrend</option>
                      <option value="downtrend">Stress: Strong Downtrend</option>
                      <option value="sideways">Stress: Sideways</option>
                      <option value="high_volatility">Stress: High Volatility</option>
                      <option value="crash">Stress: Sudden Crash</option>
                      <option value="spike">Stress: Sudden Spike</option>
                    </select>
                    <button type="button" onClick={handleRunBacktest} disabled={backtestLoading} className="inline-flex items-center gap-1 h-8 px-3 rounded-lg bg-cyan-500/20 hover:bg-cyan-500/30 border border-cyan-500/40 text-cyan-300 text-xs font-bold">
                      <BarChart3 className="w-3.5 h-3.5" />
                      {backtestLoading ? 'Testing…' : 'Backtest'}
                    </button>
                  </div>
                  {backtestRes && (
                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-1.5 text-[10px] font-num bg-card border border-border rounded-lg p-2">
                      <div><span className="font-sans text-txt-muted block">Net Profit</span><strong className={backtestRes.net_profit >= 0 ? 'text-profit' : 'text-loss'}>{backtestRes.net_profit >= 0 ? '+' : ''}${backtestRes.net_profit.toFixed(2)} ({backtestRes.return_pct}%)</strong></div>
                      <div><span className="font-sans text-txt-muted block">Max Drawdown</span><strong className="text-loss">-{backtestRes.max_drawdown_pct}%</strong></div>
                      <div><span className="font-sans text-txt-muted block">Trades / Shifts</span><strong className="text-txt-primary">{backtestRes.num_trades} / {backtestRes.shift_count}</strong></div>
                      <div><span className="font-sans text-txt-muted block">Win / Fees</span><strong className="text-accent">{backtestRes.win_rate}% · ${backtestRes.trading_fees.toFixed(2)}</strong></div>
                    </div>
                  )}
                </div>
              ) : botType === 'futures_dca' ? (
                <div className="space-y-3">
                  <div className="grid grid-cols-3 gap-2">
                    <div>
                      <label className="block text-[11px] text-txt-muted mb-1">Base Order</label>
                      <input type="number" min={1} value={baseOrderSize} onChange={(e) => setBaseOrderSize(e.target.value)} className="w-full h-9 px-2.5 rounded-lg bg-input border border-border font-num text-xs text-txt-primary" />
                    </div>
                    <div>
                      <label className="block text-[11px] text-txt-muted mb-1">Safety Order</label>
                      <input type="number" min={1} value={safetyOrderSize} onChange={(e) => setSafetyOrderSize(e.target.value)} className="w-full h-9 px-2.5 rounded-lg bg-input border border-border font-num text-xs text-txt-primary" />
                    </div>
                    <div>
                      <label className="block text-[11px] text-txt-muted mb-1">Max SOs</label>
                      <input type="number" min={1} max={20} value={maxSafetyOrders} onChange={(e) => setMaxSafetyOrders(e.target.value)} className="w-full h-9 px-2.5 rounded-lg bg-input border border-border font-num text-xs text-txt-primary" />
                    </div>
                  </div>
                  <div className="grid grid-cols-3 gap-2">
                    <div>
                      <label className="block text-[11px] text-txt-muted mb-1">Deviation %</label>
                      <input type="number" step="0.1" min="0.1" value={priceDeviationPct} onChange={(e) => setPriceDeviationPct(e.target.value)} className="w-full h-9 px-2.5 rounded-lg bg-input border border-border font-num text-xs text-txt-primary" />
                    </div>
                    <div>
                      <label className="block text-[11px] text-txt-muted mb-1">Step Scale</label>
                      <input type="number" step="0.1" min="1" value={stepScale} onChange={(e) => setStepScale(e.target.value)} className="w-full h-9 px-2.5 rounded-lg bg-input border border-border font-num text-xs text-txt-primary" />
                    </div>
                    <div>
                      <label className="block text-[11px] text-txt-muted mb-1">Volume Scale</label>
                      <input type="number" step="0.1" min="1" value={volumeScale} onChange={(e) => setVolumeScale(e.target.value)} className="w-full h-9 px-2.5 rounded-lg bg-input border border-border font-num text-xs text-txt-primary" />
                    </div>
                  </div>
                  <div className="grid grid-cols-2 gap-2">
                    <div>
                      <label className="block text-[11px] text-txt-muted mb-1">Take-Profit Bounce (%)</label>
                      <input type="number" step="0.1" min="0.1" value={takeProfitPct} onChange={(e) => setTakeProfitPct(e.target.value)} className="w-full h-9 px-2.5 rounded-lg bg-input border border-profit/40 font-num text-xs text-profit" />
                    </div>
                    <div>
                      <label className="block text-[11px] text-txt-muted mb-1">Stop-Loss % (opt.)</label>
                      <input type="number" step="0.5" min="0.5" value={stopLossPct} onChange={(e) => setStopLossPct(e.target.value)} placeholder="—" className="w-full h-9 px-2.5 rounded-lg bg-input border border-border font-num text-xs text-txt-primary" />
                    </div>
                  </div>
                  <label className="inline-flex items-center gap-2 text-xs text-txt-primary cursor-pointer">
                    <input type="checkbox" checked={repeatCycles} onChange={(e) => setRepeatCycles(e.target.checked)} className="accent-accent" />
                    <span>Auto-repeat fresh DCA cycle after Take-Profit</span>
                  </label>
                </div>
              ) : (
                <>
                  <div>
                    <div className="flex justify-between items-center mb-1">
                      <label className="text-xs text-txt-muted">Price range (USD)</label>
                    </div>
                    <div className="grid grid-cols-2 gap-2">
                      <input type="number" step="any" value={lowerPrice} onChange={(e) => setLowerPrice(e.target.value)} placeholder="Low" className="h-9 px-3 rounded-lg bg-input border border-border font-num text-xs text-txt-primary" />
                      <input type="number" step="any" value={upperPrice} onChange={(e) => setUpperPrice(e.target.value)} placeholder="High" className="h-9 px-3 rounded-lg bg-input border border-border font-num text-xs text-txt-primary" />
                    </div>
                  </div>

                  <div className="grid grid-cols-3 gap-2">
                    <div>
                      <label className="block text-[11px] text-txt-muted mb-1">Grids (2–1000)</label>
                      <input type="number" min={2} max={1000} value={gridCount} onChange={(e) => setGridCount(e.target.value)} className="w-full h-9 px-2.5 rounded-lg bg-input border border-border font-num text-xs text-txt-primary" />
                    </div>
                    <div>
                      <label className="block text-[11px] text-txt-muted mb-1">Contracts / grid</label>
                      <input type="number" min={1} value={contractsPerGrid} onChange={(e) => setContractsPerGrid(e.target.value)} className="w-full h-9 px-2.5 rounded-lg bg-input border border-border font-num text-xs text-txt-primary" />
                    </div>
                    <div>
                      <label className="block text-[11px] text-txt-muted mb-1">Spacing</label>
                      <select value={spacingType} onChange={(e) => setSpacingType(e.target.value as any)} className="w-full h-9 px-2 rounded-lg bg-input border border-border text-xs text-txt-primary">
                        <option value="arithmetic">Arithmetic</option>
                        <option value="geometric">Geometric</option>
                      </select>
                    </div>
                  </div>
                </>
              )}

              {/* Investment + Slippage + Leverage */}
              <div className="grid grid-cols-3 gap-2">
                <div>
                  <label className="block text-[11px] text-txt-muted mb-1">Investment ($)</label>
                  <input type="number" min={0} step="any" value={investment} onChange={(e) => setInvestment(e.target.value)} className="w-full h-9 px-2.5 rounded-lg bg-input border border-border font-num text-xs text-txt-primary" />
                </div>
                <div>
                  <label className="block text-[11px] text-txt-muted mb-1">Slippage %</label>
                  <input type="number" step="0.01" min="0" max="5" value={slippagePct} onChange={(e) => setSlippagePct(e.target.value)} className="w-full h-9 px-2.5 rounded-lg bg-input border border-border font-num text-xs text-txt-primary" />
                </div>
                <div>
                  <label className="block text-[11px] text-txt-muted mb-1">Margin</label>
                  <select
                    value={botType === 'cross_margin_grid' ? 'cross' : marginMode}
                    disabled={botType === 'cross_margin_grid'}
                    onChange={(e) => setMarginMode(e.target.value as any)}
                    className="w-full h-9 px-2 rounded-lg bg-input border border-border text-xs text-txt-primary disabled:opacity-70"
                  >
                    <option value="isolated">Isolated</option>
                    <option value="cross">Cross (Shared)</option>
                  </select>
                </div>
              </div>

              <div>
                <div className="flex justify-between text-xs mb-1">
                  <span className="text-txt-muted">Leverage</span>
                  <span className="font-num font-bold text-accent">{leverage}x / {market.max_leverage}x</span>
                </div>
                <input type="range" min={1} max={market.max_leverage} step={1} value={leverage} onChange={(e) => setLeverage(parseInt(e.target.value, 10))} className="w-full accent-slider" />
              </div>

              {botType !== 'futures_dca' && (
                <label className="inline-flex items-center gap-2 text-[11px] text-txt-primary cursor-pointer">
                  <input
                    type="checkbox"
                    checked={direction === 'neutral' ? false : openInitialPosition}
                    disabled={direction === 'neutral'}
                    onChange={(e) => setOpenInitialPosition(e.target.checked)}
                    className="accent-accent"
                  />
                  <span>
                    {direction === 'neutral'
                      ? 'Neutral opens ZERO position at launch (buys below, sells above)'
                      : direction === 'short'
                      ? 'Open partial initial SHORT at launch for lower buy-back grids'
                      : 'Open partial initial BUY at launch for upper SELL grids (Pionex style)'}
                  </span>
                </label>
              )}

              {/* Stop-Loss / Take-Profit + AI Auto-Guard (30m) */}
              {botType !== 'futures_dca' && (
                <div className="grid grid-cols-2 gap-2">
                  <div>
                    <label className="block text-[11px] text-txt-muted mb-1">Stop-Loss (opt.)</label>
                    <input type="number" step="any" value={stopLoss} onChange={(e) => setStopLoss(e.target.value)} placeholder="—" className="w-full h-9 px-2.5 rounded-lg bg-input border border-loss/35 font-num text-xs text-txt-primary" />
                  </div>
                  <div>
                    <label className="block text-[11px] text-txt-muted mb-1">Take-Profit (opt.)</label>
                    <input type="number" step="any" value={takeProfit} onChange={(e) => setTakeProfit(e.target.value)} placeholder="—" className="w-full h-9 px-2.5 rounded-lg bg-input border border-profit/35 font-num text-xs text-txt-primary" />
                  </div>
                </div>
              )}

              <label className="flex items-start gap-2 rounded-lg border border-accent/30 bg-accent/5 p-2.5 text-[11px] cursor-pointer">
                <input
                  type="checkbox"
                  checked={aiMonitorEnabled}
                  onChange={(e) => setAiMonitorEnabled(e.target.checked)}
                  className="accent-accent mt-0.5"
                />
                <span className="text-txt-primary leading-relaxed">
                  <strong className="text-accent inline-flex items-center gap-1">
                    <ShieldCheck className="w-3.5 h-3.5" /> AI Auto-Guard (every 30 min)
                  </strong>{' '}
                  — Checks trade health &amp; major market-wide breaking news (ignores minor noise). Permitted to auto-stop &amp; close position ONLY on high-confidence (≥80%) market/sector sentiment reversal.
                </span>
              </label>

              {/* Wallet & Margin Allocation Breakdown */}
              <div className="rounded-xl bg-page border border-border p-3 space-y-1 text-xs">
                <div className="flex justify-between">
                  <span className="text-txt-muted">Full notional (low → high)</span>
                  <span className="font-num text-txt-primary">{fmtUsd(calc.fullRangeNotional)}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-txt-muted">Min money required</span>
                  <span className="font-num text-accent font-bold">{fmtUsd(calc.minRequiredMargin)}</span>
                </div>
                <div className="flex justify-between border-t border-border/60 pt-1">
                  <span className="text-txt-muted">Total wallet / Locked / Free</span>
                  <span className="font-num">
                    {fmtUsd(wallet.total_balance)} / <span className="text-loss">-{fmtUsd(wallet.locked_balance)}</span> / <span className={calc.insufficientFunds ? 'text-loss font-bold' : 'text-profit font-bold'}>{fmtUsd(wallet.free_balance)}</span>
                  </span>
                </div>
              </div>

              {calc.insufficientFunds && (
                <label className="flex items-start gap-2 rounded-lg border border-accent/40 bg-accent/10 p-2.5 text-xs text-accent cursor-pointer">
                  <input type="checkbox" checked={queueIfInsufficient} onChange={(e) => setQueueIfInsufficient(e.target.checked)} className="accent-accent mt-0.5" />
                  <span>Queue &amp; wait for funds (shortfall {fmtUsd(calc.shortfall)}). Will auto-start once funds are added.</span>
                </label>
              )}

              {calc.blockers.length > 0 && (
                <div className="rounded-lg border border-loss/35 bg-loss/10 p-2.5 space-y-1">
                  {calc.blockers.map((b, i) => (
                    <p key={i} className="text-xs text-loss flex items-start gap-1.5">
                      <ShieldAlert className="w-3.5 h-3.5 shrink-0 mt-0.5" />
                      <span>{b}</span>
                    </p>
                  ))}
                </div>
              )}

              <div
                className={`rounded-lg border px-3 py-2 text-xs font-semibold flex items-center justify-between ${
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
                <span className="font-num text-[10px] opacity-80">{badgeLabel}</span>
              </div>

              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => {
                    setStrategyDraft({
                      name: `${market.symbol} ${activeType.name}`,
                      symbol: market.symbol,
                      direction,
                      lower_price: numLow || market.mark_price * 0.95,
                      upper_price: numHigh || market.mark_price * 1.05,
                      grid_count: numGrids || 12,
                      contracts_per_grid: numContracts,
                      leverage,
                      margin_mode: botType === 'cross_margin_grid' ? 'cross' : marginMode,
                      slippage_pct: numSlippage,
                    })
                    setStrategyModalOpen(true)
                  }}
                  className="h-11 px-3 rounded-xl bg-[#25262B] border border-border text-xs font-semibold"
                  title="Save strategy"
                >
                  <BookmarkPlus className="w-4 h-4 text-accent" />
                </button>
                <button
                  onClick={() => setConfirmOpen(true)}
                  disabled={!calc.canCreate}
                  className="flex-1 h-11 rounded-xl bg-accent hover:bg-accent-hover disabled:opacity-45 text-white font-bold text-sm"
                >
                  Create {activeType.name}
                </button>
              </div>

              {/* Inline AI Order Assistant Q&A (Ask anything about this order on the same page!) */}
              <div className="rounded-xl border border-border bg-page overflow-hidden">
                <button
                  type="button"
                  onClick={() => setChatOpen((v) => !v)}
                  className="w-full px-3 py-2 flex items-center justify-between text-xs font-semibold text-txt-primary hover:bg-card/60"
                >
                  <span className="inline-flex items-center gap-1.5 text-accent">
                    <MessageSquare className="w-3.5 h-3.5" /> Ask AI anything about this order
                  </span>
                  <span className="text-[10px] text-txt-muted">{chatOpen ? 'Hide' : 'Open Chat'}</span>
                </button>
                {chatOpen && (
                  <div className="border-t border-border p-2.5 space-y-2">
                    <div className="flex flex-wrap gap-1.5">
                      {['Is this setup safe?', 'What if price drops 10%?', 'Long, Short or Neutral?'].map((q) => (
                        <button
                          key={q}
                          type="button"
                          onClick={() => handleAskOrderAi(q)}
                          className="text-[10px] px-2 py-1 rounded-full bg-card border border-border text-txt-muted hover:text-accent hover:border-accent/40"
                        >
                          {q}
                        </button>
                      ))}
                    </div>
                    {chatMsgs.length > 0 && (
                      <div className="max-h-44 overflow-y-auto space-y-2 pr-1">
                        {chatMsgs.map((m, i) => (
                          <div key={i} className={`rounded-lg px-2.5 py-2 text-[11px] leading-relaxed ${m.role === 'user' ? 'bg-accent/15 border border-accent/25 text-txt-primary ml-6' : 'bg-card border border-border text-txt-primary mr-4'}`}>
                            <span className="text-[9px] uppercase font-bold text-txt-muted block mb-0.5">
                              {m.role === 'user' ? 'You' : `AI (${m.engine || 'gemini'})`}
                            </span>
                            <p className="whitespace-pre-line">{m.text}</p>
                            {m.sources && m.sources.length > 0 && (
                              <div className="flex flex-wrap gap-1 mt-1.5">
                                {m.sources.map((s, si) => (
                                  <a key={si} href={s.url} target="_blank" rel="noreferrer" className="text-[9px] inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-page border border-border text-txt-muted hover:text-accent max-w-[160px] truncate">
                                    <span className="truncate">{s.title}</span><ExternalLink className="w-2 h-2 shrink-0" />
                                  </a>
                                ))}
                              </div>
                            )}
                          </div>
                        ))}
                        {chatLoading && (
                          <div className="text-[11px] text-accent inline-flex items-center gap-1.5 px-2">
                            <Loader2 className="w-3 h-3 animate-spin" /> Thinking…
                          </div>
                        )}
                      </div>
                    )}
                    <div className="flex gap-1.5">
                      <input
                        type="text"
                        value={chatInput}
                        onChange={(e) => setChatInput(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') {
                            e.preventDefault()
                            handleAskOrderAi()
                          }
                        }}
                        placeholder={`Ask about this ${market.symbol} order…`}
                        className="flex-1 h-8 px-2.5 rounded-lg bg-input border border-border text-xs text-txt-primary focus:outline-none focus:border-accent"
                      />
                      <button
                        type="button"
                        onClick={() => handleAskOrderAi()}
                        disabled={chatLoading || !chatInput.trim()}
                        className="h-8 px-3 rounded-lg bg-accent hover:bg-accent-hover disabled:opacity-45 text-white text-xs font-bold inline-flex items-center gap-1"
                      >
                        <Send className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      </div>

      {confirmOpen && (
        <div className="fixed inset-0 z-[70] flex items-center justify-center bg-black/80 p-4">
          <div className="bg-card border border-border rounded-2xl max-w-md w-full p-6 space-y-4">
            <div className="flex items-start gap-2.5">
              <Info className="w-5 h-5 text-accent shrink-0 mt-0.5" />
              <div>
                <h3 className="text-base font-bold text-txt-primary">Confirm {activeType.name}</h3>
                <p className="text-xs text-txt-muted">{badgeLabel}</p>
              </div>
            </div>
            <div className="rounded-xl bg-page border border-border p-3 text-xs space-y-1">
              <div className="flex justify-between"><span className="text-txt-muted">Symbol</span><span className="font-num font-bold">{market.symbol}</span></div>
              <div className="flex justify-between"><span className="text-txt-muted">Direction</span><span className="uppercase font-bold text-accent">{botType === 'futures_moon' ? 'LONG' : direction}</span></div>
              <div className="flex justify-between"><span className="text-txt-muted">Investment / Leverage</span><span className="font-num">{fmtUsd(numInvest)} · {leverage}x</span></div>
              <div className="flex justify-between"><span className="text-txt-muted">Slippage</span><span className="font-num">{numSlippage.toFixed(2)}%</span></div>
            </div>
            <div className="flex gap-2">
              <button onClick={() => setConfirmOpen(false)} className="flex-1 h-10 rounded-lg border border-border bg-input text-sm">Cancel</button>
              <button onClick={handleConfirmCreate} disabled={submitting} className="flex-1 h-10 rounded-lg bg-accent hover:bg-accent-hover text-white text-sm font-bold inline-flex items-center justify-center gap-1.5">
                <CheckCircle2 className="w-4 h-4" /> {submitting ? 'Creating…' : 'Confirm & Start'}
              </button>
            </div>
          </div>
        </div>
      )}

      <StrategyManagerModal open={strategyModalOpen} onClose={() => setStrategyModalOpen(false)} initialDraft={strategyDraft} onChanged={(next) => setPresets(next)} />
    </Modal>
  )
}
