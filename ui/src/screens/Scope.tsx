// Step 7, before the run: how much of the rocket to simulate, which analyses, and what that costs.
import { AlertTriangle, Play, RotateCcw, Square } from 'lucide-react'
import { useEffect } from 'react'
import { Badge, NumberField, Section, Select } from '../components/ui'
import { useStore } from '../store'

const SCOPES: [string, string, string][] = [
  ['avionics', 'Avionics bay only', 'The PCB, its mounting and the airframe within the margin around the board. Detailed board and solder-joint results.'],
  ['payload', 'Payload section only', 'The section you mark as payload. Proposed: between the bulkheads around the board, or the parts named payload.'],
  ['whole', 'Whole rocket', 'Everything. The airframe far from the board is meshed coarser.'],
  ['custom', 'Custom', 'Drag the two section planes in the 3D view, or tick parts below.'],
]
const PRESETS: [string, string, string][] = [
  ['quick', 'Quick check', 'Steady temperatures, solder from steady on/off, power and UVLO'],
  ['standard', 'Standard', 'Adds the flight transient and the settled power cycle'],
  ['full', 'Full', 'Adds vibration and shock'],
]
export const STAGES: [string, string][] = [['steady', 'Steady thermal'], ['flight', 'Transient flight'], ['cycle', 'Power cycles'], ['structural', 'Structural and solder'], ['power', 'Power and UVLO'], ['dynamics', 'Vibration and shock']]
const PRESET_STAGES: Record<string, string[]> = { quick: ['steady', 'structural', 'power'], standard: ['steady', 'flight', 'cycle', 'structural', 'power'], full: STAGES.map(([s]) => s) }

/** 45 s, 3.2 min; a range as 2–4 min. */
export const duration = (s: number) => (s < 90 ? `${Math.max(1, Math.round(s))} s` : `${(s / 60).toFixed(s < 600 ? 1 : 0)} min`)
export const span = (r?: number[]) => {
  if (!r) return '–'
  const [a, b] = r
  if (b < 1) return 'under 1 s'
  if (duration(a) === duration(b)) return `about ${duration(b)}`
  if (b < 90) return `${Math.max(1, Math.round(a))}–${Math.max(1, Math.round(b))} s`
  return `${(a / 60).toFixed(a < 600 ? 1 : 0)}–${(b / 60).toFixed(b < 600 ? 1 : 0)} min`
}
/** 1.8–2.6 GB */
const gbSpan = ([a, b]: number[]) => (a.toFixed(1) === b.toFixed(1) ? `${b.toFixed(1)} GB` : `${a.toFixed(1)}–${b.toFixed(1)} GB`)

export function stagesOf(project: any): string[] {
  const a = project.analysis ?? {}
  return Array.isArray(a.stages) ? a.stages : PRESET_STAGES[a.preset] ?? PRESET_STAGES.standard
}

