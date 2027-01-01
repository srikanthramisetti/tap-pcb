// Steps 8 to 10: simulate, results, report.
import { Download, FileText, Save } from 'lucide-react'
import { useMemo, useState } from 'react'
import { saveFile } from '../api'
import { Chart } from '../components/Chart'
import { Badge, Empty, NumberField, Readout, Section, Select, cycles, fmt } from '../components/ui'
import { useStore } from '../store'

import { StructuralTab } from './Dynamics'
import { CopperMap } from './Currents'
import { Assumptions, useLoads } from './Load'
import { BoardParts, CaseNote, levelOf, MaxLoad, safePercent } from './MaxLoad'
import { RunControl, ScopeAndAnalysis, span } from './Scope'
export function Simulate() {
  const project = useStore((s) => s.project)!
  const board = project.mode === 'board'
  const boot = useStore((s) => s.boot)
  const problems = useStore((s) => s.problems)
  const job = useStore((s) => s.job)
  const results = useStore((s) => s.results)
  const calibration = useStore((s) => s.calibration)
  const { run, edit, set } = useStore.getState()
  const solver = { mesh_mm: 4, backend: 'auto', scheme: 'euler', dt_s: 2, default_contact_h: 1000, joint_mode: 'relaxed', T_ref: 25, solder: 'SAC305', ...project.solver }
  const put = (patch: object, key = '') => edit((p) => { p.solver = { ...p.solver, ...patch } }, key)
  const [measured, setMeasured] = useState<number | null>(null)
  const [where, setWhere] = useState('')
  const [what, setWhat] = useState('h_scale')
  const [at, setAt] = useState('top')
  return (
    <>
      {board ? <WorstCase /> : <ScopeAndAnalysis />}
      <Section title="Run">
        <RunControl />
        {problems.map((p) => <p key={p} className="mb-0"><Badge level="caution" text={p} /></p>)}
        <p className="text-muted text-dense mb-0">{board ? 'Temperatures first, then the search for the maximum safe load.' : 'Thermal first: its results appear as soon as it finishes, while the later stages run.'} Backend: {solver.backend === 'cpu' ? 'CPU' : boot.gpu.available ? `${boot.gpu.name} above 150k unknowns, else CPU` : 'CPU (no usable GPU)'}.</p>
      </Section>
      <Section title="Solver settings">
        <div className="grid grid-cols-2 gap-2">
          <NumberField label="Mesh size" unit="mm" tip="Target element edge; smaller is slower and finer" min={0.5} max={30} value={solver.mesh_mm} onChange={(v) => v && put({ mesh_mm: v }, 'mesh')} />
          <Select label="Backend" tip="Where large sparse systems are solved" value={solver.backend} options={[['auto', 'Automatic'], ['cpu', 'CPU'], ['gpu', 'GPU (CuPy)']]} onChange={(backend) => put({ backend })} />
          <Select label="Copper grid" tip="How finely the copper is cut into cells. Normal: 0.15 mm under hot parts. Fine halves it, to check that the answer no longer changes; it needs about four times the memory" value={solver.board_grid ?? 'normal'} options={[['normal', 'Normal'], ['fine', 'Fine (check, slow)'], ['coarse', 'Coarse (quick look)']]} onChange={(board_grid) => put({ board_grid })} />
          {!board && <>
          <Select label="Time scheme" tip="Implicit Euler is robust; Crank–Nicolson is more accurate" value={solver.scheme} options={[['euler', 'Implicit Euler'], ['cn', 'Crank–Nicolson']]} onChange={(scheme) => put({ scheme })} />
          <NumberField label="Time step" unit="s" tip="Flight transient step" min={0.05} value={solver.dt_s} onChange={(v) => v && put({ dt_s: v }, 'dt')} />
          <Select label="Solder alloy" tip="Default for every joint" value={solver.solder} options={Object.keys(boot.solders)} onChange={(solder) => put({ solder })} />
          <Select label="Joint stiffness" tip="Relaxed: creep puts the whole mismatch into the joint (conservative). Elastic: lower bound." value={solver.joint_mode} options={[['relaxed', 'Creep relaxed'], ['elastic', 'Elastic']]} onChange={(joint_mode) => put({ joint_mode })} />
          <NumberField label="Touching contact h" unit="W/m²K" tip="Faces that touch without a fastener (assumption)" min={0} value={solver.default_contact_h} onChange={(v) => v != null && put({ default_contact_h: v }, 'hc')} />
          <NumberField label="Stress-free at" unit="°C" tip="Assembly temperature for thermal strain" value={solver.T_ref} onChange={(v) => v != null && put({ T_ref: v }, 'tref')} />
          </>}
        </div>
      </Section>
      <Section title="Calibrate with a measurement">
        <p className="text-muted text-dense mt-0">Measure one part on the powered board on the ground, then fit a correction.</p>
        <div className="grid grid-cols-2 gap-2">
          <Select label="Part" tip="Where it was measured" value={where} options={[['', 'choose'], ...project.components.map((c) => [c.id, c.name] as [string, string])]} onChange={setWhere} />
          <NumberField label="Measured" unit="°C" tip="Steady-state reading" optional value={measured} onChange={setMeasured} />
          <Select label="Read at" tip="What your reading is of" value={at} options={[['top', 'Package top (thermocouple)'], ['junction', 'Junction (on-chip sensor)']]} onChange={setAt} />
          <Select label="Adjust" tip="Which assumption to scale" value={what} options={[['h_scale', 'Convection'], ['contact_scale', 'Contact']]} onChange={setWhat} />
        </div>
        <button className="btn mt-2" disabled={!!job || !where || measured == null} onClick={() => run('calibrate', { component_id: where, measured_C: measured, parameter: what, at })}>Fit correction</button>
        {project.calibration && Object.keys(project.calibration).length > 0 && <button className="btn mt-2 ml-1" onClick={() => edit((p) => { p.calibration = {} })}>Remove correction</button>}
        {calibration && (
          <div className="border-line mt-2 border p-2">
            <p className="num m-0">simulated {fmt(calibration.simulated)} °C, measured {fmt(calibration.measured)} °C, difference {fmt(calibration.difference)} K</p>
            <p className="mb-1">{calibration.message}</p>
            {calibration.factor && <button className="btn" onClick={() => { edit((p) => { p.calibration = { ...p.calibration, [calibration.parameter]: calibration.factor } }); set({ calibration: null }) }}>Apply</button>}
          </div>
        )}
      </Section>
      {results && <Performance />}
    </>
  )
}

