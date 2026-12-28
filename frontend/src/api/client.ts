export class ApiError extends Error {
  status: number
  detail: string
  constructor(status: number, detail: string) {
    super(detail)
    this.status = status
    this.detail = detail
  }
}

export async function apiRequest<T>(
  path: string,
  options: RequestInit = {}
): Promise<T> {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...((options.headers as Record<string, string>) || {}),
  }

  const res = await fetch(path, {
    ...options,
    headers,
    credentials: 'include',
  })

  if (!res.ok) {
    let detail = `Request failed (${res.status})`
    try {
      const data = await res.json()
      if (data?.detail) {
        detail = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail)
      } else if (data?.error) {
        detail = typeof data.error === 'string' ? data.error : JSON.stringify(data.error)
      }
    } catch {
      const txt = await res.text().catch(() => '')
      if (txt) detail = txt.slice(0, 300)
    }
    throw new ApiError(res.status, detail)
  }

  if (res.status === 204) {
    return {} as T
  }
  return res.json() as Promise<T>
}

export function fmtPrice(val: number | null | undefined, tickSize?: number): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '—'
  let decimals = 2
  if (tickSize && tickSize > 0) {
    const s = tickSize.toFixed(10).replace(/0+$/, '')
    const parts = s.split('.')
    decimals = parts.length > 1 ? Math.min(6, parts[1].length) : 0
  } else if (val > 0 && val < 0.01) {
    decimals = 6
  } else if (val > 0 && val < 1) {
    decimals = 4
  } else if (val >= 1000) {
    decimals = 2
  }
  return val.toLocaleString('en-US', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  })
}

export function fmtUsd(val: number | null | undefined, signed = false): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '—'
  const abs = Math.abs(val).toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })
  if (signed) {
    if (val > 0) return `+$${abs}`
    if (val < 0) return `-$${abs}`
  }
  return val < 0 ? `-$${abs}` : `$${abs}`
}

export function fmtPct(val: number | null | undefined, digits = 2, signed = true): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '—'
  const sign = signed && val > 0 ? '+' : ''
  return `${sign}${val.toFixed(digits)}%`
}

export function fmtDuration(startIso: string, endIso?: string | null): string {
  const start = new Date(startIso).getTime()
  const end = endIso ? new Date(endIso).getTime() : Date.now()
  if (!start || Number.isNaN(start)) return '—'
  const secs = Math.max(0, Math.floor((end - start) / 1000))
  const d = Math.floor(secs / 86400)
  const h = Math.floor((secs % 86400) / 3600)
  const m = Math.floor((secs % 3600) / 60)
  const s = secs % 60
  if (d > 0) return `${d}d ${h}h ${m}m`
  if (h > 0) return `${h}h ${m}m`
  if (m > 0) return `${m}m ${s}s`
  return `${s}s`
}
