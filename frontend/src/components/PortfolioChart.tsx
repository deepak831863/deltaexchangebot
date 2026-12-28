import { useEffect, useRef } from 'react'
import {
  createChart,
  ColorType,
  LineStyle,
  type UTCTimestamp,
} from 'lightweight-charts'
import type { PortfolioSnapshot } from '../types'

interface PortfolioChartProps {
  data: PortfolioSnapshot[]
  height?: number
}

export function PortfolioChart({ data, height = 240 }: PortfolioChartProps) {
  const containerRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    const el = containerRef.current
    if (!el || data.length === 0) return

    const latestTotal = data[data.length - 1]?.total_pnl ?? 0
    const isPositive = latestTotal >= 0

    const chart = createChart(el, {
      width: el.clientWidth,
      height,
      layout: {
        background: { type: ColorType.Solid, color: '#16171A' },
        textColor: '#8B8D96',
        fontFamily: 'JetBrains Mono, ui-monospace, monospace',
        fontSize: 11,
      },
      grid: {
        vertLines: { color: '#202126' },
        horzLines: { color: '#202126' },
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

    // Ensure strictly ascending unique timestamps
    const seen = new Set<number>()
    const clean = data
      .filter((d) => {
        if (seen.has(d.time)) return false
        seen.add(d.time)
        return true
      })
      .sort((a, b) => a.time - b.time)

    const totalArea = chart.addAreaSeries({
      lineColor: isPositive ? '#5CC98A' : '#E05260',
      topColor: isPositive ? 'rgba(92, 201, 138, 0.30)' : 'rgba(224, 82, 96, 0.05)',
      bottomColor: isPositive ? 'rgba(92, 201, 138, 0.02)' : 'rgba(224, 82, 96, 0.30)',
      lineWidth: 2,
      title: 'Total PnL',
    })

    const gridLine = chart.addLineSeries({
      color: '#E87A33',
      lineWidth: 2,
      title: 'Grid Profit',
    })

    totalArea.setData(clean.map((d) => ({ time: d.time as UTCTimestamp, value: d.total_pnl })))
    gridLine.setData(clean.map((d) => ({ time: d.time as UTCTimestamp, value: d.grid_profit })))
    chart.timeScale().fitContent()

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
    }
  }, [data, height])

  if (data.length === 0) {
    return (
      <div
        style={{ height }}
        className="flex flex-col items-center justify-center rounded-xl border border-dashed border-border text-txt-muted text-sm"
      >
        <p className="font-medium text-txt-primary">No profit history yet</p>
        <p className="text-xs mt-1">Create a paper or live bot to start recording portfolio PnL.</p>
      </div>
    )
  }

  return <div ref={containerRef} style={{ height }} className="w-full" />
}