/** PCB only: there is one analysis, the worst case. This says what it is made of before it runs. */
function WorstCase() {
  const got = useLoads()
  return (
    <Section title="Worst case" actions={<button className="btn" onClick={() => useStore.getState().set({ step: 9 })}>Edit</button>}>
      <p className="mt-0">Every output at its maximum load at the same time, held to what each regulator and the supply can deliver. Highest air temperature, worst input voltage and efficiency, Rds(on) at the junction temperature. Pyro currents are short pulses.</p>
      <Assumptions list={got?.assumptions} />
    </Section>
  )
}

function Performance() {
  const r = useStore((s) => s.results)
  const p = r.performance, m = r.mesh
  return (
    <Section title="Last run">
      <div className="grid grid-cols-3 gap-2">
        <Readout label="Backend" value={p.backend.toUpperCase()} />
        <Readout label="Solver time" value={p.solve_seconds.toFixed(1)} unit="s" />
        <Readout label="Total" value={p.total_seconds.toFixed(0)} unit="s" />
        <Readout label="Tetrahedra" value={m.tets.toLocaleString()} />
        <Readout label="Unknowns" value={p.unknowns.toLocaleString()} />
        {p.memory_peak_gb && <Readout label="Peak memory" value={p.memory_peak_gb.toFixed(1)} unit="GB" />}
        <Readout label="Min quality" value={m.min_quality.toFixed(2)} />
      </div>
      {p.note && <p className="text-amber">{p.note}</p>}
      {r.timing && (
        <table className="mt-2" data-testid="timing"><thead><tr><th>Stage</th><th>Estimate</th><th>Measured</th></tr></thead><tbody>
          {Object.entries(r.timing as Record<string, number>).map(([s, v]) => <tr key={s}><td>{r.estimate?.stages?.[s]?.label ?? s}{s === 'mesh' && m.cached && <span className="text-green"> · from the cache</span>}</td><td className="num">{span(r.estimate?.stages?.[s]?.seconds)}</td><td className="num">{v.toFixed(1)} s</td></tr>)}
          <tr><td><b>Total</b></td><td className="num">{span(r.estimate?.total?.seconds)}</td><td className="num"><b>{p.total_seconds.toFixed(0)} s</b></td></tr>
        </tbody></table>
      )}
    </Section>
  )
}

