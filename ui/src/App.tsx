import { Check, ChevronDown, ChevronUp, Circle, CircleDashed, CircleDot, HelpCircle, House, Pause, PanelRightClose, PanelRightOpen, Play, Redo2, Rocket, Search, Undo2, X } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { api } from './api'
import Viewport from './components/Viewport'
import { DebugOverlay } from './components/DebugOverlay'
import { Badge, Modal, fmt } from './components/ui'
import { importFiles, loadSample } from './screens/ImportAssign'
import { importFab } from './screens/Fab'
import { Report, Results } from './screens/Run'
import { Load } from './screens/Load'
import { Start } from './screens/Start'
import { importStructBom, isSheet } from './screens/StructBom'
import { Bom, PcbData, PcbModel, PlacementHardware, SimulateStep, Structure, PowerStep } from './screens/Steps'
import { checks } from './checks'
import { STEPS, save, stepStatus, stepsOf, useStore, type Status } from './store'

const SCREENS = [PcbData, PcbModel, Structure, Bom, PlacementHardware, PowerStep, SimulateStep, Results, Report, Load]
const WIDE = new Set([1, 2, 3, 6, 7, 9])
const STATUS_ICON = { todo: Circle, partial: CircleDashed, ready: CircleDot, done: Check }
const STATUS_WORD = { todo: 'not started', partial: 'incomplete', ready: 'ready', done: 'done' }
const STATUS_COLOR = { todo: 'text-muted', partial: 'text-amber', ready: 'text-cyan', done: 'text-green' }

export default function App() {
  const project = useStore((s) => s.project)
  const step = useStore((s) => s.step)
  const error = useStore((s) => s.error)
  const prefs = useStore((s) => s.prefs)
  const set = useStore((s) => s.set)
  const [palette, setPalette] = useState(false)
  const [help, setHelp] = useState<null | 'help' | 'about'>(null)
  const [panel, setPanel] = useState(true)
  const [debug, setDebug] = useState(false)
  const start = useStore((s) => s.start)
  const [dragging, setDragging] = useState(false)

  useEffect(() => { useStore.getState().load() }, [])
  useEffect(() => {
    document.documentElement.classList.toggle('reduced-motion', prefs.reducedMotion)
    document.documentElement.classList.toggle('high-contrast', prefs.highContrast)
  }, [prefs])
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      const typing = /INPUT|TEXTAREA|SELECT/.test((e.target as HTMLElement).tagName)
      const s = useStore.getState()
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); setPalette((v) => !v) }
      else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); save() }
      else if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === 'd') { e.preventDefault(); setDebug((v) => !v) }
      else if (typing) return
      else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') { e.preventDefault(); e.shiftKey ? s.redo() : s.undo() }
      else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'y') { e.preventDefault(); s.redo() }
      else if (e.key === '?') setHelp('help')
      else if (e.key === ' ' && s.results) { e.preventDefault(); s.set({ playing: !s.playing }) }
      else if (/^[1-9]$/.test(e.key) && !e.ctrlKey && !e.altKey && !s.start) { const id = stepsOf(s.project)[Number(e.key) - 1]; if (id !== undefined) s.set({ step: id }) }
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [])

  const Screen = SCREENS[step]

  const overlay = debug ? <DebugOverlay /> : null
  const at = stepsOf(project).indexOf(step)
  const drop = (files: File[]) => {
    const project = files.some((f) => /\.pcbsim$/i.test(f.name)), cad = files.some((f) => /\.(step|stp)$/i.test(f.name))
    if (start && !project) useStore.getState().fail(new Error('Choose PCB only or PCB in structure first, then drop your files.'))
    else if (!project && !cad && step === 0) importFab(files)
    else if (!project && !cad && step === 2 && isSheet(files[0])) importStructBom(files[0])
    else importFiles(files, step === 2 ? 'structure' : 'board')
  }
  return (
    <div className="flex h-full flex-col"
      onDragOver={(e) => { e.preventDefault(); if (e.dataTransfer.types.includes('Files')) setDragging(true) }}
      onDragLeave={(e) => { if (!e.relatedTarget) setDragging(false) }}
      onDrop={(e) => { e.preventDefault(); setDragging(false); const files = [...e.dataTransfer.files]; if (files.length) drop(files) }}>
      <TopBar onPalette={() => setPalette(true)} onHelp={setHelp} />
      {error && (
        <div role="alert" className="border-magenta bg-raised flex items-start gap-2 border-b px-3 py-2">
          <Badge level="critical" text="Problem" />
          <span className="min-w-0 flex-1 whitespace-pre-line">{error}</span>
          <button className="btn !h-6" aria-label="Dismiss" onClick={() => set({ error: null })}><X size={13} /></button>
        </div>
      )}
      {start ? <Start /> : <div className="flex min-h-0 flex-1">
        <Rail />
        <main className="flex min-w-0 flex-1 flex-col">
          <div className="min-h-0 flex-1"><Viewport /></div>
          <BottomStrip />
        </main>
        {panel ? (
          <aside className={`border-line bg-panel flex min-h-0 shrink-0 flex-col border-l max-[1100px]:absolute max-[1100px]:top-10 max-[1100px]:right-0 max-[1100px]:bottom-0 max-[1100px]:z-30 ${WIDE.has(step) ? 'w-[560px]' : 'w-[400px]'}`}>
            <header className="border-line flex items-center justify-between border-b px-3 py-2">
              <h2 className="text-title m-0"><span className="text-muted num mr-2">{String(at + 1).padStart(2, '0')}</span>{STEPS[step]}</h2>
              <button className="btn !h-6 !px-1" aria-label="Collapse panel" onClick={() => setPanel(false)}><PanelRightClose size={14} /></button>
            </header>
            <div className="enter min-h-0 flex-1 overflow-auto" key={step}>{overlay}{project ? <><StepNotice /><Screen /></> : <p className="text-muted px-3">Connecting…</p>}</div>
          </aside>
        ) : <button className="btn !h-full !rounded-none !px-1" aria-label="Open panel" onClick={() => setPanel(true)}><PanelRightOpen size={14} /></button>}
      </div>}
      <ImportProgress />
      {dragging && <div className="border-cyan bg-bg/70 pointer-events-none fixed inset-2 z-40 flex items-center justify-center border-2 border-dashed"><span className="font-display text-title">Drop files here</span></div>}
      {palette && <Palette onClose={() => setPalette(false)} onHelp={setHelp} />}
      {help === 'help' && <Help onClose={() => setHelp(null)} />}
      {help === 'about' && <About onClose={() => setHelp(null)} />}
    </div>
  )
}

