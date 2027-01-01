// Step 6, copper current: connectors, current paths from the netlist, and the Joule heat they add to the board.
import { Plus, Trash2 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import { Badge, NumberField, Section, Select } from '../components/ui'
import { useStore } from '../store'

const KINDS: [string, string][] = [['', 'not set'], ['power', 'Power'], ['pyro', 'Pyro'], ['signal', 'Signal']]
type Path = { net: string; source: string; amps: number | null; sinks: { ref: string; amps?: number | null }[]; temp_C?: number | null }

export function Connectors() {
  const project = useStore((s) => s.project)!
  const edit = useStore((s) => s.edit)
  const rows = project.bodies.filter((b) => b.part === 'connector' && b.ref)
  const list: any[] = project.connectors ?? []
  if (!rows.length) return null
  const get = (ref: string) => list.find((c) => c.ref === ref) ?? { ref, kind: '', amps: null }
  // The service keeps the pyro channels in step with this table (core/pyro.py), so the page takes them back after a change.
  // Only them: adopt() would empty the undo history.
  const put = async (ref: string, patch: { kind?: string; amps?: number | null }) => {
    const pyro = get(ref).kind === 'pyro' || patch.kind === 'pyro'
    edit((p) => { const rest = (p.connectors ?? []).filter((c: any) => c.ref !== ref); p.connectors = [...rest, { ...get(ref), ...patch }] }, `conn${ref}`)
    if (!pyro) return
    try { await useStore.getState().flush(); const { project: saved } = await api('state')
      useStore.setState((s) => ({ project: { ...s.project!, power: { ...s.project!.power, pyros: saved.power?.pyros ?? [] } } }))
    } catch (e) { useStore.getState().fail(e) }
  }
  return (
    <Section title="Connectors">
      <p className="text-muted mt-0">Say what each connector carries. The current is yours to enter: nothing is assumed, and an empty current means unknown. Setting a connector to Pyro creates its channel under Pyro channels; changing it back removes the channel.</p>
      <table><thead><tr><th>Connector</th><th>Kind</th><th>Current A</th></tr></thead><tbody>
        {rows.map((b) => (
          <tr key={b.id}><td>{b.ref}</td>
            <td><Select tip={`Kind of ${b.ref}`} value={get(b.ref!).kind} options={KINDS} onChange={(kind) => put(b.ref!, { kind })} /></td>
            <td><NumberField label={`Current of ${b.ref}`} tip={get(b.ref!).kind === 'pyro' ? 'Peak current while the channel fires' : 'Steady current through the connector'} optional min={0} value={get(b.ref!).amps} onChange={(amps) => put(b.ref!, { amps })} /></td></tr>
        ))}
      </tbody></table>
      {rows.some((b) => !get(b.ref!).kind || get(b.ref!).amps == null) && <p className="text-amber mb-0">{rows.filter((b) => !get(b.ref!).kind || get(b.ref!).amps == null).map((b) => b.ref).join(', ')}: kind or current unknown.</p>}
    </Section>
  )
}

export function CopperCurrents() {
  const project = useStore((s) => s.project)!
  const edit = useStore((s) => s.edit)
  const { fail, note } = useStore.getState()
  const [nets, setNets] = useState<Record<string, string[]> | null>(null)
  const [paths, setPaths] = useState<Path[]>(project.currents?.paths ?? [])
  const [busy, setBusy] = useState(false)
  const fab = project.fab
  useEffect(() => { if (fab?.netlist_file) api('currents/nets').then(setNets, () => setNets(null)) }, [fab?.netlist_file])
  if (!fab?.copper?.length || !fab.netlist_file) return <Section title="Copper current"><p className="text-muted m-0">Needs Gerber and drill files and an IPC-D-356 netlist (Fab data step).</p></Section>
  const connectors = (project.connectors ?? []).filter((c: any) => c.kind && c.kind !== 'pyro' && c.amps)      // a pyro current is a pulse, not a steady path
  const set = (i: number, patch: Partial<Path>) => setPaths(paths.map((p, j) => (j === i ? { ...p, ...patch } : p)))
  const solve = async () => {
    setBusy(true)
    try {
      await useStore.getState().flush()
      await useStore.getState().adopt(await api('currents/run', { json: { paths, use: project.currents?.use ?? true } }))
      note(`Solved ${paths.length} current path(s)`)
    } catch (e) { fail(e) } finally { setBusy(false) }
  }
  const res: any[] = project.currents?.results ?? []
  return (
    <Section title="Copper current" actions={<button className="btn" disabled={!nets} onClick={() => setPaths([...paths, { net: '', source: '', amps: connectors[0]?.amps ?? null, sinks: [] }])}><Plus size={13} />Path</button>}>
      <p className="text-muted mt-0">Choose a net, the part where the current enters, and the parts it flows to. The solver finds the voltage drop, heat and current density in the copper you loaded.</p>
      {paths.map((p, i) => {
        const refs = nets?.[p.net] ?? []
        return (
          <div key={i} className="border-line mb-2 grid grid-cols-2 gap-2 border p-2">
            <Select label="Net" tip="Net the current flows on" value={p.net} options={[['', 'choose net'], ...Object.keys(nets ?? {}).map((n) => [n, n] as [string, string])]} onChange={(net) => set(i, { net, source: '', sinks: [] })} />
            <Select label="Enters at" tip="Part where the current enters" value={p.source} options={[['', 'choose part'], ...refs.map((r) => [r, r] as [string, string])]} onChange={(source) => set(i, { source, sinks: p.sinks.filter((s) => s.ref !== source), amps: connectors.find((c: any) => c.ref === source)?.amps ?? p.amps })} />
            <NumberField label="Current" unit="A" tip="Current entering at the source" min={0} value={p.amps} onChange={(amps) => set(i, { amps })} />
            <NumberField label="Copper temperature" unit="°C" tip="Resistivity rises with temperature. Empty uses the ground ambient" optional value={p.temp_C} onChange={(temp_C) => set(i, { temp_C })} />
            <div className="col-span-2">
              <span className="cap">Flows to</span>
              {refs.filter((r) => r !== p.source).map((r) => {
                const s = p.sinks.find((x) => x.ref === r)
                return (
                  <div key={r} className="mt-1 flex items-center gap-2">
                    <label className="flex w-24 items-center gap-1"><input type="checkbox" checked={!!s} onChange={(e) => set(i, { sinks: e.target.checked ? [...p.sinks, { ref: r }] : p.sinks.filter((x) => x.ref !== r) })} />{r}</label>
                    {s && <NumberField label={`Current into ${r}`} unit="A" tip="Leave empty to share what remains equally" optional min={0} value={s.amps} onChange={(amps) => set(i, { sinks: p.sinks.map((x) => (x.ref === r ? { ...x, amps } : x)) })} />}
                  </div>
                )
              })}
            </div>
            <button className="btn btn-danger col-span-2" onClick={() => setPaths(paths.filter((_, j) => j !== i))}><Trash2 size={13} />Remove path</button>
          </div>
        )
      })}
      {paths.length > 0 && <button className="btn btn-primary" disabled={busy} onClick={solve}>{busy ? 'Solving…' : 'Solve current paths'}</button>}
      {res.length > 0 && (
        <>
          <label className="mt-3 flex items-center gap-2"><input type="checkbox" checked={project.currents.use !== false} onChange={(e) => edit((p) => { p.currents.use = e.target.checked })} />Add this Joule heat to the thermal model</label>
          <table className="mt-2"><thead><tr><th>Net</th><th>I A</th><th>Drop mV</th><th>R mΩ</th><th>Heat mW</th><th>Peak A/mm²</th></tr></thead><tbody>
            {res.map((r, i) => <tr key={i} title={r.notes.join(' ')}><td>{r.net}</td><td className="num">{r.amps.toFixed(2)}</td><td className="num">{(r.drop_V[0] * 1e3).toFixed(2)}</td><td className="num">{r.resistance_mOhm.toFixed(2)}</td><td className="num">{(r.joule_W * 1e3).toFixed(2)}</td><td className="num">{r.peak_A_per_mm2.toFixed(1)}</td></tr>)}
          </tbody></table>
          {res.map((r, i) => <p key={i} className="text-dense text-muted mb-0">{r.net}: {r.notes.join(' ')} {r.peak_at_mm && `Peak current density at (${r.peak_at_mm[0].toFixed(1)}, ${r.peak_at_mm[1].toFixed(1)}) mm on ${r.peak_layer}.`}</p>)}
        </>
      )}
    </Section>
  )
}

/** Copper Joule heat on the board, drawn from the solved paths. */
export function CopperMap({ results }: { results: any[] }) {
  const ref = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    const c = ref.current
    if (!c || !results.length) return
    const grids = results.map((r) => r.map)
    const h = Math.max(...grids.map((g) => g.watts.length)), w = Math.max(...grids.map((g) => g.watts[0].length))
    c.width = w; c.height = h
    const ctx = c.getContext('2d')!
    const sum = Array.from({ length: h }, (_, y) => Array.from({ length: w }, (_, x) => grids.reduce((a, g) => a + (g.watts[y]?.[x] ?? 0), 0)))
    const max = Math.max(...sum.flat(), 1e-12)
    const img = ctx.createImageData(w, h)
    sum.forEach((row, y) => row.forEach((v, x) => { const t = Math.sqrt(v / max); const o = (y * w + x) * 4; img.data.set([255 * t, 176 * t, 40 + 60 * t, v > 0 ? 80 + 175 * t : 0], o) }))
    ctx.putImageData(img, 0, 0)
  }, [JSON.stringify(results.map((r) => r.joule_W))])
  if (!results.length) return null
  return <canvas ref={ref} className="border-line bg-void w-full border" style={{ imageRendering: 'pixelated', maxHeight: 260, objectFit: 'contain' }} aria-label="Joule heat in the copper" />
}