export function Results() {
  const r = useStore((s) => s.results)
  const stale = useStore((s) => s.stale)
  const sweep = useStore((s) => s.sweep)
  const hidden = useStore((s) => s.hidden)
  const set = useStore((s) => s.set)
  const board = useStore((s) => s.project?.mode === 'board')
  const [tab, setTab] = useState(board ? 'limits' : 'warnings')
  const worstJoint = r?.joints.find((j: any) => !j.molten) ?? r?.joints[0]
  const charts = useMemo(() => {
    if (!r) return null
    const s = r.series
    const lines = (o: Record<string, number[]>) => Object.entries(o).map(([name, values]) => ({ name, values }))
    const p = r.power
    return {
      flight: lines(s.flight_components), cycle: lines(s.cycle_components),
      power: p ? [{ name: 'bus', values: p.v_bus }, ...Object.entries(p.v_in as Record<string, number[]>).map(([name, values]) => ({ name, values })),
        ...p.regulators.filter((x: any) => x.uvlo_falling).map((x: any) => ({ name: `${x.name} UVLO`, values: p.t_ms.map(() => x.uvlo_falling), color: '#ff2a6d', dash: true }))] : [],
      current: p ? [{ name: 'battery A', values: p.i_batt, color: '#ffb000' }] : [],
      marks: p ? p.pulses.map((q: any) => ({ x: q.t_ms, label: q.name })) : [],
    }
  }, [r])
  if (!r || !charts) return <Empty title={hidden ? 'Results not shown' : 'No results yet'} action={<button className="btn btn-primary" onClick={() => set({ step: 6 })}>Go to simulate</button>}>{hidden ?? (board ? 'Run a simulation to see the temperatures and the maximum safe load.' : 'Run a simulation to see hotspots, the weakest joints and UVLO margins.')}</Empty>
  const count = (s: string) => r.warnings.filter((w: any) => w.severity === s).length
  const hot = [...r.components].sort((a: any, b: any) => b.tj - a.tj)[0]
  const tight = r.components.filter((c: any) => c.margin != null).sort((a: any, b: any) => a.margin - b.margin)[0]
  const tabs = board ? [['limits', 'Maximum load'], ['hotspots', 'Temperatures'], ['power', 'Power'], ['warnings', `Warnings ${r.warnings.length}`]]
    : [['warnings', `Warnings ${r.warnings.length}`], ['hotspots', 'Hotspots'], ['joints', 'Solder'], ['power', 'Power'], ['structural', 'Structural'], ...(sweep ? [['sweep', 'Sweep']] : [])]
  return (
    <>
      {stale && <p className="border-amber m-3 border p-2"><Badge level="caution" text="Inputs changed since this run. Simulate again." /></p>}
      <RunLabel r={r} />
      <CaseNote r={r} />
      <div className="grid grid-cols-4 gap-2 p-3 pb-0">
        <Readout label="Hottest surface" value={r.thermal.T_max.toFixed(1)} unit="°C" />
        <Readout label={`Hottest junction${hot ? `: ${hot.name}` : ''}`} value={!hot ? '–' : hot.shuts_down ? 'shuts down' : hot.tj.toFixed(1)} unit={!hot || hot.shuts_down ? '' : '°C'} tone={hot && levelOf(hot) === 'critical' ? 'text-magenta' : undefined} />
        {board ? <>
          <Readout label={`Room to the limit${tight ? `: ${tight.name}` : ''}`} value={tight ? tight.shuts_down ? 'none' : tight.margin.toFixed(1) : '–'} unit={tight && !tight.shuts_down ? 'K' : ''} tone={!tight ? undefined : { critical: 'text-magenta', caution: 'text-amber' }[levelOf(tight) as string] ?? 'text-green'} />
          <Readout label="Safe load" value={r.limits?.all ? safePercent(r) : '–'} unit={r.limits?.all ? 'of entered' : ''} tone={r.limits?.all?.factor < 1 ? 'text-magenta' : 'text-green'} />
        </> : <>
        <Readout label="Weakest joint" value={!worstJoint ? '–' : worstJoint.molten ? 'melts' : cycles(worstJoint.cycles)} unit={worstJoint?.molten ? '' : 'cyc'} tone={worstJoint?.damage_at_target > 1 ? 'text-magenta' : 'text-green'} />
        <Readout label="Min bus" value={r.power ? r.power.v_min.toFixed(2) : '–'} unit="V" />
        </>}
      </div>
      <div className="border-line flex gap-1 border-b px-3 pt-3" role="tablist">
        {tabs.map(([id, label]) => <button key={id} role="tab" aria-selected={tab === id} className={`btn !border-b-0 ${tab === id ? 'btn-on' : ''}`} onClick={() => { setTab(id); if (id === 'joints') set({ view: 'solder' }); if (id === 'hotspots') set({ view: 'thermal' }) }}>{label}</button>)}
      </div>
      <div className="enter" key={tab}>
        {tab === 'warnings' && (
          <Section title={`${count('critical')} critical, ${count('caution')} caution, ${count('info')} info`}>
            {r.warnings.map((w: any, i: number) => (
              <article key={i} className="border-line border-b py-2" style={{ borderLeft: `2px solid ${w.severity === 'critical' ? '#ff2a6d' : w.severity === 'caution' ? '#ffb000' : '#262a44'}`, paddingLeft: 8 }}>
                <Badge level={w.severity} /> <strong className="font-medium">{w.title}</strong>
                <p className="my-1">{w.explanation}</p>
                {w.numbers && <p className="num text-dense text-muted my-1">{w.numbers}</p>}
                <p className="text-dense my-0">Fix: {w.fix}</p>
              </article>
            ))}
          </Section>
        )}
        {tab === 'limits' && <MaxLoad r={r} />}
        {tab === 'hotspots' && <BoardParts r={r} />}
        {tab === 'hotspots' && <>
          {r.series.flight_t.length > 0 && <Section title="Junction temperature over the flight"><Chart x={r.series.flight_t} lines={charts.flight} xLabel="time s" yLabel="°C" /></Section>}
          {r.series.cycle_t.length > 0 && <Section title="One settled power cycle"><Chart x={r.series.cycle_t} lines={charts.cycle} xLabel="time s" yLabel="°C" /></Section>}
          <Section title="Largest heat flows, steady state">
            <table><tbody>{r.flows.slice(0, 16).map((f: any, i: number) => <tr key={i}><td>{f.from_}</td><td className="text-muted">to</td><td>{f.to}</td><td className="num">{f.watts.toFixed(3)} W</td></tr>)}</tbody></table>
          </Section>
        </>}
        {tab === 'joints' && <Joints />}
        {tab === 'structural' && <StructuralTab r={r} />}
        {tab === 'power' && <PowerMap r={r} />}
        {tab === 'power' && !board && (!r.power ? <Empty title="Power was not analysed" action={<button className="btn" onClick={() => set({ step: 5 })}>Enter the power system</button>}>No battery was entered.</Empty> : <>
          <Section title="Regulators">
            <table><thead><tr><th>Name</th><th>Min Vin</th><th>UVLO</th><th>Margin V</th><th>Outcome</th></tr></thead><tbody>
              {r.power.regulators.map((g: any) => <tr key={g.name}><td>{g.name}</td><td className="num">{g.min_vin.toFixed(2)}</td><td className="num">{g.uvlo_falling.toFixed(2)}</td><td className="num">{g.margin.toFixed(2)}</td>
                <td>{g.never_starts ? <Badge level="critical" text="never starts" /> : g.reset ? <Badge level="critical" text={g.never_recovers ? 'reset, stays off' : `reset ${g.recovery_ms.toFixed(1)} ms`} /> : <Badge level="ok" text="holds" />}</td></tr>)}
            </tbody></table>
          </Section>
          <Section title="Bus voltage"><Chart x={r.power.t_ms} lines={charts.power} marks={charts.marks} xLabel="time ms" yLabel="V" height={240} /></Section>
          <Section title="Battery current"><Chart x={r.power.t_ms} lines={charts.current} marks={charts.marks} xLabel="time ms" yLabel="A" height={140} /></Section>
        </>)}
        {tab === 'sweep' && sweep && (
          <Section title="Placement comparison">
            <table><thead><tr><th>#</th><th>Offset</th><th>Peak °C</th><th>Min life</th><th>State</th></tr></thead><tbody>
              {sweep.map((x: any, i: number) => <tr key={i}><td>{i + 1}</td><td className="num">{Object.entries(x.offset).filter(([, v]) => v).map(([k, v]) => `${k} ${v}`).join(' ') || 'current'}</td><td className="num">{fmt(x.T_max)}</td><td className="num">{cycles(x.min_cycles)}</td><td>{x.status}</td></tr>)}
            </tbody></table>
          </Section>
        )}
      </div>
    </>
  )
}

