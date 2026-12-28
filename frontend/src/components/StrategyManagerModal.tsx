import { useEffect, useState } from 'react'
import { Plus, Pencil, Trash2, BookmarkPlus, Save, X } from 'lucide-react'
import { Modal } from './Modal'
import { apiRequest } from '../api/client'
import type { Preset } from '../types'
import { useToast } from '../context/ToastContext'

interface StrategyManagerModalProps {
  open: boolean
  onClose: () => void
  onChanged?: (presets: Preset[]) => void
  initialDraft?: Partial<Preset> | null
}

const EMPTY_FORM = {
  name: '',
  description: '',
  symbol: 'BTCUSD',
  direction: 'long' as 'long' | 'short' | 'neutral' | 'hedged',
  lower_price: '',
  upper_price: '',
  grid_count: '12',
  contracts_per_grid: '1',
  leverage: '2',
  margin_mode: 'isolated' as 'isolated' | 'cross',
  slippage_pct: '0.05',
  open_initial_position: false,
  trigger_price: '',
  stop_loss: '',
  take_profit: '',
}

export function StrategyManagerModal({
  open,
  onClose,
  onChanged,
  initialDraft,
}: StrategyManagerModalProps) {
  const toast = useToast()
  const [presets, setPresets] = useState<Preset[]>([])
  const [loading, setLoading] = useState(true)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [showForm, setShowForm] = useState(false)
  const [saving, setSaving] = useState(false)
  const [form, setForm] = useState(EMPTY_FORM)

  const load = async () => {
    setLoading(true)
    try {
      const res = await apiRequest<{ presets: Preset[] }>('/api/presets')
      setPresets(res.presets || [])
      onChanged?.(res.presets || [])
    } catch (err: any) {
      toast.error(err?.message || 'Failed to load strategies')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    if (!open) return
    load()
    if (initialDraft) {
      setEditingId(null)
      setForm({
        name: initialDraft.name || '',
        description: initialDraft.description || '',
        symbol: initialDraft.symbol || 'BTCUSD',
        direction: initialDraft.direction || 'long',
        lower_price: initialDraft.lower_price ? String(initialDraft.lower_price) : '',
        upper_price: initialDraft.upper_price ? String(initialDraft.upper_price) : '',
        grid_count: String(initialDraft.grid_count || 12),
        contracts_per_grid: String(initialDraft.contracts_per_grid || 1),
        leverage: String(initialDraft.leverage || 2),
        margin_mode: initialDraft.margin_mode || 'isolated',
        slippage_pct: String(initialDraft.slippage_pct ?? 0.05),
        open_initial_position: Boolean(initialDraft.open_initial_position),
        trigger_price: initialDraft.trigger_price ? String(initialDraft.trigger_price) : '',
        stop_loss: initialDraft.stop_loss ? String(initialDraft.stop_loss) : '',
        take_profit: initialDraft.take_profit ? String(initialDraft.take_profit) : '',
      })
      setShowForm(true)
    } else {
      setShowForm(false)
      setEditingId(null)
    }
  }, [open, initialDraft])

  const startNew = () => {
    setEditingId(null)
    setForm(EMPTY_FORM)
    setShowForm(true)
  }

  const startEdit = (p: Preset) => {
    setEditingId(p.id)
    setForm({
      name: p.name,
      description: p.description || '',
      symbol: p.symbol,
      direction: p.direction,
      lower_price: String(p.lower_price),
      upper_price: String(p.upper_price),
      grid_count: String(p.grid_count),
      contracts_per_grid: String(p.contracts_per_grid),
      leverage: String(p.leverage),
      margin_mode: p.margin_mode,
      slippage_pct: String(p.slippage_pct ?? 0.05),
      open_initial_position: Boolean(p.open_initial_position),
      trigger_price: p.trigger_price ? String(p.trigger_price) : '',
      stop_loss: p.stop_loss ? String(p.stop_loss) : '',
      take_profit: p.take_profit ? String(p.take_profit) : '',
    })
    setShowForm(true)
  }

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault()
    const low = parseFloat(form.lower_price)
    const high = parseFloat(form.upper_price)
    if (!form.name.trim()) {
      toast.error('Enter a strategy name')
      return
    }
    if (!low || !high || high <= low) {
      toast.error('Upper price must be greater than lower price')
      return
    }
    setSaving(true)
    try {
      const payload = {
        name: form.name.trim(),
        description: form.description.trim(),
        symbol: form.symbol.trim().toUpperCase(),
        direction: form.direction,
        lower_price: low,
        upper_price: high,
        grid_count: parseInt(form.grid_count, 10) || 12,
        contracts_per_grid: parseInt(form.contracts_per_grid, 10) || 1,
        leverage: parseInt(form.leverage, 10) || 2,
        margin_mode: form.margin_mode,
        slippage_pct: Math.max(0, Math.min(5, parseFloat(form.slippage_pct) || 0)),
        open_initial_position: form.open_initial_position,
        trigger_price: form.trigger_price ? parseFloat(form.trigger_price) : null,
        stop_loss: form.stop_loss ? parseFloat(form.stop_loss) : null,
        take_profit: form.take_profit ? parseFloat(form.take_profit) : null,
      }
      if (editingId) {
        await apiRequest(`/api/presets/${editingId}`, {
          method: 'PUT',
          body: JSON.stringify(payload),
        })
        toast.success('Strategy updated')
      } else {
        await apiRequest('/api/presets', {
          method: 'POST',
          body: JSON.stringify(payload),
        })
        toast.success('Strategy saved!')
      }
      setShowForm(false)
      setEditingId(null)
      await load()
    } catch (err: any) {
      toast.error(err?.message || 'Could not save strategy')
    } finally {
      setSaving(false)
    }
  }

  const handleDelete = async (p: Preset) => {
    if (!window.confirm(`Delete strategy "${p.name}"?`)) return
    try {
      await apiRequest(`/api/presets/${p.id}`, { method: 'DELETE' })
      toast.success('Strategy deleted')
      await load()
    } catch (err: any) {
      toast.error(err?.message || 'Could not delete strategy')
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Saved Strategies"
      subtitle="Create, edit, and reuse grid bot strategies with custom slippage, range, leverage, and SL/TP."
      maxWidthClass="max-w-3xl"
    >
      <div className="p-5 space-y-5">
        <div className="flex items-center justify-between gap-3">
          <p className="text-xs text-txt-muted">
            {presets.length} strategy preset(s) available in Copy Strategy
          </p>
          {!showForm && (
            <button
              onClick={startNew}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-accent hover:bg-accent-hover text-white text-xs font-bold transition-colors"
            >
              <Plus className="w-4 h-4" />
              <span>Add Strategy</span>
            </button>
          )}
        </div>

        {showForm && (
          <form onSubmit={handleSave} className="rounded-xl border border-accent/35 bg-page p-4 space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold text-txt-primary flex items-center gap-2">
                <BookmarkPlus className="w-4 h-4 text-accent" />
                {editingId ? 'Edit Strategy' : 'New Strategy'}
              </h3>
              <button
                type="button"
                onClick={() => {
                  setShowForm(false)
                  setEditingId(null)
                }}
                className="text-txt-muted hover:text-txt-primary"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-[11px] text-txt-muted mb-1">Strategy Name *</label>
                <input
                  type="text"
                  required
                  value={form.name}
                  onChange={(e) => setForm({ ...form, name: e.target.value })}
                  placeholder="e.g. BTC Safe Long Scalper"
                  className="w-full h-9 px-3 rounded-lg bg-input border border-border text-sm text-txt-primary"
                />
              </div>
              <div>
                <label className="block text-[11px] text-txt-muted mb-1">Symbol *</label>
                <input
                  type="text"
                  required
                  value={form.symbol}
                  onChange={(e) => setForm({ ...form, symbol: e.target.value.toUpperCase() })}
                  placeholder="BTCUSD / SLVONUSD"
                  className="w-full h-9 px-3 rounded-lg bg-input border border-border font-num text-sm text-txt-primary"
                />
              </div>
            </div>

            <div>
              <label className="block text-[11px] text-txt-muted mb-1">Description</label>
              <input
                type="text"
                value={form.description}
                onChange={(e) => setForm({ ...form, description: e.target.value })}
                placeholder="Notes about when to use this strategy"
                className="w-full h-9 px-3 rounded-lg bg-input border border-border text-sm text-txt-primary"
              />
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
              <div>
                <label className="block text-[11px] text-txt-muted mb-1">Direction</label>
                <select
                  value={form.direction}
                  onChange={(e) => setForm({ ...form, direction: e.target.value as any })}
                  className="w-full h-9 px-2.5 rounded-lg bg-input border border-border text-xs text-txt-primary"
                >
                  <option value="long">Long</option>
                  <option value="short">Short</option>
                  <option value="neutral">Neutral</option>
                  <option value="hedged">Hedged (L+S)</option>
                </select>
              </div>
              <div>
                <label className="block text-[11px] text-txt-muted mb-1">Lower Price *</label>
                <input
                  type="number"
                  step="any"
                  required
                  value={form.lower_price}
                  onChange={(e) => setForm({ ...form, lower_price: e.target.value })}
                  className="w-full h-9 px-2.5 rounded-lg bg-input border border-border font-num text-xs text-txt-primary"
                />
              </div>
              <div>
                <label className="block text-[11px] text-txt-muted mb-1">Upper Price *</label>
                <input
                  type="number"
                  step="any"
                  required
                  value={form.upper_price}
                  onChange={(e) => setForm({ ...form, upper_price: e.target.value })}
                  className="w-full h-9 px-2.5 rounded-lg bg-input border border-border font-num text-xs text-txt-primary"
                />
              </div>
              <div>
                <label className="block text-[11px] text-txt-muted mb-1">Grids (2–1000)</label>
                <input
                  type="number"
                  min={2}
                  max={1000}
                  value={form.grid_count}
                  onChange={(e) => setForm({ ...form, grid_count: e.target.value })}
                  className="w-full h-9 px-2.5 rounded-lg bg-input border border-border font-num text-xs text-txt-primary"
                />
              </div>
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
              <div>
                <label className="block text-[11px] text-txt-muted mb-1">Contracts / grid</label>
                <input
                  type="number"
                  min={1}
                  value={form.contracts_per_grid}
                  onChange={(e) => setForm({ ...form, contracts_per_grid: e.target.value })}
                  className="w-full h-9 px-2.5 rounded-lg bg-input border border-border font-num text-xs text-txt-primary"
                />
              </div>
              <div>
                <label className="block text-[11px] text-txt-muted mb-1">Leverage</label>
                <input
                  type="number"
                  min={1}
                  max={200}
                  value={form.leverage}
                  onChange={(e) => setForm({ ...form, leverage: e.target.value })}
                  className="w-full h-9 px-2.5 rounded-lg bg-input border border-border font-num text-xs text-txt-primary"
                />
              </div>
              <div>
                <label className="block text-[11px] text-txt-muted mb-1">Margin Mode</label>
                <select
                  value={form.margin_mode}
                  onChange={(e) => setForm({ ...form, margin_mode: e.target.value as any })}
                  className="w-full h-9 px-2.5 rounded-lg bg-input border border-border text-xs text-txt-primary"
                >
                  <option value="isolated">Isolated</option>
                  <option value="cross">Cross</option>
                </select>
              </div>
              <div>
                <label className="block text-[11px] text-txt-muted mb-1">Slippage (%)</label>
                <input
                  type="number"
                  step="0.01"
                  min={0}
                  max={5}
                  value={form.slippage_pct}
                  onChange={(e) => setForm({ ...form, slippage_pct: e.target.value })}
                  className="w-full h-9 px-2.5 rounded-lg bg-input border border-border font-num text-xs text-txt-primary"
                />
              </div>
            </div>

            <div className="grid grid-cols-3 gap-3">
              <div>
                <label className="block text-[11px] text-txt-muted mb-1">Trigger (opt.)</label>
                <input
                  type="number"
                  step="any"
                  value={form.trigger_price}
                  onChange={(e) => setForm({ ...form, trigger_price: e.target.value })}
                  placeholder="—"
                  className="w-full h-9 px-2.5 rounded-lg bg-input border border-border font-num text-xs text-txt-primary"
                />
              </div>
              <div>
                <label className="block text-[11px] text-txt-muted mb-1">Stop-Loss (opt.)</label>
                <input
                  type="number"
                  step="any"
                  value={form.stop_loss}
                  onChange={(e) => setForm({ ...form, stop_loss: e.target.value })}
                  placeholder="—"
                  className="w-full h-9 px-2.5 rounded-lg bg-input border border-border font-num text-xs text-txt-primary"
                />
              </div>
              <div>
                <label className="block text-[11px] text-txt-muted mb-1">Take-Profit (opt.)</label>
                <input
                  type="number"
                  step="any"
                  value={form.take_profit}
                  onChange={(e) => setForm({ ...form, take_profit: e.target.value })}
                  placeholder="—"
                  className="w-full h-9 px-2.5 rounded-lg bg-input border border-border font-num text-xs text-txt-primary"
                />
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
              <label className="inline-flex items-center gap-2 text-xs text-txt-primary cursor-pointer">
                <input
                  type="checkbox"
                  checked={form.open_initial_position}
                  onChange={(e) => setForm({ ...form, open_initial_position: e.target.checked })}
                  className="accent-accent w-4 h-4"
                />
                <span>Open initial position</span>
              </label>

              <button
                type="submit"
                disabled={saving}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-accent hover:bg-accent-hover disabled:opacity-60 text-white text-xs font-bold"
              >
                <Save className="w-3.5 h-3.5" />
                <span>{saving ? 'Saving…' : editingId ? 'Update Strategy' : 'Save Strategy'}</span>
              </button>
            </div>
          </form>
        )}

        {/* List */}
        {loading ? (
          <div className="space-y-2.5">
            <div className="h-20 rounded-xl bg-[#1E1F24] animate-pulse" />
            <div className="h-20 rounded-xl bg-[#1E1F24] animate-pulse" />
          </div>
        ) : (
          <div className="space-y-3">
            {presets.map((p) => (
              <div
                key={p.id}
                className="rounded-xl border border-border bg-page p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3"
              >
                <div className="space-y-1 min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-bold text-txt-primary">{p.name}</span>
                    <span className="font-num text-[10px] px-2 py-0.5 rounded bg-accent/15 text-accent font-semibold uppercase">
                      {p.direction}
                    </span>
                    <span className="font-num text-[11px] px-2 py-0.5 rounded bg-[#232429] text-txt-primary">
                      {p.symbol}
                    </span>
                    {p.is_builtin && (
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-profit/15 text-profit font-semibold">
                        Built-in
                      </span>
                    )}
                  </div>
                  {p.description && <p className="text-xs text-txt-muted">{p.description}</p>}
                  <p className="font-num text-[11px] text-txt-muted">
                    {p.lower_price}–{p.upper_price} · {p.grid_count} grids · {p.contracts_per_grid}c · {p.leverage}x · {p.margin_mode} · Slippage {(p.slippage_pct ?? 0.05).toFixed(2)}%
                  </p>
                </div>

                <div className="flex items-center gap-1.5 shrink-0">
                  <button
                    onClick={() => startEdit(p)}
                    className="p-2 rounded-lg bg-[#232429] hover:bg-[#2F3138] border border-border text-txt-muted hover:text-txt-primary"
                    title="Edit strategy"
                  >
                    <Pencil className="w-3.5 h-3.5" />
                  </button>
                  {!p.is_builtin && (
                    <button
                      onClick={() => handleDelete(p)}
                      className="p-2 rounded-lg bg-loss/15 hover:bg-loss/25 border border-loss/35 text-loss"
                      title="Delete strategy"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </Modal>
  )
}