export function ScopeAndAnalysis() {
  const project = useStore((s) => s.project)!
  const est = useStore((s) => s.estimate)
  const { edit, refreshEstimate } = useStore.getState()
  useEffect(() => { refreshEstimate() }, [project.bodies.length])
  const scope = { kind: 'avionics', margin_mm: 50, cut_thermal: 'environment', ...project.scope }
  const plan = est?.plan
  const put = (patch: object, key = '') => edit((p) => { p.scope = { ...p.scope, ...patch } }, key)
  const stages = stagesOf(project)
  const preset = project.analysis?.stages ? 'custom' : project.analysis?.preset ?? 'standard'
  const setStages = (next: string[]) => edit((p) => {
    const named = Object.entries(PRESET_STAGES).find(([, v]) => v.length === next.length && v.every((s) => next.includes(s)))
    p.analysis = named ? { preset: named[0] } : { preset: 'custom', stages: STAGES.map(([s]) => s).filter((s) => next.includes(s)) }
  })
  const timeOf = (s: string) => est?.current.stages[s]?.seconds ?? est?.presets.full.stages?.[s]
  const frame = plan?.frame
  const bodies = project.bodies.filter((b) => b.role === 'structure' || b.role === 'other' || !b.role)
  const included = new Set<string>(plan?.included ?? [])
  return (
    <>
      <Section title="What to simulate">
        {!frame && <p className="text-muted text-dense mt-0">No airframe is loaded: the whole model is the board, so every scope is the same.</p>}
        <div className="grid grid-cols-2 gap-2" role="radiogroup" aria-label="Simulation scope">
          {SCOPES.map(([id, name, text]) => {
            const card = est?.cards[id]
            const on = scope.kind === id
            return (
              <button key={id} role="radio" aria-checked={on} data-testid={`scope-${id}`} disabled={!frame && id !== 'avionics'}
                className={`border-line flex min-w-0 flex-col items-start gap-1 break-words border p-2 text-left ${on ? '!border-cyan bg-raised' : ''}`}
                onClick={() => put({ kind: id })}>
                <span className="font-medium">{name}{card?.long && <span className="text-amber"> · Long run</span>}</span>
                <span className="text-muted text-dense">{text}</span>
                <span className="num text-dense">{span(card?.seconds)} · {card ? gbSpan(card.memory_gb) : '–'} · {card ? `${card.included} parts` : ''}</span>
                {card && <span className="text-dense">You get: {card.expect.get.slice(0, 3).map((g: any) => g.what.toLowerCase()).join('; ')}</span>}
              </button>
            )
          })}
        </div>
        {frame && scope.kind === 'avionics' && (
          <div className="mt-2 grid grid-cols-2 gap-2">
            <NumberField label="Margin around the board" unit="mm" tip="Airframe within this distance of the board along the rocket's axis is simulated" min={0} max={2000} value={scope.margin_mm} onChange={(v) => v != null && put({ margin_mm: v }, 'margin')} />
          </div>
        )}
        {frame && (scope.kind === 'payload' || scope.kind === 'custom') && plan && (
          <div className="mt-2">
            <div className="grid grid-cols-2 gap-2">
              {[0, 1].map((i) => (
                <NumberField key={i} label={i ? 'Upper plane' : 'Lower plane'} unit={`mm on ${'XYZ'[plan.axis]}`} tip="Position of the section plane along the rocket's axis; drag it in the 3D view"
                  value={Math.round(plan.lo * (1 - i) + plan.hi * i)} onChange={(v) => {
                    if (v == null) return
                    const pair = [plan.lo, plan.hi]; pair[i] = v
                    put({ [scope.kind === 'payload' ? 'payload' : 'planes']: [Math.min(...pair), Math.max(...pair)] }, `plane${i}`)
                  }} />
              ))}
            </div>
            <p className="text-muted text-dense mb-0">Drag the planes in the 3D view along the {'XYZ'[plan.axis]} axis. Ctrl+Z undoes.</p>
            {scope.kind === 'payload' && project.scope?.payload && <button className="btn mt-1" onClick={() => put({ payload: undefined })}><RotateCcw size={13} />Use the proposed section</button>}
          </div>
        )}
        {frame && scope.kind === 'custom' && plan && (
          <details className="mt-2" open>
            <summary className="cap cursor-pointer">Airframe parts ({included.size - (project.bodies.length - bodies.length)} of {bodies.length} in)</summary>
            <div className="max-h-56 overflow-auto">
              {bodies.map((b) => (
                <label key={b.id} className="flex items-center gap-2 py-0.5">
                  <input type="checkbox" checked={included.has(b.id)} aria-label={`Simulate ${b.name}`}
                    onChange={(e) => put({ ticks: { ...scope.ticks, [b.id]: e.target.checked } })} />
                  <span className="truncate">{b.name}</span>
                  {scope.ticks?.[b.id] !== undefined && <span className="text-muted text-cap">ticked</span>}
                  {plan.clipped.includes(b.id) && <span className="text-muted text-cap">cut at a plane</span>}
                </label>
              ))}
            </div>
            {scope.ticks && Object.keys(scope.ticks).length > 0 && <button className="btn mt-1" onClick={() => put({ ticks: {} })}><RotateCcw size={13} />Clear the ticks</button>}
          </details>
        )}
        {frame && scope.kind !== 'whole' && (
          <div className="mt-2 grid grid-cols-2 gap-2">
            <Select label="Cut faces, thermal" tip="Where the scope cuts the airframe, the cut face is held at this temperature: the air (ground ambient, in flight the profile), or the temperatures of the last whole-rocket run" value={scope.cut_thermal}
              options={[['environment', 'Air temperature'], ...(est?.coarse_available ? [['coarse', 'Whole-rocket run']] as [string, string][] : [])]}
              onChange={(cut_thermal) => put({ cut_thermal })} />
          </div>
        )}
        {frame && scope.kind !== 'whole' && !est?.coarse_available && <p className="text-muted text-dense mb-0">Run the whole rocket once (Quick check is enough) to hold the cut faces at the temperatures it finds there.</p>}
        {plan?.notes?.length > 0 && <ul className="text-dense mb-0 pl-4">{plan.notes.map((n: string) => <li key={n}>{n}</li>)}</ul>}
      </Section>

      <Section title="Analysis">
        <div className="flex gap-1" role="radiogroup" aria-label="Analysis preset">
          {PRESETS.map(([id, name, text]) => (
            <button key={id} role="radio" aria-checked={preset === id} title={text} data-testid={`preset-${id}`} className={`btn flex-1 ${preset === id ? 'btn-on' : ''}`} onClick={() => edit((p) => { p.analysis = { preset: id } })}>
              {name} <span className="num text-muted">{span(est?.presets[id]?.seconds)}</span>
            </button>
          ))}
        </div>
        <div className="mt-2 grid grid-cols-2 gap-x-3">
          {STAGES.map(([id, name]) => (
            <label key={id} className="flex items-center gap-2 py-0.5">
              <input type="checkbox" checked={stages.includes(id) || id === 'steady'} disabled={id === 'steady'} aria-label={name}
                onChange={(e) => setStages(e.target.checked ? [...stages, id] : stages.filter((s) => s !== id))} />
              <span className="flex-1">{name}</span>
              <span className="num text-muted text-dense">{span(timeOf(id))}</span>
            </label>
          ))}
        </div>
        <p className="text-muted text-dense mb-0">Steady thermal always runs: every other stage starts from it.</p>
      </Section>
    </>
  )
}