/** Says when these results are from a reduced scope, or from a run that has not finished or stopped early. */
function RunLabel({ r }: { r: any }) {
  const job = useStore((s) => s.job)
  const sc = r.scope
  const names: Record<string, string> = { steady: 'steady thermal', limits: 'maximum safe load', flight: 'transient flight', cycle: 'power cycles', structural: 'structural and solder', power: 'power and UVLO', dynamics: 'vibration and shock', checks: 'clearances and checks' }
  return (
    <>
      {r.running && <p className="border-cyan m-3 mb-0 border p-2" data-testid="partial-banner"><Badge level="info" text="Partial results" /> {names[r.running] ?? r.running} {job ? 'still running' : 'did not run'}. Later stages fill in when they finish.</p>}
      {!r.running && r.status && r.status !== 'complete' && <p className="border-amber m-3 mb-0 border p-2"><Badge level="caution" text="Partial results" /> Run {r.status}: only the stages that finished are shown ({r.analysis.done.map((s: string) => names[s] ?? s).join(', ') || 'none'}).</p>}
      {sc?.reduced && <p className="border-line m-3 mb-0 border p-2 text-dense"><b>{sc.label}</b>: {sc.included} parts simulated, {sc.excluded} left out, {sc.clipped} cut at {Math.round(sc.lo)} and {Math.round(sc.hi)} mm. Results are for this reduced scope.</p>}
    </>
  )
}