function TopBar({ onPalette, onHelp }: { onPalette: () => void; onHelp: (h: 'help' | 'about') => void }) {
  const project = useStore((s) => s.project)
  const past = useStore((s) => s.past.length)
  const future = useStore((s) => s.future.length)
  const boot = useStore((s) => s.boot)
  const results = useStore((s) => s.results)
  const start = useStore((s) => s.start)
  const { undo, redo } = useStore.getState()
  return (
    <header className="border-line bg-panel flex h-10 shrink-0 items-center gap-2 border-b px-3">
      <span className="font-display text-title text-cyan tracking-wide">THERMAL ANALYSIS FOR PCBs</span><span className="text-dense text-muted ml-2" data-testid="version">v{useStore.getState().boot?.version ?? ""}</span>
      {!start && <>
        <button className="btn" onClick={() => useStore.getState().set({ start: true })} title="Start screen: another project or mode"><House size={13} />Home</button>
        <span className="text-cyan whitespace-nowrap" data-testid="mode">{project?.mode === 'board' ? 'PCB only' : 'PCB in structure'}</span>
        <span className="text-muted truncate">{project?.name}</span>
      </>}
      <div className="ml-auto flex items-center gap-1">
        <button className="btn" onClick={undo} disabled={!past} aria-label="Undo" title="Undo (Ctrl+Z)"><Undo2 size={13} /></button>
        <button className="btn" onClick={redo} disabled={!future} aria-label="Redo" title="Redo (Ctrl+Y)"><Redo2 size={13} /></button>
        <button className="btn" onClick={save} disabled={!project?.bodies.length} title="Ctrl+S">Save</button>
        <span className="num text-dense border-line border px-2 py-1" title={boot?.gpu.name}>
          {results ? `last run: ${results.performance.backend.toUpperCase()} ${results.performance.total_seconds.toFixed(0)} s` : boot?.gpu.available ? 'GPU available' : 'CPU only'}
        </span>
        <button className="btn" onClick={onPalette}><Search size={13} />Ctrl+K</button>
        <button className="btn" onClick={() => onHelp('help')} aria-label="Help"><HelpCircle size={13} />Help</button>
        <button className="btn" onClick={() => onHelp('about')}>About</button>
      </div>
    </header>
  )
}