/** Estimate, memory check and what the run will give, right above the Simulate button. */
export function EstimatePanel() {
  const est = useStore((s) => s.estimate)
  const { edit } = useStore.getState()
  if (!est) return null
  const c = est.current
  const mem = est.memory
  return (
    <div className="border-line mb-2 border p-2" data-testid="estimate">
      <div className="flex flex-wrap items-baseline gap-x-4">
        <span>Estimated time <b className="num">{span(c.total.seconds)}</b></span>
        <span>memory <b className="num">{gbSpan(c.memory_gb)}</b>{mem.free_gb != null && <span className="text-muted"> of {mem.free_gb.toFixed(1)} GB free</span>}{c.memory_stage && <span className="text-muted"> · the largest stage, {c.memory_stage}</span>}</span>
        <span className="text-muted num">{c.tets.toLocaleString()} tetrahedra</span>
      </div>
      <table className="mt-1"><tbody>
        {Object.entries(c.stages).map(([s, v]: [string, any]) => (
          <tr key={s}><td>{v.label}{s === 'mesh' && v.cached && <span className="text-green"> · from the cache</span>}</td><td className="num">{span(v.seconds)}</td><td className="num text-muted">{gbSpan(v.gb)}</td></tr>
        ))}
      </tbody></table>
      <p className="text-muted text-cap my-1">{c.learned_bodies === c.bodies ? 'Element counts from the last mesh of every part' : `Element counts from part volumes for ${c.bodies - c.learned_bodies} of ${c.bodies} parts (first run: wider range)`}; times from {Math.max(...Object.values(c.stages).map((v: any) => v.runs))} earlier runs on this computer.</p>
      {c.long && (
        <p className="my-1"><Badge level="caution" text="Long run" /> Estimated {span(c.total.seconds)}, over 10 minutes.{' '}
          {est.lighter && <button className="btn" onClick={() => applyLighter(est.lighter, edit)}>Use {est.lighter.text}</button>}</p>
      )}
      {mem.app?.total_gb > 0 && mem.free_gb != null && (
        <p className="text-muted text-cap my-1" data-testid="app-memory">Memory now: this app {mem.app.total_gb.toFixed(1)} GB ({mem.app.parts.map(([n, v]: [string, number]) => `${n} ${v.toFixed(1)}`).join(', ')}){mem.total_gb != null && `, Windows and other programs ${Math.max(0, mem.total_gb - mem.free_gb - mem.app.total_gb).toFixed(1)} GB, free ${mem.free_gb.toFixed(1)} of ${mem.total_gb.toFixed(1)} GB`}. The stages run one after the other, so a run needs its largest stage, not their sum.</p>
      )}
      {mem.level !== 'ok' && <p className="my-1"><Badge level={mem.level === 'refuse' ? 'critical' : 'caution'} text={mem.level === 'refuse' ? 'Will not fit' : 'Tight'} /> {mem.message}</p>}
      {mem.gpu && <p className="text-amber text-dense my-1">{mem.gpu}</p>}
      <details>
        <summary className="cap cursor-pointer">What you will get</summary>
        <ul className="text-dense my-1 pl-4">{c.expect.get.map((g: any) => <li key={g.what}>{g.what} <span className="text-muted">({g.how})</span></li>)}</ul>
        <span className="cap">Not included</span>
        <ul className="text-dense my-1 pl-4">{c.expect.miss.map((g: any) => <li key={g.what}>{g.what} <span className="text-muted">({g.how})</span></li>)}</ul>
      </details>
    </div>
  )
}