/** Where the heat comes from: every part with its formula, the copper, and what is unknown. */
function PowerMap({ r }: { r: any }) {
  const project = useStore((s) => s.project)!
  const total = r.thermal.total_power_W + (r.thermal.copper_heat_W ?? 0)
  const list = [...r.components].sort((a: any, b: any) => b.power_W - a.power_W)
  return (
    <Section title={`Power map: ${total.toFixed(3)} W dissipated on the board`}>
      <table><thead><tr><th>Source</th><th>W</th><th>How it was estimated</th></tr></thead><tbody>
        {list.map((c: any) => <tr key={c.name}><td>{c.name}</td><td className="num">{c.power_W.toFixed(3)}</td><td className="text-dense">{c.power_W ? `${c.method}. ${c.formula}` : c.pulse ? `${c.formula}: ${c.pulse.watts.toFixed(2)} W for ${c.pulse.duration_ms} ms, ${(c.pulse.energy_J * 1000).toFixed(1)} mJ${c.pulse.rise_K == null ? '' : `, junction up ${c.pulse.rise_K.toFixed(2)} K at most`}` : <span className="text-amber">No power entered: unknown, counted as 0 W</span>}</td></tr>)}
        {r.thermal.copper_heat_W > 0 && <tr><td>Copper (Joule)</td><td className="num">{r.thermal.copper_heat_W.toFixed(4)}</td><td className="text-dense">I²R from the solved current paths</td></tr>}
      </tbody></table>
      {r.thermal.balance && (
        <div className="mt-2" data-testid="heat-balance">
          <span className="cap">Where the heat goes (steady state)</span>
          <table><tbody>
            {Object.entries(r.thermal.balance.out_W as Record<string, number>).filter(([, w]) => Math.abs(w) >= 5e-4).map(([k, w]) => <tr key={k}><td>{k}</td><td className="num">{w.toFixed(3)} W</td></tr>)}
            <tr><td><b>Leaving in total</b></td><td className="num"><b>{r.thermal.balance.net_out_W.toFixed(3)} W</b></td></tr>
          </tbody></table>
          <Badge level={r.thermal.balance.error > 0.01 ? 'critical' : 'ok'} text={`${r.thermal.balance.dissipated_W.toFixed(3)} W dissipated, imbalance ${(r.thermal.balance.error * 100).toPrecision(1)} %`} />
        </div>
      )}
      {project.currents?.results?.length > 0 && <div className="mt-2"><span className="cap">Joule heat in the copper, top view</span><CopperMap results={project.currents.results} /></div>}
    </Section>
  )
}

