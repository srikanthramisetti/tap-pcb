// Step 1: fabrication files. Gerber and drill give the real copper; the table lets the user correct what was guessed.
import { Eye, EyeOff, Upload } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api, upload } from '../api'
import { Badge, NumberField, Section, Select } from '../components/ui'
import { useStore } from '../store'

const KINDS = ['copper', 'mask', 'silk', 'paste', 'outline', 'drill', 'other']
const SIDES = ['top', 'bottom', 'inner', 'none']
const COLOURS = ['#ff5050', '#50c8ff', '#ffc83c', '#78ff8c', '#ff78ff', '#c8c8c8']

export async function importFab(files: File[]) {
  const s = useStore.getState()
  s.set({ job: { kind: 'import', fraction: 0.5, message: `reading ${files.length} fabrication file(s)` }, error: null })
  try {
    await s.flush()
    await s.adopt(await upload('fab', 'files', files))
    s.note('Fabrication data read')
  } catch (e) { s.fail(e) } finally { useStore.setState({ job: null }) }
}

export function FabData() {
  const fab = useStore((s) => s.project)!.fab
  const picker = useRef<HTMLInputElement>(null)
  return (
    <>
      <Section title="Fabrication files">
        <button className="border-line hover:border-cyan bg-raised/40 text-muted flex w-full cursor-pointer flex-col items-center gap-2 border border-dashed py-6" onClick={() => picker.current?.click()}>
          <Upload size={20} />
          <span>Drop Gerber, drill, pick-and-place and netlist files, or a zip</span>
          <span className="text-dense">Gerber RS-274X/X2, Excellon, IPC-D-356, position CSV. Several drops add to each other.</span>
        </button>
        <input ref={picker} type="file" multiple hidden data-testid="fab-input"
          onChange={(e) => { importFab([...(e.target.files ?? [])]); e.target.value = '' }} />
        {fab && <button className="btn btn-danger mt-2" onClick={async () => useStore.getState().adopt(await api('fab', { method: 'DELETE' }))}>Remove fabrication data</button>}
      </Section>
      {fab ? <Loaded fab={fab} /> : (
        <Section title="Why these files are needed">
          <p className="m-0">Heat spreads through the copper of your board: its traces, pours, planes and vias. It is read from these files and never estimated. Needed: every copper layer, the board outline and the drill files. Solder mask and paste show where the parts are soldered.</p>
          <p className="mt-2 mb-0">No temperature, heat flow or safe load is shown until they are loaded.</p>
        </Section>
      )}
    </>
  )
}

