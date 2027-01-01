import { useEffect, useRef } from 'react'
import { snapshot, startPerf } from '../perf'

/** Ctrl+Shift+D. Writes straight into the DOM twice a second: no React state, so it cannot slow what it measures. */
export function DebugOverlay() {
  const box = useRef<HTMLPreElement>(null)
  useEffect(() => {
    startPerf(true)
    const id = setInterval(() => {
      const s = snapshot()
      if (box.current) box.current.textContent = [
        `animation frames/s   ${s.rafFps}`,
        `3D frames drawn/s    ${s.renderFps}`,
        `frame CPU ms         ${s.renderMsMean.toFixed(1)} mean, ${s.renderMsMax.toFixed(1)} max`,
        `longest freeze (5 s) ${s.worstGapMs.toFixed(0)} ms`,
        `long tasks (5 s)     ${s.longTasks}, longest ${s.longTaskMaxMs.toFixed(0)} ms`,
        `input latency max    ${s.inputLatencyMaxMs.toFixed(0)} ms`,
        `triangles ${s.triangles.toLocaleString()}   draw calls ${s.calls}`,
        `geometries ${s.geometries}   textures ${s.textures}   JS heap ${s.heapMB.toFixed(0)} MB`,
        `GPU  ${s.gpu || 'no 3D view open'}`,
        `API  ${s.webgl}`,
      ].join('\n')
    }, 500)
    return () => clearInterval(id)
  }, [])
  return <pre ref={box} data-testid="perf-overlay" className="bg-bg/90 border-cyan text-dense pointer-events-none fixed right-2 bottom-8 z-40 m-0 border p-2" />
}
