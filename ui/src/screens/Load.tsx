// PCB only mode, Load step: what feeds the board, what it has to deliver, and the air around it.
import { Check, Plus, Trash2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { api } from '../api'
import { Badge, NumberField, Section, Select, TextField, fmt } from '../components/ui'
import { useStore, type Project } from '../store'

const REGULATORS = ['ldo', 'buck', 'boost']
const IN_PATH = ['mosfet', 'diode', 'resistor']
const RATED = 'datasheet rated current'

/** Currents, heat and assumptions at the entered loads, worked out by the service (core/loads.py) so the page never has its own copy of the rules. */
export function useLoads() {
  const project = useStore((s) => s.project)!
  const [got, setGot] = useState<any>(null)
  const { mode, components, load, environment, pcb, custom_materials, power, solver } = project
  const ask = JSON.stringify({ mode, components, load, environment, pcb, custom_materials, power, solver, bodies: project.bodies.filter((b) => b.role === 'pcb') })
  useEffect(() => {
    if (mode !== 'board') return
    let live = true
    const t = setTimeout(() => api('loads', { json: JSON.parse(ask) }).then((r) => live && setGot(r), useStore.getState().fail), 200)
    return () => { live = false; clearTimeout(t) }
  }, [ask])
  return got
}

export function addRails(p: Project) {
  const outputs: any[] = ((p.load ??= {}).outputs ??= [])
  for (const c of p.components.filter((c) => REGULATORS.includes(c.type) && !outputs.some((o) => o.from === c.id)))
    outputs.push({ id: `L${Date.now().toString(36)}${outputs.length}`, name: `${c.vout ? `${c.vout} V rail` : 'Rail'} of ${c.name}`, from: c.id, amps: null })
}

export function Assumptions({ list }: { list?: string[] }) {
  if (!list?.length) return null
  return <ul className="text-dense m-0 list-disc pl-4" data-testid="assumptions">{list.map((t) => <li key={t}>{t}</li>)}</ul>
}

export function Load() {
  const project = useStore((s) => s.project)!
  const edit = useStore((s) => s.edit)
  const got = useLoads()
  const load = project.load ?? {}
  const supply = load.supply ?? {}
  const outputs: any[] = load.outputs ?? []
  const regs = project.components.filter((c) => REGULATORS.includes(c.type))
  const path = project.components.filter((c) => IN_PATH.includes(c.type))
  const fets = project.components.filter((c) => c.type === 'mosfet')
  const driving = new Set(outputs.filter((o) => o.pulse_ms != null).map((o) => o.driver))
  const bare = regs.filter((c) => !outputs.some((o) => (o.from ?? got?.delivered?.[o.id]) === c.id))
  const put = (change: (l: any) => void, key = '') => edit((p) => change((p.load ??= {})), key && `load${key}`)
  const row = (i: number, patch: object, key = '') => put((l) => Object.assign(l.outputs[i], patch), key && `${i}${key}`)
  const feeds: [string, string][] = [['supply', 'Supply'], ...regs.map((c) => [c.id, c.name] as [string, string])]
  const rail = (id: string) => got?.rails?.find((r: any) => r.id === id)
  const heat = (id: string) => got?.preview?.find((r: any) => r.id === id)
  const over = new Set((got?.over ?? []).map((o: any) => o[0]))
  return (
    <>
      <Section title="Supply">
        <div className="grid grid-cols-3 gap-2">
          <NumberField label="Lowest voltage" unit="V" tip="A drained battery or a supply at its lower tolerance. A converter draws the most current here" optional min={0} placeholder="same as highest" value={supply.v_min} onChange={(v_min) => put((l) => { l.supply = { ...l.supply, v_min } }, 'vmin')} />
          <NumberField label="Highest voltage" unit="V" tip="A full battery. An LDO is hottest here" min={0} value={supply.v_max} onChange={(v_max) => v_max != null && put((l) => { l.supply = { ...l.supply, v_max } }, 'vmax')} />
          <NumberField label="Rated current" unit="A" tip="What the supply can deliver. Loads are cut to fit it" optional min={0} placeholder="no limit" value={supply.i_max} onChange={(i_max) => put((l) => { l.supply = { ...l.supply, i_max } }, 'imax')} />
        </div>
        {got?.supply?.amps != null && <p className="num mb-0" data-testid="supply-current">Draws {fmt(got.supply.amps, 2)} A from the supply at {fmt(got.supply.v_min, 1)} V{over.has('supply') && <> <Badge level="caution" text="cut to its rating" /></>}</p>}
      </Section>

      <Section title="Largest load of each output" actions={<>
        {bare.length > 0 && <button className={`btn ${outputs.length ? '' : 'btn-primary'}`} onClick={() => edit(addRails)} data-testid="add-rails"><Plus size={13} />A row for every rail</button>}
        <button className="btn" onClick={() => put((l) => { (l.outputs ??= []).push({ id: `L${Date.now().toString(36)}`, name: `Connector ${outputs.length + 1}`, from: null, amps: null }) })}><Plus size={13} />Output</button>
        <button className="btn" onClick={() => put((l) => { (l.outputs ??= []).push({ id: `L${Date.now().toString(36)}`, name: 'Pyro', from: null, amps: null, pulse_ms: 50 }) })}><Plus size={13} />Pyro pulse</button>
      </>}>
        <p className="text-muted text-dense mt-0">The most each rail or connector has to deliver, all at the same time. Do not enter absolute maximum ratings. A rail that feeds only other regulators needs no row.</p>
        {outputs.map((o, i) => {
          const from = o.from ?? got?.delivered?.[o.id] ?? 'supply'
          const reg = regs.find((c) => c.id === from)
          const pulse = o.pulse_ms != null
          return (
            <div key={o.id} className="border-line mb-2 border p-2" data-testid="load-row">
              <div className="grid grid-cols-[1fr_1fr_1fr_auto] items-end gap-2">
                <TextField label="Output" tip="A rail or a connector" value={o.name} onChange={(name) => row(i, { name }, 'name')} />
                <Select label={o.from ? 'Delivered by' : 'Delivered by (auto)'} tip="The regulator that makes this rail, or the supply directly. Filled in from the name of the row until you choose" value={from} options={feeds} onChange={(from) => row(i, { from, ...(o.assumed ? { amps: null, assumed: null } : {}) })} />
                <NumberField label={pulse ? 'Pulse current' : 'Maximum load'} unit="A" tip="Your own figure for this design" min={0} value={o.amps} onChange={(amps) => amps != null && row(i, { amps, assumed: null }, 'amps')} />
                <button className="btn btn-danger" aria-label={`Remove ${o.name}`} onClick={() => put((l) => { l.outputs.splice(i, 1) })}><Trash2 size={13} /></button>
              </div>
              {pulse && (
                <div className="mt-2 grid grid-cols-2 gap-2">
                  <NumberField label="Pulse length" unit="ms" tip="How long the pyro is on. It adds no steady heat" min={0.1} value={o.pulse_ms} onChange={(pulse_ms) => pulse_ms != null && row(i, { pulse_ms }, 'ms')} />
                  <Select label="Switched by" tip="The MOSFET this pulse runs through" value={o.driver ?? ''} options={[['', 'choose MOSFET'], ...fets.map((c) => [c.id, c.name] as [string, string])]} onChange={(driver) => row(i, { driver: driver || null })} />
                </div>
              )}
              {o.assumed && <p className="mt-1 mb-0"><Badge level="caution" text={`Assumption you accepted: ${o.assumed}`} /></p>}
              {o.amps == null && !pulse && Number(reg?.iout_max) > 0 && (
                <p className="text-dense mt-1 mb-0">Not known? {reg.name} is rated for {reg.iout_max} A. <button className="btn" onClick={() => row(i, { amps: Number(reg.iout_max), assumed: RATED })}><Check size={13} />Assume the rated {reg.iout_max} A</button></p>
              )}
            </div>
          )
        })}
        {!outputs.length && <p className="text-muted m-0">No loads yet. Nothing is assumed for you: the simulation needs at least the load of every regulator.</p>}
        {got?.over?.length > 0 && got.over.map(([key, rated, asked]: [string, number, number]) => <p key={key} className="mb-0"><Badge level="caution" text={`${key === 'supply' ? 'The supply' : regs.find((c) => c.id === key)?.name} is asked for ${fmt(asked, 2)} A but rated for ${rated} A: loads are cut to fit`} /></p>)}
      </Section>

      {(regs.length > 0 || path.length > 0) && (
        <Section title="Power path">
          {regs.length > 0 && (
            <table data-testid="rails"><thead><tr><th>Regulator</th><th>Input from</th><th>Input V</th><th>Output V</th><th>Current A</th><th>Rated A</th><th>Heat W</th></tr></thead><tbody>
              {regs.map((c) => (
                <tr key={c.id}><td>{c.name}</td>
                  <td><Select tip={`What feeds ${c.name}`} value={load.fed_by?.[c.id] ?? 'supply'} options={feeds.filter(([v]) => v !== c.id)} onChange={(v) => put((l) => { l.fed_by = { ...l.fed_by, [c.id]: v } })} /></td>
                  <td className="num">{fmt(rail(c.id)?.vin, 1)}</td><td className="num">{fmt(rail(c.id)?.volts, 1)}</td><td className="num">{fmt(rail(c.id)?.amps, 2)}</td><td className="num">{rail(c.id)?.rated ?? '–'}</td><td className="num">{fmt(heat(c.id)?.watts, 2)}</td></tr>
              ))}
            </tbody></table>
          )}
          {path.length > 0 && (
            <table className="mt-3"><thead><tr><th>Part in the path</th><th>Current through it</th><th>Heat W</th></tr></thead><tbody>
              {path.map((c) => (
                <tr key={c.id}><td>{c.name}</td>
                  <td>{driving.has(c.id) ? 'Pyro pulse only' : <Select tip={`Current through ${c.name}`} value={load.carries?.[c.id] ?? ''} onChange={(v) => put((l) => { l.carries = { ...l.carries, [c.id]: v || null } })}
                    options={[['', 'choose'], ['none', 'No steady current'], ['supply', 'All of the supply'], ...regs.map((r) => [r.id, `Output of ${r.name}`] as [string, string]), ...outputs.filter((o) => o.pulse_ms == null).map((o) => [o.id, o.name] as [string, string])]} />}</td>
                  <td className="num">{heat(c.id)?.error ? '–' : fmt(heat(c.id)?.watts, 3)}</td></tr>
              ))}
            </tbody></table>
          )}
        </Section>
      )}

      <Surroundings />
      <Section title="What the result will assume"><Assumptions list={got?.assumptions} /></Section>
    </>
  )
}

function Surroundings() {
  const env = useStore((s) => s.project!.environment)
  const targets = useStore((s) => s.project!.targets)
  const pcb = useStore((s) => s.project!.bodies.find((b) => b.role === 'pcb'))
  const edit = useStore((s) => s.edit)
  const set = (patch: object, key = '') => edit((p) => Object.assign(p.environment, patch), key && `env${key}`)
  return (
    <Section title="Surroundings and limits">
      <div className="grid grid-cols-3 gap-2">
        <NumberField label="Highest air temperature" unit="°C" tip="The hottest air the board will work in" value={env.ground_ambient_C} onChange={(v) => v != null && set({ ground_ambient_C: v }, 'amb')} />
        <Select label="Orientation" tip="Air rises off a level board from above and gets trapped below it" value={env.orientation ?? 'level'} options={[['level', 'Level, parts up'], ['level_down', 'Level, parts down'], ['vertical', 'On edge']]} onChange={(orientation) => set({ orientation })} />
        <NumberField label="Altitude" unit="m" tip="Thinner air cools less" optional min={0} max={12000} placeholder="0" value={env.altitude_m} onChange={(altitude_m) => set({ altitude_m }, 'alt')} />
        <NumberField label="Keep below Tj max by" unit="K" tip="The limit of every part is its datasheet maximum minus this. Margins and the safe load both use that limit" min={0} value={targets.tj_margin_K} onChange={(v) => v != null && edit((p) => { p.targets.tj_margin_K = v }, 'tjm')} />
        <NumberField label="Board emissivity" tip="Solder mask is close to 0.9, bare copper to 0.05" optional min={0} max={1} placeholder="0.9" value={pcb?.emissivity} onChange={(emissivity) => edit((p) => { const b = p.bodies.find((x) => x.role === 'pcb'); if (b) b.emissivity = emissivity }, 'eps')} />
        <label className="flex items-center gap-2 self-end pb-1"><input type="checkbox" checked={env.radiation !== false} onChange={(e) => set({ radiation: e.target.checked })} />Radiation</label>
      </div>
    </Section>
  )
}
