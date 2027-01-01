export interface Market {
  id: number
  symbol: string
  name: string
  description: string
  contract_type?: 'perpetual_futures' | 'futures' | 'spot'
  category: 'crypto' | 'commodities' | 'stocks' | 'spot'
  is_rwa: boolean
  on_testnet?: boolean
  tags: string[]
  top_tag: string
  max_leverage: number
  default_leverage: number
  leverage_slider_values: number[]
  tick_size: number
  contract_value: number
  contract_unit_currency: string
  quoting_asset: string
  settling_asset: string
  maker_fee: number
  taker_fee: number
  initial_margin: number
  maintenance_margin: number
  mark_price: number
  last_price: number
  best_bid: number
  best_ask: number
  change_24h: number
  volume_24h: number
  funding_rate: number
  trading_status: string
  sort_priority: number
  is_favourite: boolean
  min_size: number
}

export interface MarketCounts {
  all: number
  rwa: number
  favourites: number
  crypto: number
  commodities: number
  stocks: number
  spot?: number
  futures?: number
}

export interface LiveTick {
  symbol: string
  mark_price: number
  last_price: number
  change_24h: number
  best_bid: number
  best_ask: number
  volume_24h: number
  funding_rate: number
  ts: number
}

export interface Candle {
  time: number
  open: number
  high: number
  low: number
  close: number
  volume: number
}

export interface AppSettings {
  trading_mode: 'paper' | 'live'
  testnet: boolean
  region: 'india' | 'global'
  active_endpoint: string
  active_ws_endpoint: string
  active_profile?: string
  keys_url?: string
  env_label: string
  badge_text: string
  api_key_masked: string
  has_keys: boolean
  has_hedge_short_keys?: boolean
  hedge_short_key_masked?: string
  saved_profiles?: Record<string, { has_keys: boolean; api_key_masked: string }>
  server_ip: string
  server_ipv6?: string
  force_ipv4?: boolean
  daily_max_loss: number
  max_api_failures: number
  default_slippage_pct: number
  auto_paused: boolean
  auto_pause_reason: string
  consecutive_api_failures: number
  paper_balance?: number
  paper_initial_balance?: number
}

export interface Preset {
  id: string
  name: string
  description: string
  symbol: string
  direction: 'long' | 'short' | 'neutral' | 'hedged'
  lower_price: number
  upper_price: number
  step_size: number
  grid_count: number
  contracts_per_grid: number
  leverage: number
  margin_mode: 'isolated' | 'cross'
  open_initial_position: boolean
  slippage_pct?: number
  trigger_price?: number | null
  stop_loss?: number | null
  take_profit?: number | null
  is_builtin?: boolean
}

export interface FinalReport {
  closed_at: string
  reason: string
  exit_price: number
  lower_price: number
  upper_price: number
  grid_count: number
  bot_mode: string
  long_realized_pnl: number
  short_realized_pnl: number
  total_realized_pnl: number
  unrealized_pnl: number
  trading_fees: number
  slippage_cost: number
  funding_fees: number
  net_pnl: number
  completed_trades: number
  restart_count: number
  cycle?: number
}

export type BotType = 'futures_grid' | 'cross_margin_grid' | 'futures_dca' | 'futures_moon' | 'adaptive_infinity_grid'

export interface CrossMarginPool {
  active_count: number
  long_count: number
  short_count: number
  neutral_count: number
  pool_total: number
  long_upnl: number
  short_upnl: number
  combined_upnl: number
  effective_equity: number
  buffer_pct: number
}

export interface WalletBreakdown {
  mode: string
  total_balance: number
  locked_balance: number
  free_balance: number
  available: number
  active_bots: { id: string; symbol: string; status: string; locked: number }[]
}