/** What is left on this step, in plain words, each with the click that fixes it. Errors stop the simulation from running; cautions
 *  and information never do, and every step can be opened. */
function StepNotice() {
  const step = useStore((s) => s.step)
  const set = useStore((s) => s.set)
  const ids = stepsOf(useStore((s) => s.project))
  const next = ids[ids.indexOf(step) + 1]
  const items: [string, string, string][] = JSON.parse(useStore((s) => JSON.stringify((checks(s)[s.step] ?? []).map((c) => [c.level, c.text, c.fix?.label ?? '']))))
  const open = items.map((x, i) => [x, i] as const).filter(([x]) => x[0] !== 'info')
  const notes = items.map((x, i) => [x, i] as const).filter(([x]) => x[0] === 'info')
  const fix = (i: number) => checks(useStore.getState())[step]?.[i]?.fix?.run()
  const row = ([x, i]: readonly [[string, string, string], number]) => (
    <li key={i} className="mb-1 flex flex-wrap items-center gap-2">
      <Badge level={x[0] === 'error' ? 'critical' : x[0] === 'caution' ? 'caution' : 'ok'} text={x[0] === 'error' ? 'Error' : x[0] === 'caution' ? 'Caution' : 'Info'} />
      <span className="text-dense min-w-0 flex-1">{x[1]}</span>
      {x[2] && <button className="btn" onClick={() => fix(i)}>{x[2]}</button>}
    </li>
  )
  if (!items.length) return null
  return (
    <div className="m-3" data-testid="step-notice">
      {open.length > 0 && (
        <div className="border-amber border p-2" role="status">
          <div className="cap mb-1">{open.some(([x]) => x[0] === 'error') ? 'What is blocking this step' : 'Still to do on this step'}</div>
          <ul className="m-0 list-none p-0">{open.map(row)}</ul>
          <p className="text-dense text-muted mb-0 mt-1">{open.some(([x]) => x[0] === 'error') ? 'Errors stop the simulation until they are fixed.' : 'None of this stops you; missing values are labelled in the results.'}</p>
          {next !== undefined && <button className="btn mt-2" onClick={() => set({ step: next })}>Continue anyway</button>}
        </div>
      )}
      {notes.length > 0 && (
        <details className="mt-2">
          <summary className="text-muted text-dense cursor-pointer">{notes.length} {notes.length === 1 ? 'note' : 'notes'} (information only)</summary>
          <ul className="m-0 mt-1 list-none p-0">{notes.map(row)}</ul>
        </details>
      )}
    </div>
  )
}

/** A card, not a wall: the page stays usable while a file is read in a worker process, and the work can be cancelled. */
function ImportProgress() {
  const job = useStore((s) => s.job)
  const [now, setNow] = useState(0)
  const [started, setStarted] = useState(0)
  const on = job?.kind === 'import'
  useEffect(() => {
    if (!on) return
    const t0 = performance.now()
    setStarted(t0)
    const id = setInterval(() => setNow(performance.now()), 500)
    return () => clearInterval(id)
  }, [on])
  if (!on || !job) return null
  return (
    <div className="border-cyan bg-panel fixed right-4 bottom-4 z-40 w-80 border p-3" role="status" data-testid="import-progress">
      <div className="text-dense">{job.message}…</div>
      <div className="bg-raised mt-2 h-1.5 w-full"><div className="bg-cyan h-full transition-[width]" style={{ width: `${Math.max(5, Math.round(job.fraction * 100))}%` }} /></div>
      <div className="mt-2 flex items-center justify-between">
        <span className="num text-dense text-muted">{Math.max(0, Math.round(((now || started) - started) / 1000))} s</span>
        <button className="btn" onClick={() => useStore.getState().cancel('import')}>Cancel</button>
      </div>
    </div>
  )
}

/** PCB only -> PCB in structure, keeping every input. */
async function upgrade() {
  const s = useStore.getState()
  try {
    await s.flush()
    await s.adopt(await api('upgrade', { method: 'POST' }))
    s.set({ step: 2 })
    s.note('Now in PCB in structure mode. Everything you entered was kept; add the structure STEP file.')
  } catch (e) { s.fail(e) }
}