function Loaded({ fab }: { fab: any }) {
  const [shown, setShown] = useState<string[]>([])
  const first = useRef(true)
  useEffect(() => {   // first load: copper and outline on
    if (first.current) {
      first.current = false
      const top = fab.layers.find((l: any) => l.kind === 'copper')
      setShown(fab.layers.filter((l: any) => l === top || l.kind === 'outline' || l.kind === 'drill').map((l: any) => l.file))
    }
  }, [fab])
  const correct = async (file: string, change: { kind?: string; side?: string; plated?: boolean }) => {
    const l = fab.layers.find((x: any) => x.file === file)
    const overrides = { ...fab.overrides, [file]: { ...fab.overrides?.[file], kind: l.kind, side: l.side, ...change } }
    try { await useStore.getState().adopt(await api('fab/layers', { json: { overrides } })) } catch (e) { useStore.getState().fail(e) }
  }
  return (
    <>
      <Section title="Checks">
        <div className="flex flex-col gap-1">
          {fab.checks.map((c: any, i: number) => (
            <div key={i} className="flex items-start gap-2"><Badge level={c.level === 'warn' ? 'caution' : c.level === 'ok' ? 'ok' : 'info'} /><span>{c.text}</span></div>
          ))}
        </div>
      </Section>
      <Stackup fab={fab} />
      <Alignment fab={fab} />
      <Section title="Layer viewer"><Viewer fab={fab} files={shown} /></Section>
      <Section title={`Layers (${fab.layers.length} files)`}>
        <p className="text-muted mt-0">Guessed from the file attributes and names. Correct any row that is wrong.</p>
        <table className="w-full">
          <thead><tr><th></th><th>File</th><th>Type</th><th>Side or holes</th></tr></thead>
          <tbody>
            {fab.layers.map((l: any) => {
              const on = shown.includes(l.file)
              return (
                <tr key={l.file}>
                  <td><button className="btn !p-1" aria-label={`${on ? 'Hide' : 'Show'} ${l.file}`} onClick={() => setShown(on ? shown.filter((x) => x !== l.file) : [...shown, l.file])}>{on ? <Eye size={13} /> : <EyeOff size={13} />}</button></td>
                  <td className="break-all" title={l.file}>{l.file}{!l.auto && <span className="text-cyan"> (edited)</span>}</td>
                  <td><select value={l.kind} onChange={(e) => correct(l.file, { kind: e.target.value })}>{KINDS.map((k) => <option key={k}>{k}</option>)}</select></td>
                  <td>{l.kind === 'drill'
                    ? <select aria-label={`Holes of ${l.file}`} value={l.plated == null ? '' : String(l.plated)} onChange={(e) => e.target.value && correct(l.file, { plated: e.target.value === 'true' })}><option value="">plated?</option><option value="true">plated</option><option value="false">not plated</option></select>
                    : <select value={l.side} onChange={(e) => correct(l.file, { side: e.target.value })}>{SIDES.map((k) => <option key={k}>{k}</option>)}</select>}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </Section>
      <Section title="Copper measured from the files">
        <table className="w-full">
          <thead><tr><th>Layer</th><th>Copper area</th></tr></thead>
          <tbody>{fab.copper.map((c: any) => <tr key={c.file}><td>{c.name}</td><td>{(c.fraction * 100).toFixed(1)} %</td></tr>)}</tbody>
        </table>
        <p className="text-muted mb-0">Share of the board area, for information. The heat flow uses the copper itself, trace by trace, not this share.</p>
      </Section>
      <Section title="Other data found">
        <p className="m-0">Pick and place: {fab.pnp_file ? `${fab.pnp_file} (${fab.parts.length} parts)` : 'none'}<br />
          Netlist: {fab.netlist_file ? `${fab.netlist_file} (${fab.nets} nets, ${fab.net_pins} pins)` : 'none'}<br />
          IPC-2581: {fab.ipc2581.length ? `${fab.ipc2581.join(', ')} (detected, not read yet)` : 'none'}<br />
          Drill hits: {fab.holes.length}</p>
        {!fab.holes.some((h: any) => h.plated !== false) && <label className="mt-2 flex items-center gap-2"><input type="checkbox" checked={!!fab.no_holes} onChange={(e) => useStore.getState().edit((p) => { p.fab.no_holes = e.target.checked })} />This board has no plated holes and no vias</label>}
      </Section>
    </>
  )
}

const JOB = (fab: any) => `job file ${fab.job?.file ?? ''}`.trim()

/** The fab stack-up. Gerber files do not hold it, so nothing is filled in without the user: the job file's values need a click. */
function Stackup({ fab }: { fab: any }) {
  const pcb = useStore((s) => s.project!.pcb) ?? {}
  const body = useStore((s) => s.project!.bodies.find((b) => b.role === 'pcb'))
  const edit = useStore((s) => s.edit)
  const order: Record<string, number> = { top: 0, inner: 1, bottom: 2 }
  const layers: any[] = [...fab.copper].sort((a: any, b: any) => (order[a.side] ?? 1) - (order[b.side] ?? 1) || (a.order ?? 0) - (b.order ?? 0))
  const n = layers.length
  const cu: (number | null)[] = Array.from({ length: n }, (_, i) => pcb.copper_um?.[i] ?? null)
  const die: (number | null)[] = Array.from({ length: Math.max(n - 1, 0) }, (_, i) => pcb.dielectric_mm?.[i] ?? null)
  const put = (key: string, value: any, source: string) => edit((p) => { p.pcb = { ...(p.pcb ?? {}), [key]: value, source: { ...(p.pcb?.source ?? {}), [key]: source } } }, `pcb${key}`)
  const stack: any[] = fab.job?.stack ?? []
  const jobCu = stack.filter((x) => x.kind === 'copper' && x.mm).map((x) => +(x.mm * 1000).toFixed(2))
  const jobDie = stack.filter((x) => x.kind === 'dielectric' && x.mm).map((x) => x.mm)
  const usable = n > 0 && jobCu.length === n && jobDie.length === n - 1
  const from = (key: string) => pcb.source?.[key] ?? pcb.source?.all
  const full = cu.every((v) => v) && die.every((v) => v)
  const total = cu.reduce((a: number, v) => a + (v ?? 0) / 1000, 0) + die.reduce((a: number, v) => a + (v ?? 0), 0)
  const drawn = body && Math.min(...body.bbox[0].map((v, i) => body.bbox[1][i] - v))
  if (!n) return null
  return (
    <Section title="Fab stack-up" actions={usable && <button className="btn" data-testid="stack-from-job" onClick={() => edit((p) => { p.pcb = { ...(p.pcb ?? {}), copper_um: jobCu, dielectric_mm: jobDie, source: { ...(p.pcb?.source ?? {}), copper_um: JOB(fab), dielectric_mm: JOB(fab) } } })}>Use the job file's values</button>}>
      <p className="mt-0">Gerber files do not hold these thicknesses. Enter them from your fabricator's stack-up. Nothing is assumed.</p>
      {usable && <p className="text-dense text-muted mt-0">{JOB(fab)} says: copper {jobCu.join(' / ')} µm, dielectric {jobDie.join(' / ')} mm. It holds what was set in the design tool; compare it with your fabricator's.</p>}
      <table data-testid="stackup"><thead><tr><th>Layer</th><th>Thickness</th><th>From</th></tr></thead><tbody>
        {layers.flatMap((l, i) => [
          <tr key={l.file}><td>{l.name}</td><td><NumberField label={`Copper ${i + 1}`} unit="µm" tip="Finished copper thickness. 1 oz is about 35 µm" min={1} max={500} value={cu[i]} onChange={(v) => v && put('copper_um', cu.map((x, j) => (j === i ? v : x)), 'user entry')} /></td><td className="text-dense text-muted">{cu[i] ? from('copper_um') ?? 'user entry' : <Badge level="caution" text="not entered" />}</td></tr>,
          ...(i < n - 1 ? [<tr key={l.file + 'd'}><td className="text-muted">Dielectric {i + 1} to {i + 2}</td><td><NumberField label={`Dielectric ${i + 1}`} unit="mm" tip="Laminate or prepreg between these two copper layers, after pressing" min={0.01} max={10} value={die[i]} onChange={(v) => v && put('dielectric_mm', die.map((x, j) => (j === i ? v : x)), 'user entry')} /></td><td className="text-dense text-muted">{die[i] ? from('dielectric_mm') ?? 'user entry' : <Badge level="caution" text="not entered" />}</td></tr>] : []),
        ])}
        <tr><td>Plating in the holes</td><td><NumberField label="Via plating" unit="µm" tip="Copper on the wall of a plated hole. Ask your fabricator" min={1} max={200} value={pcb.plating_um} onChange={(v) => v && put('plating_um', v, 'user entry')} /></td><td className="text-dense text-muted">{pcb.plating_um ? from('plating_um') ?? 'user entry' : <Badge level="caution" text="not entered" />}</td></tr>
      </tbody></table>
      {full && <p className="num text-dense mb-0">Total {total.toFixed(2)} mm{drawn ? `; the STEP board is ${drawn.toFixed(2)} mm thick` : ''}.{drawn && Math.abs(total - drawn) > 0.1 * drawn ? <> <Badge level="caution" text="more than 10 % apart: check the stack-up" /></> : ''}</p>}
    </Section>
  )
}

/** How the copper sits on the 3D board: found from the solder paste under the parts, checked by eye with a layer drawn over the model. */
function Alignment({ fab }: { fab: any }) {
  const bodies = useStore((s) => s.project!.bodies)
  const overlay = useStore((s) => s.overlay)
  const { edit, set } = useStore.getState()
  const pcb = bodies.find((b) => b.role === 'pcb')
  const align = fab.align ?? {}
  const at = usePlacement()
  if (!pcb) return <Section title="Copper alignment"><p className="text-muted m-0">Import the PCB STEP model, then the copper is laid on it here.</p></Section>
  if (!fab.outline) return null
  const put = (patch: object) => edit((p) => { p.fab.align = { ...(p.fab.align ?? {}), confirmed: undefined, ...patch } }, 'align')
  const manual = ['swap', 'flip_u', 'flip_v'].some((k) => align[k] != null)
  const turn = (k: string, v: boolean) => put({ ...(at ? { swap: at.cfg.swap, flip_u: at.cfg.flip_u, flip_v: at.cfg.flip_v } : {}), [k]: v })
  const good = at && !at.problems.length
  return (
    <Section title="Copper alignment to the 3D board">
      <div className="mb-2 flex items-start gap-2" data-testid="alignment"><Badge level={!at ? 'info' : good ? 'ok' : 'caution'} />
        <span>{!at ? 'Working out how the copper sits on the board…' : <>
          {at.score != null && <>{(at.score * 100).toFixed(0)} % of the {at.by} lies under or beside a part{at.second != null && <> (the next best orientation: {(at.second * 100).toFixed(0)} %)</>}. </>}
          {align.confirmed ? 'You confirmed this fit.' : manual ? 'Orientation set by you.' : at.score != null ? 'Orientation found automatically.' : ''}</>}
          {at?.problems.map((m: string) => <span key={m} className="text-amber block">{m}</span>)}</span></div>
      <Select label="Show this layer over the 3D board" tip="The parts are drawn as outlines on top of it: their pads must lie under them" value={overlay ?? ''} options={[['', 'none'], ...fab.layers.map((l: any) => [l.file, `${l.name}: ${l.file}`] as [string, string])]} onChange={(v) => set({ overlay: v || null })} />
      <div className="mt-2 grid grid-cols-3 gap-2">
        {([['swap', 'Swap X and Y'], ['flip_u', 'Mirror along the first axis'], ['flip_v', 'Mirror along the second axis']] as const).map(([k, l]) => (
          <label key={k} className="flex items-center gap-2"><input type="checkbox" checked={!!(at?.cfg[k] ?? align[k])} onChange={(e) => turn(k, e.target.checked)} />{l}</label>))}
        <NumberField label="Shift first axis" unit="mm" tip="Moves the copper along the first board axis" value={align.du ?? 0} onChange={(du) => put({ du: du ?? 0 })} />
        <NumberField label="Shift second axis" unit="mm" tip="Moves the copper along the second board axis" value={align.dv ?? 0} onChange={(dv) => put({ dv: dv ?? 0 })} />
        {(manual || align.du || align.dv || align.confirmed) && <button className="btn self-end" onClick={() => edit((p) => { p.fab.align = {} })}>Back to automatic</button>}
      </div>
      {!align.confirmed && <button className={`btn mt-2 ${good ? '' : 'btn-primary'}`} data-testid="confirm-alignment" onClick={() => put({ ...(at ? { swap: at.cfg.swap, flip_u: at.cfg.flip_u, flip_v: at.cfg.flip_v } : {}), confirmed: true })}>The copper fits the board</button>}
    </Section>
  )
}

/** The match the service found, asked again when the alignment, the files or the board change. */
export function usePlacement() {
  const [at, setAt] = useState<any>(null)
  const key = useStore((s) => JSON.stringify([s.project?.fab?.digest, s.project?.fab?.overrides, s.project?.fab?.align, s.project?.placement, s.project?.bodies.map((b) => [b.id, b.role])]))
  useEffect(() => {
    let live = true
    const s = useStore.getState()
    if (!s.project?.fab?.outline || !s.project.bodies.some((b) => b.role === 'pcb')) { setAt(null); return }
    s.flush().then(() => api('fab/placement')).then((r) => live && setAt(r), () => live && setAt(null))
    return () => { live = false }
  }, [key])
  return at
}

function Viewer({ fab, files }: { fab: any; files: string[] }) {
  const [url, setUrl] = useState<string | null>(null)
  const [view, setView] = useState({ z: 1, x: 0, y: 0 })
  const drag = useRef<{ x: number; y: number } | null>(null)
  const key = files.join('|') + fab.layers.map((l: any) => l.file + l.kind).join()
  useEffect(() => {
    let live: string | null = null
    if (!files.length) { setUrl(null); return }
    api<Blob>(`fab/render?files=${encodeURIComponent(files.join('|'))}`).then((b) => { live = URL.createObjectURL(b); setUrl(live) }, () => setUrl(null))
    return () => { if (live) URL.revokeObjectURL(live) }
  }, [key])
  return (
    <>
    <div className="border-line bg-void relative h-80 cursor-grab overflow-hidden border" data-testid="fab-view"
      onWheel={(e) => setView((v) => ({ ...v, z: Math.min(40, Math.max(0.5, v.z * (e.deltaY < 0 ? 1.15 : 1 / 1.15))) }))}
      onPointerDown={(e) => { drag.current = { x: e.clientX, y: e.clientY }; e.currentTarget.setPointerCapture(e.pointerId) }}
      onPointerMove={(e) => { if (drag.current) { const d = drag.current; drag.current = { x: e.clientX, y: e.clientY }; setView((v) => ({ ...v, x: v.x + e.clientX - d.x, y: v.y + e.clientY - d.y })) } }}
      onPointerUp={() => { drag.current = null }} onDoubleClick={() => setView({ z: 1, x: 0, y: 0 })}>
      {url ? <img src={url} alt="Board layers" draggable={false} className="pointer-events-none absolute inset-0 m-auto max-h-full max-w-full" style={{ transform: `translate(${view.x}px, ${view.y}px) scale(${view.z})`, imageRendering: view.z > 3 ? 'pixelated' : 'auto' }} />
        : <span className="text-muted absolute inset-0 grid place-items-center">Switch a layer on in the table below</span>}
    </div>
    <p className="text-dense text-muted mb-0 mt-1">Drag to pan, wheel to zoom, double-click to reset. Shown: {files.map((f, i) => <span key={f} className="mr-2" style={{ color: COLOURS[i % 6] }}>{f.replace(/^.*?-/, '')}</span>)}</p>
    </>
  )
}