export interface BotSummary {
  id: string
  bot_type?: BotType
  name?: string
  symbol: string
  mode: 'paper' | 'live'
  testnet: boolean
  region: string
  direction: 'long' | 'short' | 'neutral' | 'hedged'
  spacing_type?: 'arithmetic' | 'geometric'
  bot_mode?: 'mode_a' | 'mode_b' | 'mode_c'
  lower_price: number
  upper_price: number
  grid_count: number
  step_size: number
  contracts_per_grid: number
  leverage: number
  margin_mode: 'isolated' | 'cross'
  open_initial_position: boolean
  slippage_pct?: number
  total_slippage_cost?: number
  trading_fees?: number
  funding_fees?: number
  full_range_notional?: number
  min_required_margin?: number
  reserved_margin?: number
  margin_used?: number
  allocated_margin: number
  extra_margin: number
  actual_investment: number
  grid_profit: number
  realized_pnl: number
  unrealized_pnl: number
  total_pnl: number
  net_pnl?: number
  fills_count: number
  restart_count?: number
  position_size: number
  entry_price: number
  liquidation_price: number | null
  long_size?: number
  long_entry_price?: number
  long_realized_pnl?: number
  long_unrealized_pnl?: number
  long_liq_price?: number | null
  short_size?: number
  short_entry_price?: number
  short_realized_pnl?: number
  short_unrealized_pnl?: number
  short_liq_price?: number | null
  mark_price: number
  trigger_price: number | null
  stop_loss: number | null
  take_profit: number | null
  max_position: number
  max_loss_usd?: number | null
  base_order_size?: number
  safety_order_size?: number
  max_safety_orders?: number
  safety_orders_filled?: number
  price_deviation_pct?: number
  step_scale?: number
  volume_scale?: number
  take_profit_pct?: number
  stop_loss_pct?: number | null
  dca_tp_price?: number | null
  repeat_cycles?: boolean
  status: 'running' | 'opening_position' | 'placing_grid' | 'closing' | 'waiting_trigger' | 'waiting_funds' | 'paused' | 'stopped' | 'error'
  status_reason?: string
  final_report?: FinalReport | null
  cycle_reports?: FinalReport[]
  ai_monitor_enabled?: boolean
  ai_thesis?: string
  ai_last_check_at?: string | null
  ai_last_verdict?: AiMonitorVerdict | null
  ai_monitor_history?: AiMonitorVerdict[]
  // Hybrid Adaptive Infinity Grid fields
  previous_lower_price?: number | null
  previous_upper_price?: number | null
  current_spacing_pct?: number
  current_atr?: number
  current_atr_pct?: number
  rolling_vol_pct?: number
  volatility_regime?: string
  shift_direction?: string
  shift_count?: number
  shift_history?: GridShiftRecord[]
  risk_events?: { code: string; message: string; timestamp: string }[]
  max_active_grid_levels?: number
  atr_period?: number
  volatility_interval?: string
  volatility_multiplier?: number
  min_grid_spacing_pct?: number
  max_grid_spacing_pct?: number
  shift_threshold_pct?: number
  shift_cooldown_sec?: number
  max_drawdown_pct?: number
  started_at: string
  stopped_at?: string | null
  tick_size: number
  contract_value: number
  maker_fee: number
}

export interface GridOrder {
  client_order_id: string
  exchange_order_id?: string | null
  bot_id: string
  symbol: string
  level_index: number
  leg?: 'L' | 'S'
  price: number
  side: 'buy' | 'sell'
  size: number
  filled_size: number
  reduce_only: boolean
  post_only: boolean
  status: 'open' | 'partial' | 'filled' | 'cancelled' | 'rejected'
  created_at: string
  updated_at: string
  reject_reason?: string
}

export interface BotFill {
  id: string
  bot_id: string
  symbol: string
  client_order_id: string
  side: 'buy' | 'sell'
  expected_price?: number
  price: number
  slippage_cost?: number
  size: number
  fee: number
  realized_pnl: number
  grid_profit_delta?: number | null
  paired_entry_price?: number | null
  level_index: number
  leg?: 'L' | 'S'
  timestamp: string
}

export interface PortfolioSnapshot {
  timestamp: string
  time: number
  grid_profit: number
  total_pnl: number
  running_count: number
}

export interface AiStatus {
  enabled: boolean
  model: string
  interval_minutes: number
  has_key: boolean
  gemini_api_key_masked: string
  last_scan_at: string | null
  last_engine: string
  last_error: string
  scanning: boolean
  unread_count: number
  high_unread_count: number
}

export interface AiAlert {
  id: string
  title: string
  summary: string
  category: 'crypto' | 'stocks' | 'rwa' | 'commodities'
  affected_symbols: string[]
  sentiment: 'bullish' | 'bearish' | 'neutral' | 'volatile'
  long_term_impact: 'high' | 'medium' | 'low'
  time_horizon: string
  bot_advice: string
  source_url: string
  pub_date: string
  engine: string
  read: boolean
  created_at: string
}