function Rail() {
  const step = useStore((s) => s.step)
  const set = useStore((s) => s.set)
  const board = useStore((s) => s.project?.mode === 'board')
  const empty = useStore((s) => !s.project?.bodies.length)
  // Only the statuses, as text: the rail must not redraw on every unrelated store change (a frame of playback, a probe).
  const status: [Status, string][] = JSON.parse(useStore((s) => JSON.stringify(stepStatus(s))))
  return (
    <nav aria-label="Steps" className="border-line bg-panel flex w-44 shrink-0 flex-col overflow-auto border-r py-2 max-[900px]:w-14">
      {stepsOf({ mode: board ? 'board' : 'structure' }).map((i, n) => {
        const name = STEPS[i]
        const [st, why] = status[i]
        const Icon = STATUS_ICON[st]
        return (
          <button key={name} onClick={() => set({ step: i })} aria-current={step === i} aria-label={`${name}: ${STATUS_WORD[st]}. ${why}`} title={why}
            className={`flex h-12 cursor-pointer items-center gap-2 border-0 border-l-2 px-3 text-left ${step === i ? 'border-cyan bg-raised' : 'hover:bg-raised/60 border-transparent bg-transparent'} text-text`}>
            <span className="num text-muted w-4">{n + 1}</span>
            <span className="min-w-0 flex-1 max-[900px]:hidden">
              <span className="font-display block">{name}</span>
              <span className={`text-cap block ${STATUS_COLOR[st]}`}>{STATUS_WORD[st]}</span>
            </span>
            <Icon size={14} className={STATUS_COLOR[st]} aria-hidden />
          </button>
        )
      })}
      {board && <button className="btn mx-2 mt-auto !h-auto whitespace-normal !py-2 text-left" disabled={empty} onClick={upgrade} data-testid="upgrade" title="Go on in PCB in structure mode. Everything you entered stays."><Rocket size={13} className="shrink-0" /><span className="max-[900px]:hidden">Add the rocket structure</span></button>}
    </nav>
  )
}

