import { useEffect, useRef } from 'react'
import {
  createChart,
  ColorType,
  LineStyle,
  type IChartApi,
  type ISeriesApi,
  type IPriceLine,
  type UTCTimestamp,
  type SeriesMarker,
} from 'lightweight-charts'
import type { Candle } from '../types'

interface ChartGridPreviewProps {
  candles: Candle[]
  gridLevels?: number[]
  showGrids?: boolean
  markPrice?: number
  livePrice?: number
  resolution?: string
  stopLoss?: number | null
  takeProfit?: number | null
  markers?: SeriesMarker<UTCTimestamp>[]
  height?: number
}

function resolutionToSeconds(res?: string): number {
  switch (res) {
    case '1m': return 60
    case '5m': return 300
    case '15m': return 900
    case '30m': return 1800
    case '4h': return 14400
    case '1d': return 86400
    case '1h':
    default: return 3600
  }
}

export function ChartGridPreview({
  candles,
  gridLevels = [],
  showGrids = true,
  markPrice,
  livePrice,
  resolution = '1h',
  stopLoss,
  takeProfit,
  markers = [],
  height = 300,
}: ChartGridPreviewProps) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const chartRef = useRef<IChartApi | null>(null)
  const seriesRef = useRef<ISeriesApi<'Candlestick'> | null>(null)
  const linesRef = useRef<IPriceLine[]>([])
  const lastCandleRef = useRef<Candle | null>(null)
  const liveLineRef = useRef<IPriceLine | null>(null)

  useEffect(() => {
    const el = containerRef.current
    if (!el) return

    const chart = createChart(el, {
      width: el.clientWidth,
      height,
      layout: {
        background: { type: ColorType.Solid, color: '#111214' },
        textColor: '#8B8D96',
        fontFamily: 'JetBrains Mono, ui-monospace, monospace',
        fontSize: 11,
      },
      grid: {
        vertLines: { color: '#1C1D21' },
        horzLines: { color: '#1C1D21' },
      },
      rightPriceScale: {
        borderColor: '#26272B',
      },
      timeScale: {
        borderColor: '#26272B',
        timeVisible: true,
        secondsVisible: false,
      },
      crosshair: {
        vertLine: { color: '#3A3C42', width: 1, style: LineStyle.Dashed },
        horzLine: { color: '#3A3C42', width: 1, style: LineStyle.Dashed },
      },
    })

    const series = chart.addCandlestickSeries({
      upColor: '#5CC98A',
      downColor: '#E05260',
      borderVisible: false,
      wickUpColor: '#5CC98A',
      wickDownColor: '#E05260',
    })

    chartRef.current = chart
    seriesRef.current = series

    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        if (entry.contentRect.width > 0) {
          chart.applyOptions({ width: entry.contentRect.width })
        }
      }
    })
    ro.observe(el)

    return () => {
      ro.disconnect()
      chart.remove()
      chartRef.current = null
      seriesRef.current = null
      linesRef.current = []
      liveLineRef.current = null
      lastCandleRef.current = null
    }
  }, [height])

  useEffect(() => {
    const series = seriesRef.current
    if (!series) return
    if (candles.length > 0) {
      series.setData(
        candles.map((c) => ({
          time: c.time as UTCTimestamp,
          open: c.open,
          high: c.high,
          low: c.low,
          close: c.close,
        }))
      )
      lastCandleRef.current = { ...candles[candles.length - 1] }
      if (markers.length > 0) {
        series.setMarkers([...markers].sort((a, b) => (a.time as number) - (b.time as number)))
      } else {
        series.setMarkers([])
      }
      chartRef.current?.timeScale().fitContent()
    }
  }, [candles, markers])

  // Real-time live candle update on every WebSocket price tick
  useEffect(() => {
    const series = seriesRef.current
    const px = livePrice && livePrice > 0 ? livePrice : 0
    if (!series || px <= 0 || !lastCandleRef.current) return

    const bucketSec = resolutionToSeconds(resolution)
    const nowBucket = Math.floor(Date.now() / 1000 / bucketSec) * bucketSec
    const cur = lastCandleRef.current

    let updated: Candle
    if (nowBucket > cur.time) {
      updated = {
        time: nowBucket,
        open: cur.close,
        high: Math.max(cur.close, px),
        low: Math.min(cur.close, px),
        close: px,
        volume: 0,
      }
    } else {
      updated = {
        ...cur,
        high: Math.max(cur.high, px),
        low: Math.min(cur.low, px),
        close: px,
      }
    }
    lastCandleRef.current = updated
    try {
      series.update({
        time: updated.time as UTCTimestamp,
        open: updated.open,
        high: updated.high,
        low: updated.low,
        close: updated.close,
      })
    } catch {
      // ignore if chart reset mid-update
    }

    // Update live mark price line
    if (liveLineRef.current) {
      try {
        series.removePriceLine(liveLineRef.current)
      } catch {
        // ignore
      }
      liveLineRef.current = null
    }
    liveLineRef.current = series.createPriceLine({
      price: px,
      color: '#ECEDEF',
      lineWidth: 1,
      lineStyle: LineStyle.Dotted,
      axisLabelVisible: true,
      title: 'Live',
    })
  }, [livePrice, resolution])

  useEffect(() => {
    const series = seriesRef.current
    if (!series) return
    for (const line of linesRef.current) {
      try {
        series.removePriceLine(line)
      } catch {
        // ignore stale lines
      }
    }
    linesRef.current = []

    if (showGrids && gridLevels.length > 0) {
      const maxDraw = 40
      const step = Math.max(1, Math.ceil(gridLevels.length / maxDraw))
      gridLevels.forEach((lvl, idx) => {
        if (idx !== 0 && idx !== gridLevels.length - 1 && idx % step !== 0) return
        const isEdge = idx === 0 || idx === gridLevels.length - 1
        const isBelow = markPrice ? lvl < markPrice : idx < gridLevels.length / 2
        const color = isEdge
          ? '#E87A33'
          : isBelow
          ? 'rgba(92, 201, 138, 0.45)'
          : 'rgba(224, 82, 96, 0.45)'
        linesRef.current.push(
          series.createPriceLine({
            price: lvl,
            color,
            lineWidth: isEdge ? 2 : 1,
            lineStyle: isEdge ? LineStyle.Solid : LineStyle.Dashed,
            axisLabelVisible: isEdge,
            title: idx === 0 ? 'Low' : idx === gridLevels.length - 1 ? 'High' : '',
          })
        )
      })
    }

    if (stopLoss && stopLoss > 0) {
      linesRef.current.push(
        series.createPriceLine({
          price: stopLoss,
          color: '#E05260',
          lineWidth: 2,
          lineStyle: LineStyle.Dotted,
          axisLabelVisible: true,
          title: 'SL',
        })
      )
    }

    if (takeProfit && takeProfit > 0) {
      linesRef.current.push(
        series.createPriceLine({
          price: takeProfit,
          color: '#5CC98A',
          lineWidth: 2,
          lineStyle: LineStyle.Dotted,
          axisLabelVisible: true,
          title: 'TP',
        })
      )
    }
  }, [gridLevels, showGrids, markPrice, stopLoss, takeProfit])

  return (
    <div className="relative rounded-xl overflow-hidden border border-border bg-page">
      <div ref={containerRef} style={{ height }} className="w-full" />
      {candles.length === 0 && (
        <div className="absolute inset-0 flex items-center justify-center text-xs text-txt-muted bg-page/80">
          Loading candlestick data…
        </div>
      )}
    </div>
  )
}
