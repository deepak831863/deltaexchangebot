import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Layers, AlertTriangle, CheckCircle2, XCircle } from 'lucide-react'
import { Modal } from '../components/Modal'
import { apiRequest, fmtPrice, fmtUsd } from '../api/client'
import { useToast } from '../context/ToastContext'

interface BulkPreviewItem {
  symbol: string
  name: string
  mark_price: number
  lower_price: number
  upper_price: number
  grid_count: number
  leverage: number
  margin_needed: number
  contracts_per_grid: number
}

interface BulkSkippedItem {
  symbol: string
  reason: string
}

interface BulkPreviewResponse {
  bots: BulkPreviewItem[]
  skipped: BulkSkippedItem[]
  total_margin_needed: number
  available_balance: number
  can_proceed: boolean
}

interface BulkRwaModalProps {
  open: boolean
  onClose: () => void
  rwaCount: number
  onCreated?: () => void
}

export function BulkRwaModal({ open, onClose, rwaCount, onCreated }: BulkRwaModalProps) {
  const toast = useToast()
  const navigate = useNavigate()

  const [direction, setDirection] = useState<'long' | 'short' | 'neutral'>('long')
  const [rangePct, setRangePct] = useState('5')
  const [gridCount, setGridCount] = useState('10')
  const [contractsPerGrid, setContractsPerGrid] = useState('1')
  const [leverage, setLeverage] = useState('2')
  const [marginMode, setMarginMode] = useState<'isolated' | 'cross'>('isolated')
  const [slippagePct, setSlippagePct] = useState('0.05')
  const [openInitialPosition, setOpenInitialPosition] = useState(false)

  const [preview, setPreview] = useState<BulkPreviewResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [creating, setCreating] = useState(false)

  const handlePreview = async () => {
    setLoading(true)
    try {
      const res = await apiRequest<BulkPreviewResponse>('/api/bots/bulk-rwa/preview', {
        method: 'POST',
        body: JSON.stringify({
          direction,
          range_pct: parseFloat(rangePct) || 5,
          grid_count: parseInt(gridCount, 10) || 10,
          contracts_per_grid: parseInt(contractsPerGrid, 10) || 1,
          leverage: parseInt(leverage, 10) || 2,
          margin_mode: marginMode,
          slippage_pct: Math.max(0, Math.min(5, parseFloat(slippagePct) || 0)),
          open_initial_position: openInitialPosition,
        }),
      })
      setPreview(res)
    } catch (err: any) {
      toast.error(err?.message || 'Failed to build bulk RWA preview')
    } finally {
      setLoading(false)
    }
  }

  const handleConfirm = async () => {
    if (!preview || !preview.can_proceed) return
    setCreating(true)
    try {
      const res = await apiRequest<{ created_count: number; skipped_count: number }>(
        '/api/bots/bulk-rwa/create',
        {
          method: 'POST',
          body: JSON.stringify({
            direction,
            range_pct: parseFloat(rangePct) || 5,
            grid_count: parseInt(gridCount, 10) || 10,
            contracts_per_grid: parseInt(contractsPerGrid, 10) || 1,
            leverage: parseInt(leverage, 10) || 2,
            margin_mode: marginMode,
            open_initial_position: openInitialPosition,
          }),
        }
      )
      toast.success(`Created ${res.created_count} RWA grid bots (${res.skipped_count} skipped)`)
      onCreated?.()
      onClose()
      navigate('/bots')
    } catch (err: any) {
      toast.error(err?.message || 'Bulk creation failed')
    } finally {
      setCreating(false)
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Bulk Create on RWA Markets"
      subtitle={`Create a grid bot on every active RWA perpetual market (${rwaCount} detected dynamically)`}
      maxWidthClass="max-w-4xl"
    >
      <div className="p-5 space-y-5">
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-6 gap-3">
          <div>
            <label className="block text-[11px] text-txt-muted mb-1">Direction</label>
            <select
              value={direction}
              onChange={(e) => setDirection(e.target.value as any)}
              className="w-full h-10 px-2.5 rounded-lg bg-input border border-border text-sm text-txt-primary"
            >
              <option value="long">Long</option>
              <option value="short">Short</option>
              <option value="neutral">Neutral</option>
            </select>
          </div>
          <div>
            <label className="block text-[11px] text-txt-muted mb-1">Range (± %)</label>
            <input
              type="number"
              step="0.5"
              min="1"
              max="50"
              value={rangePct}
              onChange={(e) => setRangePct(e.target.value)}
              className="w-full h-10 px-2.5 rounded-lg bg-input border border-border font-num text-sm text-txt-primary"
            />
          </div>
          <div>
            <label className="block text-[11px] text-txt-muted mb-1">Grids</label>
            <input
              type="number"
              min="2"
              max="200"
              value={gridCount}
              onChange={(e) => setGridCount(e.target.value)}
              className="w-full h-10 px-2.5 rounded-lg bg-input border border-border font-num text-sm text-txt-primary"
            />
          </div>
          <div>
            <label className="block text-[11px] text-txt-muted mb-1">Contracts / grid</label>
            <input
              type="number"
              min="1"
              value={contractsPerGrid}
              onChange={(e) => setContractsPerGrid(e.target.value)}
              className="w-full h-10 px-2.5 rounded-lg bg-input border border-border font-num text-sm text-txt-primary"
            />
          </div>
          <div>
            <label className="block text-[11px] text-txt-muted mb-1">Leverage</label>
            <input
              type="number"
              min="1"
              max="50"
              value={leverage}
              onChange={(e) => setLeverage(e.target.value)}
              className="w-full h-10 px-2.5 rounded-lg bg-input border border-border font-num text-sm text-txt-primary"
            />
          </div>
          <div>
            <label className="block text-[11px] text-txt-muted mb-1">Margin</label>
            <select
              value={marginMode}
              onChange={(e) => setMarginMode(e.target.value as any)}
              className="w-full h-10 px-2.5 rounded-lg bg-input border border-border text-sm text-txt-primary"
            >
              <option value="isolated">Isolated</option>
              <option value="cross">Cross</option>
            </select>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-4">
            <label className="inline-flex items-center gap-2 text-xs text-txt-primary cursor-pointer">
              <input
                type="checkbox"
                checked={openInitialPosition}
                onChange={(e) => setOpenInitialPosition(e.target.checked)}
                className="accent-accent w-4 h-4"
              />
              <span>Open initial position (default off)</span>
            </label>
            <label className="inline-flex items-center gap-2 text-xs text-txt-muted">
              <span>Slippage (%)</span>
              <input
                type="number"
                step="0.01"
                min="0"
                max="5"
                value={slippagePct}
                onChange={(e) => setSlippagePct(e.target.value)}
                className="w-20 h-8 px-2 rounded-lg bg-input border border-border font-num text-xs text-txt-primary"
              />
            </label>
          </div>
          <button
            onClick={handlePreview}
            disabled={loading}
            className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-[#25262B] hover:bg-[#2F3036] border border-border text-sm font-semibold text-txt-primary"
          >
            <Layers className="w-4 h-4 text-accent" />
            <span>{loading ? 'Calculating…' : 'Preview bots & margin'}</span>
          </button>
        </div>

        {preview && (
          <div className="space-y-4">
            {/* Totals */}
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <div className="rounded-xl bg-page border border-border p-3.5">
                <span className="text-xs text-txt-muted">Bots to create</span>
                <p className="font-num text-xl font-bold text-profit mt-0.5">{preview.bots.length}</p>
              </div>
              <div className="rounded-xl bg-page border border-border p-3.5">
                <span className="text-xs text-txt-muted">Total margin needed</span>
                <p
                  className={`font-num text-xl font-bold mt-0.5 ${
                    preview.can_proceed ? 'text-txt-primary' : 'text-loss'
                  }`}
                >
                  {fmtUsd(preview.total_margin_needed)}
                </p>
              </div>
              <div className="rounded-xl bg-page border border-border p-3.5">
                <span className="text-xs text-txt-muted">Available balance</span>
                <p className="font-num text-xl font-bold text-txt-primary mt-0.5">
                  {fmtUsd(preview.available_balance)}
                </p>
              </div>
            </div>

            {!preview.can_proceed && (
              <div className="rounded-xl border border-loss/40 bg-loss/10 p-3 flex items-center gap-2 text-xs text-loss">
                <AlertTriangle className="w-4 h-4 shrink-0" />
                <span>Insufficient balance to fund all RWA bots. Reduce contracts/grids or raise leverage.</span>
              </div>
            )}

            {/* Preview table */}
            <div className="rounded-xl border border-border overflow-hidden max-h-64 overflow-y-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-[#131417] text-txt-muted uppercase text-[10px] sticky top-0">
                  <tr>
                    <th className="py-2.5 px-3">Symbol</th>
                    <th className="py-2.5 px-3 text-right">Mark</th>
                    <th className="py-2.5 px-3 text-right">Range (±{rangePct}%)</th>
                    <th className="py-2.5 px-3 text-right">Lev</th>
                    <th className="py-2.5 px-3 text-right">Margin</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border/60">
                  {preview.bots.map((b) => (
                    <tr key={b.symbol}>
                      <td className="py-2 px-3 font-num font-semibold text-txt-primary">{b.symbol}</td>
                      <td className="py-2 px-3 text-right font-num">${fmtPrice(b.mark_price)}</td>
                      <td className="py-2 px-3 text-right font-num text-txt-muted">
                        {fmtPrice(b.lower_price)} – {fmtPrice(b.upper_price)}
                      </td>
                      <td className="py-2 px-3 text-right font-num">{b.leverage}x</td>
                      <td className="py-2 px-3 text-right font-num text-txt-primary">{fmtUsd(b.margin_needed)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {preview.skipped.length > 0 && (
              <div className="rounded-xl border border-border bg-page p-3.5 space-y-1.5">
                <p className="text-xs font-semibold text-txt-primary flex items-center gap-1.5">
                  <XCircle className="w-4 h-4 text-loss" />
                  Skipped markets ({preview.skipped.length})
                </p>
                <div className="max-h-28 overflow-y-auto space-y-1 text-xs">
                  {preview.skipped.map((s) => (
                    <div key={s.symbol} className="flex justify-between gap-3">
                      <span className="font-num text-txt-primary">{s.symbol}</span>
                      <span className="text-txt-muted text-right">{s.reason}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            <div className="flex justify-end gap-2.5 pt-2">
              <button
                onClick={onClose}
                className="px-4 py-2.5 rounded-lg border border-border bg-input text-sm font-medium text-txt-primary"
              >
                Cancel
              </button>
              <button
                onClick={handleConfirm}
                disabled={!preview.can_proceed || preview.bots.length === 0 || creating}
                className="inline-flex items-center gap-2 px-5 py-2.5 rounded-lg bg-accent hover:bg-accent-hover disabled:opacity-45 text-white text-sm font-bold"
              >
                <CheckCircle2 className="w-4 h-4" />
                <span>{creating ? 'Creating…' : `Confirm & Create ${preview.bots.length} Bots`}</span>
              </button>
            </div>
          </div>
        )}
      </div>
    </Modal>
  )
}
