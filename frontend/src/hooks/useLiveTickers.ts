import { useEffect, useRef, useState } from 'react'
import type { LiveTick } from '../types'

interface LiveTickersState {
  ticks: Record<string, LiveTick>
  flashes: Record<string, 'up' | 'down'>
  connected: boolean
  lastUpdate: number
}

export function useLiveTickers(enabled = true): LiveTickersState {
  const [ticks, setTicks] = useState<Record<string, LiveTick>>({})
  const [flashes, setFlashes] = useState<Record<string, 'up' | 'down'>>({})
  const [connected, setConnected] = useState(false)
  const [lastUpdate, setLastUpdate] = useState(0)
  const prevPricesRef = useRef<Record<string, number>>({})
  const flashTimerRef = useRef<number | null>(null)

  useEffect(() => {
    if (!enabled) return
    let closed = false
    let ws: WebSocket | null = null
    let retryTimer: number | null = null
    let backoff = 1000

    const connect = () => {
      if (closed) return
      const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
      const url = `${proto}//${window.location.host}/api/markets/stream`
      try {
        ws = new WebSocket(url)
      } catch {
        scheduleReconnect()
        return
      }

      ws.onmessage = (event) => {
        try {
          const msg = JSON.parse(event.data)
          if (typeof msg.connected === 'boolean') {
            setConnected(msg.connected)
          }
          if ((msg.type === 'snapshot' || msg.type === 'ticks') && msg.tickers) {
            const incoming = msg.tickers as Record<string, LiveTick>
            const newFlashes: Record<string, 'up' | 'down'> = {}
            for (const [sym, t] of Object.entries(incoming)) {
              const prev = prevPricesRef.current[sym]
              if (prev !== undefined && t.mark_price !== prev) {
                newFlashes[sym] = t.mark_price > prev ? 'up' : 'down'
              }
              prevPricesRef.current[sym] = t.mark_price
            }
            setTicks((prev) => ({ ...prev, ...incoming }))
            setLastUpdate(Date.now())
            if (Object.keys(newFlashes).length > 0) {
              setFlashes((prev) => ({ ...prev, ...newFlashes }))
              if (flashTimerRef.current) window.clearTimeout(flashTimerRef.current)
              flashTimerRef.current = window.setTimeout(() => setFlashes({}), 700)
            }
          }
        } catch {
          // ignore malformed frame
        }
      }

      ws.onopen = () => {
        backoff = 1000
      }

      ws.onclose = () => {
        setConnected(false)
        scheduleReconnect()
      }

      ws.onerror = () => {
        ws?.close()
      }
    }

    const scheduleReconnect = () => {
      if (closed) return
      retryTimer = window.setTimeout(() => {
        backoff = Math.min(10000, backoff * 1.5)
        connect()
      }, backoff)
    }

    connect()

    return () => {
      closed = true
      if (retryTimer) window.clearTimeout(retryTimer)
      if (flashTimerRef.current) window.clearTimeout(flashTimerRef.current)
      ws?.close()
    }
  }, [enabled])

  return { ticks, flashes, connected, lastUpdate }
}