function BottomStrip() {
  const fields = useStore((s) => s.fields)
  const results = useStore((s) => s.results)
  const series = useStore((s) => s.series)
  const frame = useStore((s) => s.frame)
  const playing = useStore((s) => s.playing)
  const log = useStore((s) => s.log)
  const job = useStore((s) => s.job)
  const view = useStore((s) => s.view)
  const set = useStore((s) => s.set)
  const [open, setOpen] = useState(false)
  const frames = fields?.[series]?.shape.length === 2 ? fields[series].shape[0] : 1
  const times = fields?.[`${series}_t`]?.data
  const t = times ? times[Math.floor(frame)] ?? 0 : null

  useEffect(() => {
    if (!playing || frames < 2) return
    let raf = 0, last = performance.now()
    const tick = (now: number) => {
      const s = useStore.getState()
      const next = s.frame + ((now - last) / 1000) * (frames / 8)  // whole series in 8 s
      last = now
      useStore.setState({ frame: next >= frames - 1 ? 0 : next })
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [playing, frames])

  const options = useMemo(() => [['peak', 'Peak of all cases'], ['steady', 'Ground steady state'], ...(fields?.cycle ? [['cycle', 'Power cycle']] : []), ...(fields?.flight ? [['flight', 'Flight']] : [])], [fields])
  const last = log[log.length - 1]
  return (
    <div className="border-line bg-panel shrink-0 border-t">
      {results && fields && view === 'thermal' && (
        <div className="border-line flex items-center gap-2 border-b px-3 py-1.5">
          <select aria-label="Result case" className="!w-48" value={series} onChange={(e) => set({ series: e.target.value as typeof series, frame: 0, playing: false })}>
            {options.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
          <button className="btn" disabled={frames < 2} onClick={() => set({ playing: !playing })} aria-label={playing ? 'Pause' : 'Play'}>{playing ? <Pause size={13} /> : <Play size={13} />}</button>
          <input type="range" aria-label="Time" className="min-w-0 flex-1" min={0} max={Math.max(frames - 1, 0)} step={0.01} value={frame} disabled={frames < 2} onChange={(e) => set({ frame: Number(e.target.value), playing: false })} />
          <span className="num w-24 text-right">{t == null ? 'static' : `t = ${fmt(t, 0)} s`}</span>
        </div>
      )}
      <button className="text-muted flex w-full cursor-pointer items-center gap-2 border-0 bg-transparent px-3 py-1 text-left" onClick={() => setOpen(!open)} aria-expanded={open}>
        {open ? <ChevronDown size={13} /> : <ChevronUp size={13} />}<span className="cap">Log</span>
        <span className="num text-dense min-w-0 flex-1 truncate">{job ? `${Math.round(job.fraction * 100)}%  ${job.message}` : last?.text ?? 'ready'}</span>
        {results && <span onClick={(e) => { e.stopPropagation(); set({ step: 7 }) }}><Badge level={results.warnings.some((w: any) => w.severity === 'critical') ? 'critical' : results.warnings.some((w: any) => w.severity === 'caution') ? 'caution' : 'ok'} text={`Warnings: ${results.warnings.filter((w: any) => w.severity !== 'info').length}`} /></span>}
      </button>
      {open && <div className="num text-dense max-h-32 overflow-auto px-3 pb-2">{log.map((l, i) => <div key={i} className={l.level === 'error' ? 'text-magenta' : ''}><span className="text-muted">{l.at}</span> {l.text}</div>)}</div>}
    </div>
  )
}

function Palette({ onClose, onHelp }: { onClose: () => void; onHelp: (h: 'help' | 'about') => void }) {
  const [q, setQ] = useState('')
  const [at, setAt] = useState(0)
  const s = useStore.getState()
  const settings: [string, number][] = [
    ['Mesh size, backend, time step, solder alloy', 6], ['Calibration', 6], ['Stack-up, copper layers, vias', 0], ['Datasheet import and parts library', 3],
    ['Cavity sealed or vented, flight profile', 6], ['Power cycle timing and target life', 6], ['Battery, harness, pyro channels, UVLO', 5], ['Placement sweep and clearances', 4],
    ['Bolts and fasteners', 4], ['Export PDF report', 8], ['Project name', 8], ['Boundary conditions per body', 1], ['Custom material', 1], ['Structure BOM import and template', 2],
    ['Supply voltage and load of each rail', 9], ['Air temperature, orientation, derating margin', 9], ['Gerber files, copper alignment, board thickness', 0],
  ]
  const ids = stepsOf(s.project)
  const actions: [string, () => void][] = [
    ['Start screen: new or open project', () => s.set({ start: true })],
    ...ids.map((id, i) => [`Go to step ${i + 1}: ${STEPS[id]}`, () => s.set({ step: id, start: false })] as [string, () => void]),
    ...settings.filter(([, i]) => ids.includes(i)).map(([n, i]) => [n, () => s.set({ step: i, start: false })] as [string, () => void]),
    ['Run simulation', () => { s.set({ step: 6, start: false }); s.run('simulate') }], ['Cancel run', () => s.cancel('solver')], ['Save project', () => save()], ['Load the sample project', () => loadSample(s.project?.mode)],
    ['Undo', () => s.undo()], ['Redo', () => s.redo()],
    ['Toggle reduced motion', () => s.set({ prefs: { ...s.prefs, reducedMotion: !s.prefs.reducedMotion } })],
    ['Toggle high contrast', () => s.set({ prefs: { ...s.prefs, highContrast: !s.prefs.highContrast } })],
    ['View: model', () => s.set({ view: 'model' })], ['View: temperature', () => s.set({ view: 'thermal' })], ['View: solder life', () => s.set({ view: 'solder' })], ['View: heat flow', () => s.set({ view: 'flow' })],
    ['Keyboard shortcuts and help', () => onHelp('help')], ['About and validation status', () => onHelp('about')],
  ]
  const found = actions.filter(([n]) => q.toLowerCase().split(' ').every((w) => n.toLowerCase().includes(w)))
  const pick = (i: number) => { onClose(); found[i]?.[1]() }
  return (
    <Modal title="Command palette" onClose={onClose}>
      <input autoFocus aria-label="Search actions" placeholder="Search actions and settings" value={q} onChange={(e) => { setQ(e.target.value); setAt(0) }}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown') { e.preventDefault(); setAt(Math.min(at + 1, found.length - 1)) }
          if (e.key === 'ArrowUp') { e.preventDefault(); setAt(Math.max(at - 1, 0)) }
          if (e.key === 'Enter') pick(at)
        }} />
      <div className="mt-2 max-h-80 overflow-auto">
        {found.map(([n], i) => <button key={n} ref={(el) => { if (i === at) el?.scrollIntoView({ block: 'nearest' }) }} className={`text-text block w-full cursor-pointer border-0 border-l-2 bg-transparent px-2 py-1 text-left ${i === at ? 'border-cyan !bg-raised' : 'border-transparent'}`} onMouseEnter={() => setAt(i)} onClick={() => pick(i)}>{n}</button>)}
        {!found.length && <p className="text-muted">Nothing matches.</p>}
      </div>
    </Modal>
  )
}

function Help({ onClose }: { onClose: () => void }) {
  return (
    <Modal title="Help" onClose={onClose} wide>
      <h3 className="cap">Shortcuts</h3>
      <table><tbody>
        {[['Ctrl+K', 'Command palette'], ['1 … 9', 'Go to that step'], ['Ctrl+Z / Ctrl+Y', 'Undo / redo'], ['Ctrl+S', 'Save project'], ['Space', 'Play or pause results'], ['?', 'This help'], ['Mouse', 'Left drag orbit, right drag pan, wheel zoom, click to select or probe']].map(([k, v]) => <tr key={k}><td className="num w-40">{k}</td><td>{v}</td></tr>)}
      </tbody></table>
      <h3 className="cap mt-4">How to read the results</h3>
      <p>Temperatures are for ranking hotspots and comparing layouts. Junction temperature uses the two-resistor model when θJC and θJB are both given.</p>
      <p>N50 is the number of cycles at which half of identical joints would have failed. Survival is the share still working at your target, from a Weibull spread.</p>
      <p>"Creep relaxed" lets all expansion mismatch go into the solder and is the conservative figure. "Elastic" is the optimistic bound. The truth for slow cycles is nearer the first.</p>
      <p>UVLO margin is the lowest regulator input voltage minus its falling threshold.</p>
      <h3 className="cap mt-4">Limits</h3>
      <p>No CFD, approximate radiation, linear elastic structure and vibration, no fatigue life from vibration. This is not a certified replacement for Ansys or for test.</p>
    </Modal>
  )
}

function About({ onClose }: { onClose: () => void }) {
  const boot = useStore((s) => s.boot)
  const validation = useStore((s) => s.validation)
  const job = useStore((s) => s.job)
  const prefs = useStore((s) => s.prefs)
  const { run, set } = useStore.getState()
  return (
    <Modal title="About" onClose={onClose} wide>
      <p>Thermal Analysis for PCBs, version {boot?.version}. Experimental: measure your board before you rely on a result. An engineering estimator for ranking hotspots, comparing placements and finding weak solder joints. It does not replace a certified analysis or a test.</p>
      <p className="text-muted text-dense">GPU: {boot?.gpu.name}. Log file: <span className="num">{boot?.log_file}</span></p>
      <div className="mb-3 flex gap-4">
        <label className="flex items-center gap-2"><input type="checkbox" checked={prefs.reducedMotion} onChange={(e) => set({ prefs: { ...prefs, reducedMotion: e.target.checked } })} />Reduced motion</label>
        <label className="flex items-center gap-2"><input type="checkbox" checked={prefs.highContrast} onChange={(e) => set({ prefs: { ...prefs, highContrast: e.target.checked } })} />High contrast</label>
      </div>
      {boot?.audit && (
        <div data-testid="audit">
          <h3 className="cap">Physics audit, version {boot.audit.version}</h3>
          <p className="text-dense mt-0">Each model was compared with a published source or an exact solution. Verified: it agreed. Fixed: it did not, and was corrected in this version. Unverified: no source could be opened, so treat it as an assumption. Details: PHYSICS_AUDIT.md, next to the program.</p>
          <table><thead><tr><th>Model</th><th>Status</th><th>Checked against</th></tr></thead><tbody>
            {boot.audit.items.map((a: any) => <tr key={a.model}><td>{a.model}</td><td><Badge level={a.status === 'unverified' ? 'caution' : 'ok'} text={a.status} /></td><td className="text-dense">{a.against}</td></tr>)}
          </tbody></table>
        </div>
      )}
      <h3 className="cap mt-4">Validation against analytic solutions</h3>
      {!validation && <p className="text-muted">Not run in this session.</p>}
      <button className="btn mb-2" disabled={!!job} onClick={() => run('selftest')}>{job?.kind === 'selftest' ? 'Running…' : 'Run validation now'}</button>
      {validation && <table><thead><tr><th>Case</th><th>Expected</th><th>Got</th><th>Result</th></tr></thead><tbody>
        {validation.map((v: any) => <tr key={v.name} title={v.skipped}><td>{v.name}</td><td className="num">{v.expected.toPrecision(4)}</td><td className="num">{v.got.toPrecision(4)}</td><td>{v.passed ? <Badge level="ok" text={v.skipped ? 'skipped' : 'pass'} /> : <Badge level="critical" text="fail" />}</td></tr>)}
      </tbody></table>}
    </Modal>
  )
}