function Joints() {
  const r = useStore((s) => s.results)
  const joints: any[] = r.joints
  const [x] = useState(() => joints.map((_, i) => i + 1))
  const plots = useMemo(() => ({
    strain: [{ name: 'FEM Δγ %', values: joints.map((j) => j.dgamma * 100) }, { name: 'analytical Δγ %', values: joints.map((j) => (j.dgamma_analytic == null ? null : j.dgamma_analytic * 100) as number), dash: true }],
    swing: [{ name: 'ΔT K', values: joints.map((j) => j.dT), color: '#ffb000' }],
  }), [joints])
  const notRun = r.analysis && !r.analysis.done.includes('structural')
  if (!joints.length && notRun) return <Empty title={r.running ? 'Structural still running' : 'Structural and solder not run'}>{r.running ? 'The joint ranking appears here when the structural stage finishes.' : 'Tick Structural and solder on the Simulate step, or choose the Standard preset.'}</Empty>
  if (!joints.length) return <Empty title="No joints analysed">Give components a body and a package type (BOM & datasheets step).</Empty>
  const info = r.joint_info
  return (
    <>
      <Section title="Weakest joints first">
        {info.from_steady && <p className="text-amber text-dense mt-0">From steady on/off only (Quick check): the swing is the full powered rise, so these lives are conservative. The Standard preset uses the settled power cycle.</p>}
        <p className="text-muted text-dense mt-0">Target {cycles(info.target_cycles)} cycles. {info.joint_mode === 'relaxed' ? 'Creep-relaxed joints (conservative).' : 'Elastic joints (lower bound).'} Board deflection {fmt(info.board_deflection_um, 0)} µm.{!info.supported && ' No fasteners: board left free.'}</p>
        <div className="max-h-[40vh] overflow-auto">
          <table><thead><tr><th>Part</th><th>#</th><th>Δγ %</th><th>Analytic %</th><th>Diff</th><th>N50</th><th>Coffin–M.</th><th>Survival</th></tr></thead><tbody>
            {joints.slice(0, 60).map((j, i) => (
              <tr key={i} title={`ΔT ${j.dT.toFixed(1)} K, L_D ${j.L_D_mm.toFixed(2)} mm, height ${j.height_mm} mm, β ${j.beta}, ${j.alloy}. ${info.joint_mode === 'relaxed' ? 'Elastic' : 'Relaxed'} joint life ${cycles(j.cycles_other_mode)}`}>
                <td>{j.component}</td><td className="num">{j.joint}</td><td className="num">{(j.dgamma * 100).toFixed(3)}</td><td className="num">{j.dgamma_analytic == null ? '–' : (j.dgamma_analytic * 100).toFixed(3)}</td>
                <td className="num">{j.difference_pct == null ? '–' : `${j.difference_pct > 0 ? '+' : ''}${j.difference_pct.toFixed(0)}%`}</td>
                {j.molten ? <td className="text-magenta" colSpan={3}>solder melts ({j.T_hot.toFixed(0)} °C): no life</td> : <><td className="num">{cycles(j.cycles)}</td><td className="num">{cycles(j.cycles_coffin_manson)}</td>
                <td className="num"><Badge level={j.damage_at_target > 1 ? 'critical' : j.survival < 0.99 ? 'caution' : 'ok'} text={`${(j.survival * 100).toFixed(1)}%`} /></td></>}
              </tr>
            ))}
          </tbody></table>
        </div>
      </Section>
      <Section title="Strain range by rank"><Chart x={x} lines={plots.strain} xLabel="joint rank" yLabel="Δγ %" height={180} /></Section>
      <Section title="Temperature swing by rank"><Chart x={x} lines={plots.swing} xLabel="joint rank" yLabel="K" height={140} /></Section>
    </>
  )
}