export interface RecommendationPick {
  symbol: string
  name: string
  category: 'crypto' | 'stocks' | 'commodities'
  is_rwa: boolean
  score: number
  risk_level: 'Low' | 'Medium' | 'High'
  horizon: string
  mark_price: number
  tick_size: number
  contract_value: number
  max_leverage: number
  maker_fee: number
  stats_30d: {
    low: number
    high: number
    swing_pct: number
    change_pct: number
    pos_in_range_pct: number
    efficiency_ratio: number
    daily_atr_pct: number
    volume_24h_m: number
    funding_8h_pct: number
    regime: string
    news_bias: string
    news_count: number
  }
  setup: {
    bot_type: BotType
    direction: 'long' | 'short' | 'neutral'
    spacing_type: 'arithmetic' | 'geometric' | 'dca'
    lower_price: number
    upper_price: number
    grid_count: number
    leverage: number
    margin_mode: 'isolated' | 'cross'
    stop_loss: number | null
    take_profit: number | null
    open_initial_position: boolean
    net_profit_per_grid_pct: number
    dca: {
      base_order_size: number
      safety_order_size: number
      max_safety_orders: number
      price_deviation_pct: number
      step_scale: number
      volume_scale: number
      take_profit_pct: number
      stop_loss_pct: number
      repeat_cycles: boolean
    } | null
  }
  reasons: string[]
  risks: string[]
}

export interface GridShiftRecord {
  id: string
  direction: string
  reason: string
  trigger_price: number
  previous_lower: number
  previous_upper: number
  new_lower: number
  new_upper: number
  spacing_pct: number
  atr: number
  volatility_regime: string
  cancelled_count: number
  placed_count: number
  timestamp: string
}

export interface AdaptiveBacktestResult {
  scenario: string
  bars: number
  start_price: number
  end_price: number
  price_change_pct: number
  gross_profit: number
  net_profit: number
  return_pct: number
  trading_fees: number
  funding_costs: number
  max_drawdown: number
  max_drawdown_pct: number
  win_rate: number
  num_trades: number
  shift_count: number
  final_position: number
  final_spacing_pct: number
  capital_utilization_pct: number
}

export interface AiMonitorVerdict {
  checked_at: string
  mark_price: number
  action: 'HOLD' | 'STOP_CLOSE'
  confidence: number
  impact_scope: 'market_wide' | 'sector' | 'minor' | 'none'
  reason: string
  key_signal: string
  engine: string
  web_sources?: { title: string; url: string }[]
  auto_stopped?: boolean
}

export interface AiSmartParamsResult {
  symbol: string
  mark_price: number
  horizon: string
  generated_at: string
  engine: string
  confidence: number
  summary: string
  params: {
    bot_type: BotType
    direction: 'long' | 'short' | 'neutral'
    spacing_type: 'arithmetic' | 'geometric'
    lower_price: number
    upper_price: number
    grid_count: number
    leverage: number
    stop_loss: number | null
    take_profit: number | null
    open_initial_position: boolean
    dca?: {
      base_order_size: number
      safety_order_size: number
      max_safety_orders: number
      price_deviation_pct: number
      step_scale: number
      volume_scale: number
      take_profit_pct: number
      stop_loss_pct: number
      repeat_cycles: boolean
    } | null
    adaptive?: {
      atr_period: number
      volatility_interval: '5m' | '15m' | '1h' | '4h' | '1d'
      volatility_multiplier: number
      min_grid_spacing_pct: number
      max_grid_spacing_pct: number
      max_active_grid_levels: number
      shift_threshold_pct: number
      shift_cooldown_sec: number
      max_drawdown_pct: number
    } | null
  }
  budget_fit?: {
    user_investment: number
    min_investment_required: number
    recommended_investment: number
    per_level_margin: number
    max_affordable_levels: number
    fits_budget: boolean
    shortfall: number
  }
  launch_split: {
    empty_level: number
    buys_below: number
    sells_above: number
    estimate_margin_used: number
    estimate_position_notional: number
    estimate_coin_qty: number
    contract_instant_contracts: number
    contract_instant_margin: number
    instant_margin_pct: number
    instant_level_pct: number
    min_pair_profit_pct: number
    liquidation_price: number | null
    liquidation_in_range: boolean
  }
  stats: Record<string, number>
  basis: string[]
  catalysts: string[]
  risks: string[]
  web_sources: { title: string; url: string }[]
}

export interface RecommendationsPayload {
  generated_at: string
  horizon: string
  summary: string
  summary_engine: string
  web_sources?: { title: string; url: string }[]
  total_scanned: number
  picks: RecommendationPick[]
}