export function applyLighter(s: any, edit: (f: (p: any) => void) => void) {
  edit((p) => {
    if (s.scope) p.scope = { ...p.scope, kind: s.scope }
    if (s.analysis) p.analysis = { preset: s.analysis }
    if (s.mesh_mm) p.solver = { ...p.solver, mesh_mm: s.mesh_mm }
  })
}

/** The Simulate button, the progress with each stage, and what to do when a run stopped or was refused. */
export function RunControl() {
  const project = useStore((s) => s.project)!
  const problems = useStore((s) => s.problems)
  const job = useStore((s) => s.job)
  const results = useStore((s) => s.results)
  const stopped = useStore((s) => s.stopped)
  const est = useStore((s) => s.estimate)
  const { run, cancel, edit, set } = useStore.getState()
  const simulating = job?.kind === 'simulate'
  const order = ['mesh', ...(project.mode === 'board' ? ['steady', 'limits'] : STAGES.map(([s]) => s).filter((s) => s === 'steady' || stagesOf(project).includes(s))), 'checks']
  const label: Record<string, string> = { mesh: 'Meshing', ...Object.fromEntries(STAGES), limits: 'Maximum safe load', checks: 'Clearances and checks' }
  const done = new Set<string>(results?.running ? ['mesh', ...results.analysis.done] : [])
  const partial = results?.running ? results : null
  return (
    <>
      <EstimatePanel />
      {job ? (
        <div>
          <div className="bg-raised h-2 w-full overflow-hidden" role="progressbar" aria-valuenow={Math.round(job.fraction * 100)}><div className="bg-cyan h-full transition-[width]" style={{ width: `${job.fraction * 100}%` }} /></div>
          <p className="num text-dense">{Math.round(job.fraction * 100)}% {job.message}</p>
          {simulating && (
            <ol className="text-dense my-1 pl-4" data-testid="stage-list">
              {order.map((s) => <li key={s} className={done.has(s) ? 'text-green' : job.stage === s ? 'text-cyan' : 'text-muted'}>{label[s]}{done.has(s) ? ' · done' : job.stage === s ? ' · running' : ''}{est?.current.stages[s] && !done.has(s) && <span className="text-muted"> · estimate {span(est.current.stages[s].seconds)}</span>}</li>)}
            </ol>
          )}
          <button className="btn btn-danger" onClick={() => cancel('solver')}><Square size={13} />Cancel{simulating ? ' (keeps the stages that finished)' : ''}</button>
        </div>
      ) : (
        <button className="btn btn-primary !h-12 w-full !text-title" disabled={problems.length > 0} onClick={() => run('simulate')} data-testid="simulate"><Play size={16} />Simulate</button>
      )}
      {partial && (
        <div className="border-cyan mt-2 border p-2" data-testid="partial">
          <p className="mt-0 mb-1"><b>Results so far</b>: {partial.analysis.done.map((s: string) => label[s]).join(', ')} finished{partial.running && job ? `; ${label[partial.running] ?? partial.running} still running` : ''}.</p>
          <table><tbody>{[...partial.components].sort((a: any, b: any) => b.tj - a.tj).slice(0, 5).map((c: any) => <tr key={c.name}><td>{c.name}</td><td className="num">{c.tj.toFixed(1)} °C</td><td className="num">{c.margin == null ? '' : <Badge level={c.margin < 0 ? 'critical' : c.margin < 15 ? 'caution' : 'ok'} text={`${c.margin.toFixed(0)} K margin`} />}</td></tr>)}</tbody></table>
          <button className="btn mt-1" onClick={() => set({ step: 7, view: 'thermal' })}>Open the results so far</button>
        </div>
      )}
      {stopped && !job && (
        <div className="border-magenta mt-2 border p-2" role="alert">
          <p className="mt-0"><AlertTriangle size={13} className="text-magenta inline" /> {stopped.message}</p>
          {stopped.suggest && <button className="btn" onClick={() => { applyLighter(stopped.suggest, edit); set({ stopped: null }) }}>Use {stopped.suggest.text}</button>}
          {stopped.refused && <button className="btn ml-1" onClick={() => run('simulate', {}, true)}>Run anyway</button>}
        </div>
      )}
    </>
  )
}
