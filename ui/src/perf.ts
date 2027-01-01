// Frame and main-thread measurements for the debug overlay (Ctrl+Shift+D) and the performance test.
// Nothing here runs per frame in React: the numbers sit in plain arrays and are read on demand.
const WINDOW_MS = 5000

type Sample = [number, number]            // [time, value]
const keep = (a: Sample[], now: number) => { while (a.length && a[0][0] < now - WINDOW_MS) a.shift() }

export const perf = {
  gaps: [] as Sample[],                   // time between animation frames: a gap of 300 ms is a 300 ms freeze
  renders: [] as Sample[],                // CPU time of each gl.render
  long: [] as Sample[],                   // main-thread tasks over 50 ms (PerformanceObserver 'longtask')
  events: [] as Sample[],                 // input latency: pointer/key event to the next paint (Event Timing)
  triangles: 0, calls: 0, geometries: 0, textures: 0,
  gpu: '' as string, vendor: '' as string, webgl: '' as string,
  running: false,
}

let observing = false, framing = false

/** Starts the two PerformanceObservers (passive) and, only when asked, the animation-frame loop. The loop wakes the page
 *  every frame, so it runs only while the overlay is open or a test asks for it: the view otherwise draws on demand. */
export function startPerf(frames = false) {
  if (frames && !framing) {
    framing = true
    perf.running = true
    let last = performance.now()
    const tick = (t: number) => {
      perf.gaps.push([t, t - last])
      last = t
      keep(perf.gaps, t)
      requestAnimationFrame(tick)
    }
    requestAnimationFrame(tick)
  }
  if (observing) return
  observing = true
  const watch = (type: string, into: Sample[], pick: (e: PerformanceEntry) => number, extra: PerformanceObserverInit = {}) => {
    try {
      new PerformanceObserver((list) => list.getEntries().forEach((e) => { into.push([e.startTime, pick(e)]); keep(into, performance.now()) }))
        .observe({ type, buffered: false, ...extra })
    } catch { /* this WebView2 version does not report the entry type */ }
  }
  watch('longtask', perf.long, (e) => e.duration)
  watch('event', perf.events, (e) => e.duration, { durationThreshold: 16 } as PerformanceObserverInit)
}

export function recordRender(ms: number, info: { render: { triangles: number; calls: number }; memory: { geometries: number; textures: number } }) {
  const now = performance.now()
  perf.renders.push([now, ms])
  keep(perf.renders, now)
  perf.triangles = info.render.triangles
  perf.calls = info.render.calls
  perf.geometries = info.memory.geometries
  perf.textures = info.memory.textures
}

export function setGpu(gl: WebGLRenderingContext | WebGL2RenderingContext) {
  const ext = gl.getExtension('WEBGL_debug_renderer_info')
  perf.gpu = ext ? String(gl.getParameter(ext.UNMASKED_RENDERER_WEBGL)) : String(gl.getParameter(gl.RENDERER))
  perf.vendor = ext ? String(gl.getParameter(ext.UNMASKED_VENDOR_WEBGL)) : String(gl.getParameter(gl.VENDOR))
  perf.webgl = String(gl.getParameter(gl.VERSION))
}

/** Renderer names that mean no hardware acceleration. */
export const SOFTWARE = /swiftshader|llvmpipe|software|basic render|softpipe|microsoft basic/i
/** A renderer that is the processor's built-in graphics. */
export const INTEGRATED = /intel|radeon\(tm\) graphics|amd radeon graphics|uhd|iris|vega|apple/i

const max = (a: Sample[]) => a.reduce((m, s) => Math.max(m, s[1]), 0)
const mean = (a: Sample[]) => (a.length ? a.reduce((m, s) => m + s[1], 0) / a.length : 0)

export function snapshot() {
  const now = performance.now()
  ;[perf.gaps, perf.renders, perf.long, perf.events].forEach((a) => keep(a, now))
  const last = perf.renders.filter((s) => s[0] > now - 1000)
  return {
    rafFps: perf.gaps.filter((s) => s[0] > now - 1000).length,       // animation frames the page was given
    renderFps: last.length,                                          // frames actually drawn in the last second
    renderMsMean: mean(perf.renders), renderMsMax: max(perf.renders),
    worstGapMs: max(perf.gaps),                                      // longest freeze in the last 5 s
    longTasks: perf.long.length, longTaskMaxMs: max(perf.long),
    inputLatencyMaxMs: max(perf.events),
    triangles: perf.triangles, calls: perf.calls, geometries: perf.geometries, textures: perf.textures,
    gpu: perf.gpu, vendor: perf.vendor, webgl: perf.webgl,
    heapMB: ((performance as any).memory?.usedJSHeapSize ?? 0) / 1048576,
  }
}

;(window as any).__perf = { start: () => startPerf(true), snapshot, reset: () => { [perf.gaps, perf.renders, perf.long, perf.events].forEach((a) => (a.length = 0)) } }
