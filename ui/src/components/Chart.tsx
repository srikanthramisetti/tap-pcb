import { useEffect, useRef } from 'react'
import uPlot from 'uplot'

const COLORS = ['#00f0ff', '#ffb000', '#7dff5a', '#b58cff', '#ff8a5c', '#5ab0ff', '#e4e8f5']

export type Line = { name: string; values: number[]; color?: string; dash?: boolean }

/** Dense time plot with the design tokens. All lines share x. */
export function Chart({ x, lines, xLabel, yLabel, height = 220, marks = [] }: {
  x: number[]; lines: Line[]; xLabel: string; yLabel: string; height?: number; marks?: { x: number; label: string }[]
}) {
  const host = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const el = host.current!
    const axis = { stroke: '#9aa3c0', grid: { stroke: '#262a44', width: 1 }, ticks: { stroke: '#262a44' }, font: '11px "IBM Plex Mono"', labelFont: '11px "Chakra Petch"' }
    const plot = new uPlot({
      width: el.clientWidth || 600, height,
      scales: { x: { time: false } },
      cursor: { points: { size: 6 } },
      axes: [{ ...axis, label: xLabel }, { ...axis, label: yLabel, size: 54 }],
      series: [{ label: xLabel }, ...lines.map((l, i) => ({
        label: l.name, stroke: l.color ?? COLORS[i % COLORS.length], width: 1.4, dash: l.dash ? [5, 4] : undefined,
        points: { show: false }, value: (_: uPlot, v: number | null) => (v == null ? '–' : v.toFixed(2)),
      }))],
      hooks: {
        draw: [(u) => {
          const ctx = u.ctx
          ctx.save()
          ctx.strokeStyle = '#ff2a6d'
          ctx.fillStyle = '#ff2a6d'
          ctx.font = `${11 * devicePixelRatio}px "Chakra Petch"`
          marks.forEach((m) => {
            const px = u.valToPos(m.x, 'x', true)
            ctx.setLineDash([3, 3])
            ctx.beginPath()
            ctx.moveTo(px, u.bbox.top)
            ctx.lineTo(px, u.bbox.top + u.bbox.height)
            ctx.stroke()
            ctx.fillText(m.label, px + 4, u.bbox.top + 12 * devicePixelRatio)
          })
          ctx.restore()
        }],
      },
    }, [x, ...lines.map((l) => l.values)] as uPlot.AlignedData, el)
    const resize = new ResizeObserver(() => plot.setSize({ width: el.clientWidth, height }))
    resize.observe(el)
    return () => { resize.disconnect(); plot.destroy() }
  }, [x, lines, xLabel, yLabel, height, marks])
  return <div ref={host} className="w-full min-w-0" />
}