export function Report() {
  const results = useStore((s) => s.results)
  const project = useStore((s) => s.project)!
  const stale = useStore((s) => s.stale)
  const { edit, note, fail, set, flush } = useStore.getState()
  const [theme, setTheme] = useState('white')
  const [busy, setBusy] = useState(false)
  const [shots, setShots] = useState<{ url: string; caption: string }[]>([])
  const name = (project.name || 'project').replace(/[^\w -]/g, '').trim() || 'project'
  const go = async (what: 'save' | 'report') => {
    setBusy(true)
    try {
      await flush()
      const where = await saveFile(what, what === 'save' ? `${name}.pcbsim` : `${name}-report.pdf`, what === 'report' ? { white: theme === 'white', images: shots } : {})
      if (where) note(`Saved ${where}`)
    } catch (e) { fail(e) }
    setBusy(false)
  }
  return (
    <>
      <Section title="Project">
        <label className="flex flex-col gap-1"><span className="cap">Name</span><input aria-label="Project name" value={project.name} onChange={(e) => edit((p) => { p.name = e.target.value }, 'pname')} /></label>
        <button className="btn mt-2" disabled={busy || !project.bodies.length} onClick={() => go('save')}><Save size={13} />Save .pcbsim</button>
      </Section>
      <Section title="PDF report">
        {!results ? <p className="text-muted m-0">Run a simulation first.</p> : <>
          {stale && <p><Badge level="caution" text="Inputs changed since this run. Simulate again before exporting." /></p>}
          <Select label="Print style" tip="White background for printing, or themed" value={theme} options={[['white', 'White background'], ['dark', 'Dark themed']]} onChange={setTheme} />
          <p className="text-muted text-dense">Temperature views and plots are included automatically. Add the current 3D view as an extra figure.</p>
          <button className="btn" onClick={() => { const url = (window as any).pcbsimSnapshot?.(); if (url) setShots([...shots, { url, caption: `3D view ${shots.length + 1}` }]) }}><FileText size={13} />Add current 3D view ({shots.length})</button>
          <button className="btn btn-primary mt-2 ml-1" disabled={busy || stale} onClick={() => go('report')}><Download size={13} />{busy ? 'Writing…' : 'Export PDF'}</button>
        </>}
        <p className="text-muted text-cap mb-0">An engineering estimator for ranking hotspots{project.mode === 'board' ? ' and finding how much load a board can take' : ', comparing placements and finding weak solder joints'}. Not a certified replacement for Ansys.</p>
      </Section>
      {!results && <Section title="Next"><button className="btn" onClick={() => set({ step: 6 })}>Go to simulate</button></Section>}
    </>
  )
}
