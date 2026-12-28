import { useCallback, useEffect, useState } from 'react'
import { RefreshCw, AlertCircle } from 'lucide-react'
import { apiRequest } from '../api/client'

type DeltaTab = 'orders' | 'positions' | 'fills' | 'history'

const DELTA_TABS: { key: DeltaTab; label: string }[] = [
  { key: 'orders', label: 'Open orders' },
  { key: 'positions', label: 'Positions' },
  { key: 'fills', label: 'Fills' },
  { key: 'history', label: 'Order history' },
]

export function DeltaOrdersPage() {
  const [tab, setTab] = useState<DeltaTab>('orders')
  const [rows, setRows] = useState<any[]>([])
  const [endpoint, setEndpoint] = useState<string>('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const res = await apiRequest<{ items: any[]; endpoint?: string }>(`/api/delta/${tab}`)
      setRows(res.items || [])
      setEndpoint(res.endpoint || '')
    } catch (err: any) {
      setRows([])
      setError(err?.message || 'Failed to load live data from Delta Exchange')
    } finally {
      setLoading(false)
    }
  }, [tab])

  useEffect(() => {
    load()
  }, [load])

  const isBotOrder = (r: any) => {
    const cid = String(r?.client_order_id || r?.meta_data?.client_order_id || '')
    return cid.startsWith('g')
  }

  return (
    <main className="max-w-[1440px] mx-auto px-4 sm:px-6 pt-8 pb-4 w-full space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-4">
        <div>
          <h1 className="text-3xl sm:text-4xl font-extrabold tracking-tight text-txt-primary">
            Delta Orders
          </h1>
          <p className="text-sm sm:text-base text-txt-muted mt-1.5">
            Live data pulled directly from your Delta account. Bot orders use client IDs starting with "g".
          </p>
          {endpoint && (
            <p className="text-xs font-num text-txt-muted mt-1">Endpoint: {endpoint}</p>
          )}
        </div>
        <button
          onClick={load}
          disabled={loading}
          className="inline-flex items-center gap-2 px-4 py-2.5 rounded-lg bg-card border border-border hover:border-[#3A3C42] text-sm font-medium text-txt-primary self-start sm:self-auto"
        >
          <RefreshCw className={`w-4 h-4 text-txt-muted ${loading ? 'animate-spin' : ''}`} />
          <span>Refresh</span>
        </button>
      </div>

      <div className="bg-card border border-border rounded-2xl overflow-hidden">
        <div className="px-5 py-3 border-b border-border flex items-center gap-2 overflow-x-auto">
          {DELTA_TABS.map((t) => (
            <button
              key={t.key}
              onClick={() => setTab(t.key)}
              className={`relative px-3 py-2 text-sm font-semibold whitespace-nowrap ${
                tab === t.key ? 'text-txt-primary' : 'text-txt-muted hover:text-txt-primary'
              }`}
            >
              {t.label}
              {tab === t.key && (
                <span className="absolute left-2 right-2 bottom-0 h-[2px] bg-accent rounded-full" />
              )}
            </button>
          ))}
        </div>

        {error && (
          <div className="m-5 rounded-xl border border-loss/40 bg-loss/10 p-4 flex items-start gap-3 text-loss text-sm">
            <AlertCircle className="w-5 h-5 shrink-0 mt-0.5" />
            <div className="min-w-0">
              <p className="font-semibold">Delta API Error</p>
              <p className="text-xs font-num mt-1 break-all whitespace-pre-wrap">{error}</p>
            </div>
          </div>
        )}

        {loading ? (
          <div className="p-6 space-y-3">
            <div className="h-12 rounded-lg bg-[#1E1F24] animate-pulse" />
            <div className="h-12 rounded-lg bg-[#1E1F24] animate-pulse" />
            <div className="h-12 rounded-lg bg-[#1E1F24] animate-pulse" />
          </div>
        ) : rows.length === 0 && !error ? (
          <div className="py-16 text-center text-sm text-txt-muted">
            No records returned for <span className="text-txt-primary font-medium">{tab}</span>.
          </div>
        ) : rows.length > 0 ? (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-[#131417] text-txt-muted uppercase text-[10px]">
                {tab === 'positions' ? (
                  <tr>
                    <th className="py-3 px-5">Symbol</th>
                    <th className="py-3 px-3 text-right">Size</th>
                    <th className="py-3 px-3 text-right">Entry Price</th>
                    <th className="py-3 px-3 text-right">Liq. Price</th>
                    <th className="py-3 px-5 text-right">Realized PnL</th>
                  </tr>
                ) : (
                  <tr>
                    <th className="py-3 px-5">Symbol</th>
                    <th className="py-3 px-3">Client ID</th>
                    <th className="py-3 px-3">Side</th>
                    <th className="py-3 px-3 text-right">Price</th>
                    <th className="py-3 px-3 text-right">Size</th>
                    <th className="py-3 px-5">State / Type</th>
                  </tr>
                )}
              </thead>
              <tbody className="divide-y divide-border/60 font-num">
                {rows.map((r, i) =>
                  tab === 'positions' ? (
                    <tr key={r.product_id || i}>
                      <td className="py-3 px-5 font-bold text-txt-primary">{r.product_symbol || r.symbol}</td>
                      <td className={`py-3 px-3 text-right font-bold ${Number(r.size) > 0 ? 'text-profit' : 'text-loss'}`}>
                        {r.size}
                      </td>
                      <td className="py-3 px-3 text-right">{r.entry_price ?? '—'}</td>
                      <td className="py-3 px-3 text-right text-accent">{r.liquidation_price ?? '—'}</td>
                      <td className="py-3 px-5 text-right">{r.realized_pnl ?? '0'}</td>
                    </tr>
                  ) : (
                    <tr key={r.id || i}>
                      <td className="py-3 px-5 font-bold text-txt-primary">{r.product_symbol || r.symbol || '—'}</td>
                      <td className="py-3 px-3">
                        <span className={isBotOrder(r) ? 'text-accent font-semibold' : 'text-txt-muted'}>
                          {r.client_order_id || '—'}
                        </span>
                      </td>
                      <td className={`py-3 px-3 uppercase font-bold ${r.side === 'buy' ? 'text-profit' : 'text-loss'}`}>
                        {r.side || '—'}
                      </td>
                      <td className="py-3 px-3 text-right">{r.limit_price || r.price || '—'}</td>
                      <td className="py-3 px-3 text-right">{r.size ?? '—'}</td>
                      <td className="py-3 px-5 font-sans text-txt-muted">
                        {r.state || r.order_type || r.role || '—'}
                      </td>
                    </tr>
                  )
                )}
              </tbody>
            </table>
          </div>
        ) : null}
      </div>
    </main>
  )
}
