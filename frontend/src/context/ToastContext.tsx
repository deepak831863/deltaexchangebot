import React, { createContext, useCallback, useContext, useState } from 'react'
import { CheckCircle2, AlertCircle, Info, X } from 'lucide-react'

type ToastKind = 'success' | 'error' | 'info'

interface ToastItem {
  id: number
  kind: ToastKind
  message: string
}

interface ToastContextValue {
  push: (message: string, kind?: ToastKind) => void
  success: (message: string) => void
  error: (message: string) => void
  info: (message: string) => void
}

const ToastContext = createContext<ToastContextValue | null>(null)

let nextId = 1

export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([])

  const dismiss = useCallback((id: number) => {
    setItems((prev) => prev.filter((t) => t.id !== id))
  }, [])

  const push = useCallback((message: string, kind: ToastKind = 'info') => {
    const id = nextId++
    setItems((prev) => [...prev.slice(-4), { id, kind, message }])
    setTimeout(() => dismiss(id), 4500)
  }, [dismiss])

  const value: ToastContextValue = {
    push,
    success: (m) => push(m, 'success'),
    error: (m) => push(m, 'error'),
    info: (m) => push(m, 'info'),
  }

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div className="fixed bottom-4 right-4 z-[100] flex flex-col gap-2 max-w-sm w-full pointer-events-none px-4 sm:px-0">
        {items.map((t) => (
          <div
            key={t.id}
            className={`pointer-events-auto animate-fade-in-up flex items-start gap-2.5 px-3.5 py-3 rounded-lg border shadow-xl text-sm ${
              t.kind === 'success'
                ? 'bg-card border-profit/40 text-txt-primary'
                : t.kind === 'error'
                ? 'bg-card border-loss/40 text-txt-primary'
                : 'bg-card border-border text-txt-primary'
            }`}
          >
            {t.kind === 'success' && <CheckCircle2 className="w-4 h-4 text-profit shrink-0 mt-0.5" />}
            {t.kind === 'error' && <AlertCircle className="w-4 h-4 text-loss shrink-0 mt-0.5" />}
            {t.kind === 'info' && <Info className="w-4 h-4 text-accent shrink-0 mt-0.5" />}
            <span className="flex-1 leading-snug break-words">{t.message}</span>
            <button
              onClick={() => dismiss(t.id)}
              className="text-txt-muted hover:text-txt-primary shrink-0"
              aria-label="Dismiss"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  )
}

export function useToast() {
  const ctx = useContext(ToastContext)
  if (!ctx) throw new Error('useToast must be used within ToastProvider')
  return ctx
}
