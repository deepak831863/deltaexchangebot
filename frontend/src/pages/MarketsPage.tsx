import { useCallback, useEffect, useState } from 'react'
import { Search, RefreshCw, Star, Layers, Sparkles, AlertCircle, Radio } from 'lucide-react'
import { apiRequest, fmtPct, fmtPrice } from '../api/client'
import type { Market, MarketCounts } from '../types'
import { useToast } from '../context/ToastContext'
import { useLiveTickers } from '../hooks/useLiveTickers'
import { GridCreateModal } from './GridCreateModal'
import { BulkRwaModal } from './BulkRwaModal'
import { GridMechanismCard } from '../components/GridMechanismCard'

type MarketTab = 'all' | 'rwa' | 'favourites' | 'crypto' | 'commodities' | 'stocks' | 'spot'

const TABS: { key: MarketTab; label: string }[] = [
  { key: 'all', label: 'All' },
  { key: 'rwa', label: 'RWA' },
  { key: 'favourites', label: 'Favourites' },
  { key: 'crypto', label: 'Crypto' },
  { key: 'commodities', label: 'Metals' },
  { key: 'stocks', label: 'Stocks' },
  { key: 'spot', label: 'Spot' },
]

export function MarketsPage() {
  const toast = useToast()
  const { ticks, flashes, connected: liveConnected } = useLiveTickers(true)

  const [tab, setTab] = useState<MarketTab>('all')
  const [search, setSearch] = useState('')
  const [markets, setMarkets] = useState<Market[]>([])
  const [counts, setCounts] = useState<MarketCounts>({
    all: 0,
    rwa: 0,
    favourites: 0,
    crypto: 0,
    commodities: 0,
    stocks: 0,
    spot: 0,
    futures: 0,
  })
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')
  const [envLabel, setEnvLabel] = useState('India')
  const [selectedSymbol, setSelectedSymbol] = useState<string | null>(null)
  const [bulkOpen, setBulkOpen] = useState(false)

  const loadMarkets = useCallback(
    async (force = false) => {
      if (force) setRefreshing(true)
      else setLoading(true)
      setError('')
      try {
        const params = new URLSearchParams({ tab, refresh: String(force) })
        if (search.trim()) params.set('search', search.trim())
        const res = await apiRequest<{
          markets: Market[]
          counts: MarketCounts
          env_label: string
          stale?: boolean
          error?: string
        }>(`/api/markets?${params.toString()}`)
        setMarkets(res.markets)
        setCounts(res.counts)
        setEnvLabel(res.env_label || 'India')
        if (res.stale && res.error) {
          toast.error(`Showing cached prices: ${res.error}`)
        }
      } catch (err: any) {
        setError(err?.message || 'Failed to load markets from Delta Exchange')
      } finally {
        setLoading(false)
        setRefreshing(false)
      }
    },
    [tab, search, toast]
  )

  useEffect(() => {
    const timer = setTimeout(() => {
      loadMarkets(false)
    }, search ? 180 : 0)
    return () => clearTimeout(timer)
  }, [tab, search, loadMarkets])

  const handleToggleFav = async (symbol: string) => {
    try {
      const res = await apiRequest<{ symbol: string; is_favourite: boolean }>(
        `/api/markets/${encodeURIComponent(symbol)}/favourite`,
        { method: 'POST' }
      )
      setMarkets((prev) => {
        const next = prev.map((m) =>
          m.symbol === symbol ? { ...m, is_favourite: res.is_favourite } : m
        )
        return tab === 'favourites' && !res.is_favourite
          ? next.filter((m) => m.symbol !== symbol)
          : next
      })
      setCounts((prev) => ({
        ...prev,
        favourites: Math.max(0, prev.favourites + (res.is_favourite ? 1 : -1)),
      }))
    } catch (err: any) {
      toast.error(err?.message || 'Could not update favourite')
    }
  }

  const getLiveMarket = (m: Market): Market => {
    const live = ticks[m.symbol.toUpperCase()]
    if (!live) return m
    return {
      ...m,
      mark_price: live.mark_price,
      last_price: live.last_price,
      change_24h: live.change_24h,
      best_bid: live.best_bid,
      best_ask: live.best_ask,
      funding_rate: live.funding_rate ?? m.funding_rate,
    }
  }

  const selectedMarketBase = selectedSymbol
    ? markets.find((m) => m.symbol === selectedSymbol) || null
    : null
  const selectedMarket = selectedMarketBase ? getLiveMarket(selectedMarketBase) : null

  return (
    <main className="max-w-[1440px] mx-auto px-4 sm:px-6 pt-8 pb-4 w-full">
      {/* Page Title */}
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-4 mb-6">
        <div>
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-3xl sm:text-4xl font-extrabold tracking-tight text-txt-primary">
              Futures Grid
            </h1>
            <span
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border text-[11px] font-semibold ${
                liveConnected
                  ? 'bg-profit/15 text-profit border-profit/30'
                  : 'bg-[#1D1E22] text-txt-muted border-border'
              }`}
            >
              <Radio className={`w-3.5 h-3.5 ${liveConnected ? 'animate-pulse' : ''}`} />
              <span>{liveConnected ? 'Live Prices' : 'Connecting feed…'}</span>
            </span>
          </div>
          <p className="text-sm sm:text-base text-txt-muted mt-1.5">
            Every Delta Exchange India market — Crypto, RWA, Stocks, Metals & Spot — streaming live prices and charts.
          </p>
        </div>

        <div className="flex items-center gap-2.5">
          {tab === 'rwa' && counts.rwa > 0 && (
            <button
              onClick={() => setBulkOpen(true)}
              className="inline-flex items-center gap-2 px-4 py-2.5 rounded-lg bg-accent hover:bg-accent-hover text-white font-semibold text-sm transition-colors"
            >
              <Layers className="w-4 h-4" />
              <span>Bulk create ({counts.rwa} RWA)</span>
            </button>
          )}
          <button
            onClick={() => loadMarkets(true)}
            disabled={refreshing}
            className="inline-flex items-center gap-2 px-3.5 py-2.5 rounded-lg bg-card border border-border hover:border-[#3A3C42] text-txt-primary text-sm font-medium transition-colors"
            title="Refresh live markets from Delta Exchange"
          >
            <RefreshCw className={`w-4 h-4 text-txt-muted ${refreshing ? 'animate-spin' : ''}`} />
            <span className="hidden sm:inline">Refresh</span>
          </button>
        </div>
      </div>

      {/* Search + Tabs Card */}
      <div className="bg-card border border-border rounded-2xl overflow-hidden">
        <div className="p-4 sm:p-5 border-b border-border flex flex-col lg:flex-row lg:items-center justify-between gap-4">
          {/* Tabs */}
          <div className="flex items-center gap-1 overflow-x-auto pb-1 lg:pb-0">
            {TABS.map((t) => {
              const active = tab === t.key
              const count = counts[t.key] ?? 0
              return (
                <button
                  key={t.key}
                  onClick={() => setTab(t.key)}
                  className={`relative px-3.5 py-2 text-sm font-semibold whitespace-nowrap transition-colors ${
                    active ? 'text-txt-primary' : 'text-txt-muted hover:text-txt-primary'
                  }`}
                >
                  <span>{t.label}</span>
                  <span
                    className={`ml-1.5 font-num text-[11px] px-1.5 py-0.5 rounded-md ${
                      active ? 'bg-accent/15 text-accent' : 'bg-[#212226] text-txt-muted'
                    }`}
                  >
                    {count}
                  </span>
                  {active && (
                    <span className="absolute left-2 right-2 bottom-0 h-[2px] rounded-full bg-accent" />
                  )}
                </button>
              )
            })}
          </div>

          {/* Search */}
          <div className="relative w-full lg:w-80 shrink-0">
            <Search className="w-4 h-4 text-txt-muted absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search symbol e.g. SLVON, BTC, GOOGL"
              className="w-full h-10 pl-10 pr-3.5 rounded-lg bg-input border border-border text-sm text-txt-primary placeholder:text-txt-muted focus:outline-none focus:border-accent"
            />
          </div>
        </div>

        {/* RWA Banner */}
        {tab === 'rwa' && (
          <div className="px-4 sm:px-5 py-3 bg-[#1A1B1F] border-b border-border flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs">
            <div className="flex items-center gap-2 text-txt-muted">
              <Sparkles className="w-4 h-4 text-accent shrink-0" />
              <span>
                Showing <span className="font-num text-txt-primary font-semibold">{counts.rwa}</span> live RWA markets (Stocks & Metals) returned dynamically by Delta Exchange ({envLabel}).
              </span>
            </div>
            <button
              onClick={() => setBulkOpen(true)}
              className="text-accent hover:text-accent-hover font-semibold whitespace-nowrap text-left sm:text-right"
            >
              Launch grid on all RWA markets →
            </button>
          </div>
        )}

        {/* Error state */}
        {error && (
          <div className="p-6 flex items-start gap-3 text-loss bg-loss/5 border-b border-border">
            <AlertCircle className="w-5 h-5 shrink-0 mt-0.5" />
            <div className="text-sm">
              <p className="font-semibold">Failed to load markets</p>
              <p className="text-xs opacity-90 mt-0.5">{error}</p>
            </div>
          </div>
        )}

        {/* Loading state */}
        {loading && markets.length === 0 ? (
          <div className="p-6 space-y-3">
            {Array.from({ length: 8 }).map((_, i) => (
              <div key={i} className="h-12 rounded-lg bg-[#1E1F24] animate-pulse" />
            ))}
          </div>
        ) : markets.length === 0 ? (
          <div className="py-16 px-4 text-center">
            <p className="text-txt-primary font-semibold text-base">
              {tab === 'favourites'
                ? 'No favourite markets yet'
                : 'No markets match your filter'}
            </p>
            <p className="text-txt-muted text-sm mt-1">
              {tab === 'favourites'
                ? 'Click the star icon next to any market to pin it here.'
                : 'Try clearing your search term or switching to the All tab.'}
            </p>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="border-b border-border text-[11px] uppercase tracking-wider text-txt-muted font-semibold bg-[#131417]">
                  <th className="py-3 pl-5 pr-2 w-10"></th>
                  <th className="py-3 px-3">Market</th>
                  <th className="py-3 px-3 hidden sm:table-cell">Badges</th>
                  <th className="py-3 px-3 text-right">Live Price</th>
                  <th className="py-3 px-3 text-right">24h Change</th>
                  <th className="py-3 px-3 text-right hidden md:table-cell">Maker / Taker</th>
                  <th className="py-3 pl-3 pr-5 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/70">
                {markets.map((baseM) => {
                  const m = getLiveMarket(baseM)
                  const pos = m.change_24h >= 0
                  const flash = flashes[m.symbol.toUpperCase()]
                  const isSpot = m.contract_type === 'spot'
                  const pricePrefix = m.quoting_asset === 'INR' ? '₹' : '$'
                  return (
                    <tr
                      key={m.symbol}
                      className="hover:bg-[#1B1C20] transition-colors group"
                    >
                      <td className="py-3.5 pl-5 pr-2">
                        <button
                          onClick={() => handleToggleFav(m.symbol)}
                          className="text-txt-muted hover:text-accent transition-colors"
                          aria-label={`Favourite ${m.symbol}`}
                        >
                          <Star
                            className={`w-4 h-4 ${
                              m.is_favourite ? 'fill-accent text-accent' : ''
                            }`}
                          />
                        </button>
                      </td>
                      <td className="py-3.5 px-3">
                        <div className="flex flex-col min-w-0">
                          <div className="flex items-center gap-2">
                            <span className="font-num font-bold text-sm text-txt-primary">
                              {m.symbol}
                            </span>
                            {isSpot ? (
                              <span className="sm:hidden text-[10px] px-1.5 py-0.5 rounded bg-profit/15 text-profit font-semibold">
                                SPOT
                              </span>
                            ) : (
                              <span className="sm:hidden font-num text-[10px] px-1.5 py-0.5 rounded bg-[#25262B] text-txt-muted">
                                {m.max_leverage}x
                              </span>
                            )}
                            {m.is_rwa && (
                              <span className="sm:hidden text-[10px] px-1.5 py-0.5 rounded bg-accent/15 text-accent font-semibold">
                                RWA
                              </span>
                            )}
                          </div>
                          <span className="text-xs text-txt-muted truncate max-w-[260px]">
                            {m.name}
                          </span>
                        </div>
                      </td>
                      <td className="py-3.5 px-3 hidden sm:table-cell">
                        <div className="flex items-center gap-1.5 flex-wrap">
                          {isSpot ? (
                            <span className="text-[11px] font-semibold px-2 py-0.5 rounded-md bg-profit/15 text-profit border border-profit/25">
                              SPOT
                            </span>
                          ) : (
                            <span className="font-num text-[11px] font-semibold px-2 py-0.5 rounded-md bg-[#232429] text-txt-primary border border-border">
                              {m.max_leverage}x
                            </span>
                          )}
                          {m.is_rwa && (
                            <span className="text-[11px] font-semibold px-2 py-0.5 rounded-md bg-accent/15 text-accent border border-accent/25">
                              RWA
                            </span>
                          )}
                          {m.category === 'commodities' && (
                            <span className="text-[11px] font-semibold px-2 py-0.5 rounded-md bg-[#2B261C] text-[#F2C97D] border border-[#F2C97D]/25">
                              Metal
                            </span>
                          )}
                          {m.category === 'stocks' && (
                            <span className="text-[11px] font-semibold px-2 py-0.5 rounded-md bg-[#1D2430] text-[#7FB3F5] border border-[#7FB3F5]/25">
                              Stock
                            </span>
                          )}
                          {m.on_testnet && (
                            <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-profit/10 text-profit border border-profit/20">
                              Testnet
                            </span>
                          )}
                          <span className="font-num text-[11px] px-2 py-0.5 rounded-md bg-[#1D1E22] text-txt-muted border border-border">
                            {(m.maker_fee * 100).toFixed(2)}%
                          </span>
                        </div>
                      </td>
                      <td
                        className={`py-3.5 px-3 text-right font-num text-sm font-medium whitespace-nowrap transition-colors duration-300 ${
                          flash === 'up'
                            ? 'text-profit'
                            : flash === 'down'
                            ? 'text-loss'
                            : 'text-txt-primary'
                        }`}
                      >
                        {pricePrefix}
                        {fmtPrice(m.mark_price, m.tick_size)}
                      </td>
                      <td
                        className={`py-3.5 px-3 text-right font-num text-sm font-medium whitespace-nowrap ${
                          pos ? 'text-profit' : 'text-loss'
                        }`}
                      >
                        {fmtPct(m.change_24h, 2, true)}
                      </td>
                      <td className="py-3.5 px-3 text-right font-num text-xs text-txt-muted hidden md:table-cell whitespace-nowrap">
                        {(m.maker_fee * 100).toFixed(3)}% / {(m.taker_fee * 100).toFixed(3)}%
                      </td>
                      <td className="py-3.5 pl-3 pr-5 text-right whitespace-nowrap">
                        <button
                          onClick={() => setSelectedSymbol(m.symbol)}
                          className="inline-flex items-center justify-center px-3.5 py-1.5 rounded-lg bg-accent hover:bg-accent-hover text-white font-semibold text-xs transition-colors"
                        >
                          {tab === 'rwa' ? 'Create grid' : 'Grid'}
                        </button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Clear visual explanation of Grid Trading mechanics */}
      <div className="mt-6">
        <GridMechanismCard />
      </div>

      {/* Grid Create Modal (receives live-updated market!) */}
      {selectedMarket && (
        <GridCreateModal
          market={selectedMarket}
          onClose={() => setSelectedSymbol(null)}
        />
      )}

      {/* Bulk RWA Modal */}
      {bulkOpen && (
        <BulkRwaModal
          open={bulkOpen}
          onClose={() => setBulkOpen(false)}
          rwaCount={counts.rwa}
        />
      )}
    </main>
  )
}
