import { Check, FileText, Plus, Save, Trash2, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api, upload } from '../api'
import { Badge, Empty, NumberField, Section, Select, TextField, fmt } from '../components/ui'
import { relink, rowNeeds } from '../checks'
import { checkValues } from '../datasheet'
import { useStore } from '../store'
import { changeLibrary } from './BomStep'
import { useLoads } from './Load'

type F = [string, string, string, string]  // key, label, unit, tooltip
const ELECTRICAL: Record<string, F[]> = {
  generic: [['watts', 'Power', 'W', 'Dissipated power typed directly']],
  ic: [['watts', 'Power', 'W', 'Dissipated power typed directly']],
  ldo: [['vin', 'Input voltage', 'V', 'Regulator input'], ['vout', 'Output voltage', 'V', 'Regulated output'], ['iload', 'Load current', 'A', 'Output current'], ['iq_mA', 'Quiescent current', 'mA', 'Ground pin current']],
  buck: [['vin', 'Input voltage', 'V', 'Converter input'], ['vout', 'Output voltage', 'V', 'Converter output'], ['iload', 'Load current', 'A', 'Output current'], ['efficiency', 'Efficiency', '0–1', 'At this load, from the datasheet curve']],
  boost: [['vin', 'Input voltage', 'V', 'Converter input'], ['vout', 'Output voltage', 'V', 'Converter output'], ['iload', 'Load current', 'A', 'Output current'], ['efficiency', 'Efficiency', '0–1', 'At this load, from the datasheet curve']],
  mosfet: [['iload', 'Current', 'A', 'Current through the channel'], ['rds_on_mOhm', 'Rds(on) at 25 °C', 'mΩ', 'On resistance'], ['rds_tc_pct', 'Rds tempco', '%/K', 'Rise of Rds(on) per kelvin'], ['switching_W', 'Switching loss', 'W', 'Optional']],
  resistor: [['iload', 'Current', 'A', 'RMS current'], ['resistance_ohm', 'Resistance', 'Ω', 'Resistance']],
  diode: [['iload', 'Current', 'A', 'Average forward current'], ['vf', 'Forward voltage', 'V', 'At this current']],
}
const RATED_OUTPUT: F = ['iout_max', 'Rated output', 'A', 'What the regulator is made to deliver: recommended operating conditions, not the absolute maximum']
const WORST: F = ['efficiency_min', 'Worst efficiency', '0–1', 'Lowest value of the datasheet curves over your input voltages and loads']
/** PCB only mode: what the worst case needs on top. */
const RATINGS: Record<string, F[]> = { ldo: [RATED_OUTPUT], buck: [WORST, RATED_OUTPUT], boost: [WORST, RATED_OUTPUT] }
const THERMAL: F[] = [
  ['theta_jc', 'θJC (top)', '°C/W', 'Junction to package top'], ['theta_jb', 'θJB', '°C/W', 'Junction to board'], ['theta_jc_bot', 'θJC (bottom)', '°C/W', 'Junction to exposed pad'],
  ['psi_jt', 'ψJT', '°C/W', 'Junction to top characterisation parameter'], ['theta_ja', 'θJA', '°C/W', 'JEDEC test board value: fallback only'], ['tj_max', 'Tj max', '°C', 'Datasheet junction limit'],
  ['t_shutdown', 'Thermal shutdown', '°C', 'Junction temperature at which the chip switches itself off, if it has this protection'],
]
const OPTIONAL = new Set(['iq_mA', 'rds_tc_pct', 'switching_W', 'vin', 'iout_max', 'efficiency_min'])

export function Components() {
  const project = useStore((s) => s.project)!
  const boot = useStore((s) => s.boot)
  const selected = useStore((s) => s.selected)
  const { set, edit, fail, note } = useStore.getState()
  const [steady, setPreview] = useState<Record<string, any>>({})
  const board = project.mode === 'board'
  const loads = useLoads()
  const preview: Record<string, any> = board ? Object.fromEntries((loads?.preview ?? []).map((x: any) => [x.id, x])) : steady
  const [found, setFound] = useState<{ id: string; file: string; rows: any[] } | null>(null)
  const [partNumber, setPartNumber] = useState('')
  const picker = useRef<HTMLInputElement>(null)
  const [ticked, setTicked] = useState<string[]>([])
  const [bulk, setBulk] = useState<{ type: string; iload: number | null }>({ type: '', iload: null })

  useEffect(() => {
    if (board) return
    const t = setTimeout(() => api<any[]>('power-preview', { json: project.components }).then((r) => setPreview(Object.fromEntries(r.map((x) => [x.id, x]))), fail), 200)
    return () => clearTimeout(t)
  }, [JSON.stringify(project.components)])

  const unlisted = project.bodies.filter((b) => b.role === 'component' && !project.components.some((c) => c.body === b.id))
  const current = project.components.find((c) => c.body === selected) ?? project.components.find((c) => c.id === selected) ?? project.components[0]
  const update = (patch: object, key = '') => edit((p) => {
    const c = Object.assign(p.components.find((c) => c.id === current.id)!, patch)
    if (c.sources?.[key]) c.sources[key] = 'entered by you'
  }, key && `${current.id}.${key}`)
  // What the library says and this part does not: typed over, or cleared.
  const differs = Object.entries(current?.lib ?? {}).filter(([k, v]) => k !== 'mpn' && k !== 'type' && v !== current[k]) as [string, any][]
  const applyLibrary = (key: string) => {
    const part = boot.library[key]
    const values = Object.fromEntries(Object.entries(part).filter(([, v]) => typeof v === 'number'))
    update({ ...values, ...(part.type ? { type: part.type } : {}), mpn: key, lib: { ...current.lib, ...values }, sources: { ...current.sources, ...part.sources } })
    relink()
  }
  const add = (bodyIds: string[] | null) => edit((p) => {
    const make = (body: string | null, name: string) => ({ id: `C${Date.now().toString(36)}${p.components.length}`, body, name, type: 'generic', watts: 0.1, package: { type: 'leadless' }, ...(body ? {} : { footprint: { u: 0, v: 0, w: 6, h: 6 } }) })
    if (bodyIds) bodyIds.forEach((id) => p.components.push(make(id, p.bodies.find((b) => b.id === id)!.name)))
    else p.components.push(make(null, `Part ${p.components.length + 1}`))
  })

  async function datasheet(file: File) {
    if (!current) return
    note(`Reading ${file.name}`)
    try {
      const r = await upload('datasheet', 'file', [file])
      setFound({ id: current.id, file: r.file, rows: r.suggestions })
      if (!r.suggestions.length) note(`${r.file}: no values recognised; enter them by hand`)
    } catch (e) { fail(e) }
  }
  const confirm = (row: any) => {
    edit((p) => {
      const c = p.components.find((x) => x.id === found!.id)!
      c[row.field] = row.value
      c.sources = { ...c.sources, [row.field]: `${found!.file} p.${row.page}` }
      c.source = [...new Set(Object.values(c.sources))].join(', ')
    })
    setFound({ ...found!, rows: found!.rows.filter((r) => r !== row && r.field !== row.field) })
  }

  if (!project.bodies.length) return <Empty title="No geometry yet">Import geometry first.</Empty>
  const pkg = current?.package ?? {}
  const electrical: F[] = board ? [...(ELECTRICAL[current?.type] ?? []).filter(([k]) => k !== 'vin' && k !== 'iload'), ...(RATINGS[current?.type] ?? [])] : ELECTRICAL[current?.type] ?? []
  const pkgDefaults = boot.packages[pkg.type ?? 'leadless'] ?? {}
  const results = useStore.getState().results
  return (
    <>
      <Section title="Parts that dissipate power" actions={<>
        {unlisted.length > 0 && <button className="btn" onClick={() => add(unlisted.map((b) => b.id))}><Plus size={13} />{unlisted.length} from geometry</button>}
        <button className="btn" onClick={() => add(null)} title="A part without its own body, placed by footprint"><Plus size={13} />Footprint</button>
      </>}>
        {ticked.length > 0 && (
          <div className="border-line mb-2 flex flex-wrap items-end gap-2 border p-2" data-testid="bulk-edit">
            <span className="cap">{ticked.length} selected: {project.components.filter((c) => ticked.includes(c.id)).map((c) => c.name).join(', ')}</span>
            <Select label="Set type" tip="Applied to every selected part" value={bulk.type} options={[['', 'keep'], ...boot.component_types]} onChange={(type) => setBulk({ ...bulk, type })} />
            {!board && <NumberField label="Set load current" unit="A" tip="Applied to every selected part" optional min={0} value={bulk.iload} onChange={(iload) => setBulk({ ...bulk, iload })} />}
            <button className="btn btn-primary" disabled={!bulk.type && bulk.iload == null} onClick={() => edit((p) => p.components.filter((c) => ticked.includes(c.id)).forEach((c) => { if (bulk.type) c.type = bulk.type; if (bulk.iload != null) c.iload = bulk.iload }), 'bulk')}>Apply to {ticked.length}</button>
          </div>
        )}
        {!project.components.length ? <p className="text-muted m-0">Add a part for every component that gets warm.</p> : (
          <div className="border-line max-h-[30vh] overflow-auto border"
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => { e.preventDefault(); e.stopPropagation(); const f = e.dataTransfer.files[0]; const id = (e.target as HTMLElement).closest('tr')?.dataset.id; if (id) set({ selected: id }); if (f) datasheet(f) }}>
            <table>
              <thead><tr><th><input type="checkbox" aria-label="Select all parts" checked={ticked.length === project.components.length} onChange={(e) => setTicked(e.target.checked ? project.components.map((c) => c.id) : [])} /></th><th>Part</th><th>Type</th><th>Power W</th><th>Still needed</th></tr></thead>
              <tbody>
                {project.components.map((c) => (
                  <tr key={c.id} data-id={c.id} className={`selectable ${current?.id === c.id ? 'selected' : ''}`} onClick={() => set({ selected: c.body ?? c.id })}>
                    <td onClick={(e) => e.stopPropagation()}><input type="checkbox" aria-label={`Select ${c.name}`} checked={ticked.includes(c.id)} onChange={(e) => setTicked(e.target.checked ? [...ticked, c.id] : ticked.filter((x) => x !== c.id))} /></td>
                    <td>{c.name}{c.mpn && <span className="text-muted text-cap block">{c.mpn}</span>}</td><td>{c.type}</td>
                    <td className="num">{preview[c.id]?.error ? board ? <span className="text-muted text-dense">after Load</span> : <Badge level="critical" text="input" /> : fmt(preview[c.id]?.watts, 3)}</td>
                    <td>{rowNeeds(c, board).length ? rowNeeds(c, board).map((n) => <Badge key={n} level="caution" text={n} />) : <Badge level="ok" text="complete" />}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Section>

      {current && <>
        <Section title="Electrical" actions={<button className="btn btn-danger" onClick={() => edit((p) => { p.components = p.components.filter((c) => c.id !== current.id) })}><Trash2 size={13} />Remove</button>}>
          <div className="grid grid-cols-2 gap-2">
            <TextField label="Name" tip="Reference designator or description" value={current.name} onChange={(name) => update({ name }, 'name')} />
            <Select label="Type" tip="Selects the dissipation formula" value={current.type} options={boot.component_types} onChange={(type) => update({ type })} />
            {electrical.map(([k, label, unit, tip]) => <NumberField key={current.id + k} label={label} unit={unit} tip={tip} optional={OPTIONAL.has(k)} value={current[k]} onChange={(v) => update({ [k]: v }, k)} />)}
            <NumberField key={current.id + 'o'} label="Override power" unit="W" tip="Replaces the formula result" optional min={0} placeholder="computed" value={current.power_override} onChange={(power_override) => update({ power_override }, 'override')} />
          </div>
          <p className="text-muted text-cap mb-0 mt-2">The datasheet gives the part's properties (Rds(on), θ). {board ? 'Its current and input voltage follow from the loads you enter in the Load step.' : `The power it dissipates comes from the load current you enter here${current.type === 'mosfet' ? ': P = I²·Rds(on)' : ''}.`}</p>
          <p className={`num mb-0 mt-1 ${preview[current.id]?.error && !board ? 'text-magenta' : ''}`} data-testid="power-formula" aria-live="polite">{(preview[current.id]?.error && board ? 'Worked out when the loads are entered.' : preview[current.id]?.error) ?? preview[current.id]?.formula}</p>
          {current.footprint && (
            <div className="mt-2 grid grid-cols-4 gap-2">
              {([['u', 'Offset U'], ['v', 'Offset V'], ['w', 'Width'], ['h', 'Height']] as const).map(([k, l]) => <NumberField key={current.id + k} label={l} unit="mm" tip="Footprint on the board, from the board centre" value={current.footprint[k]} onChange={(v) => update({ footprint: { ...current.footprint, [k]: v ?? 0 } }, k)} />)}
            </div>
          )}
        </Section>

        <Section title="Thermal data" actions={<>
          <button className="btn" onClick={() => picker.current?.click()} title="Or drag a PDF onto a row above"><FileText size={13} />Read datasheet</button>
          <input ref={picker} type="file" accept=".pdf" hidden onChange={(e) => { const f = e.target.files?.[0]; if (f) datasheet(f); e.target.value = '' }} />
        </>}>
          {found && found.id === current.id && (
            <div className="border-amber mb-3 border p-2">
              <div className="cap mb-1">{found.file}: confirm each value. Nothing is used until you do.</div>
              {!found.rows.length && <p className="text-muted m-0">Nothing left to confirm.</p>}
              {checkValues({ ...current, ...Object.fromEntries(found.rows.map((r) => [r.field, r.value])) }).map((w) => <p key={w} role="alert" className="text-amber m-0">{w}</p>)}
              {found.rows.map((row, i) => (
                <div key={i} className="border-line flex items-start gap-2 border-b py-1">
                  <div className="min-w-0 flex-1">
                    <span className="num">{row.field} = {row.value}</span> <span className="text-muted">page {row.page}</span>
                    <div className="text-muted text-cap truncate" title={row.snippet}>{row.snippet}</div>
                    {(row.candidates?.length ?? 0) > 1 && <div className="text-muted text-cap flex flex-wrap items-center gap-1">{row.typ != null && row.max != null ? 'Typical and maximum:' : 'Other values found:'}
                      {row.candidates.map((v: number) => <button key={v} className="btn" aria-pressed={row.value === v} onClick={() => setFound({ ...found, rows: found.rows.map((r) => (r === row ? { ...r, value: v } : r)) })}>{v}{row.typ === v ? ' typ' : row.max === v ? ' max' : ''}</button>)}</div>}
                  </div>
                  <button className="btn" aria-label={`Accept ${row.field}`} onClick={() => confirm(row)}><Check size={13} />Use</button>
                  <button className="btn" aria-label={`Reject ${row.field}`} onClick={() => setFound({ ...found, rows: found.rows.filter((r) => r !== row) })}><X size={13} /></button>
                </div>
              ))}
            </div>
          )}
          <div className="grid grid-cols-3 gap-2">
            {THERMAL.map(([k, label, unit, tip]) => <NumberField key={current.id + k} label={label} unit={unit} tip={current.sources?.[k] ? `${tip}. From ${current.sources[k]}` : tip} optional min={0} value={current[k]} onChange={(v) => update({ [k]: v }, k)} />)}
          </div>
          <p className="text-muted text-cap mb-0">θJA is measured on a JEDEC test board and will not match your board. Give θJC and θJB when the datasheet has them.</p>
        </Section>

        <Section title="Solder joints">
          <div className="grid grid-cols-3 gap-2">
            <Select label="Package" tip="Joint layout used for fatigue" value={pkg.type ?? 'leadless'} options={[...Object.keys(boot.packages), ['none', 'glued, not analysed']].map((x) => (Array.isArray(x) ? x : [x, x]) as [string, string])} onChange={(type) => update({ package: { type, solder: pkg.solder } })} />
            {Object.keys(pkgDefaults).map((k) => <NumberField key={current.id + pkg.type + k} label={{ pad_d: 'Pad size', standoff_h: 'Joint height', n_per_side: 'Per side', nx: 'Columns', ny: 'Rows', pitch: 'Pitch', lead_stiffness: 'Lead stiffness' }[k] ?? k}
              unit={k === 'lead_stiffness' ? 'N/mm' : ['n_per_side', 'nx', 'ny'].includes(k) ? undefined : 'mm'} tip="Local joint geometry" optional min={0.001} placeholder={String(pkgDefaults[k])} value={pkg[k]}
              onChange={(v) => update({ package: { ...pkg, ...(v == null ? { [k]: undefined } : { [k]: v }) } }, 'pkg' + k)} />)}
            {pkg.type !== 'none' && <Select label="Solder" tip="Alloy of these joints" value={pkg.solder ?? ''} options={[['', 'project default'], ...Object.keys(boot.solders).map((k) => [k, k] as [string, string])]} onChange={(solder) => update({ package: { ...pkg, solder: solder || undefined } })} />}
          </div>
        </Section>

        <Section title="Parts library">
          <div className="flex gap-2">
            <input aria-label="Part number" placeholder="Part number" value={partNumber} onChange={(e) => setPartNumber(e.target.value)} />
            <button className="btn" disabled={!partNumber.trim()} onClick={async () => {
              await changeLibrary('library', { part_number: partNumber.trim(), part: current }, `Saved ${partNumber.trim()} to the parts library`)
            }}><Save size={13} />Save</button>
          </div>
          {Object.keys(boot.library).length > 0 && <div className="mt-2"><Select tip="Apply a confirmed part to the selected component" value="" options={[['', 'apply a library part…'], ...Object.keys(boot.library).map((k) => [k, k] as [string, string])]} onChange={(k) => k && applyLibrary(k)} /></div>}
          {differs.length > 0 && <div className="mt-2" data-testid="library-differs">Your values stay when the library changes: {differs.map(([k, v]) => `${THERMAL.find(([f]) => f === k)?.[1] ?? k} ${current[k] ?? 'cleared'} (library ${v})`).join(', ')}.
            {boot.library[current.library_key] && <button className="btn mt-1" onClick={() => applyLibrary(current.library_key)}>Use the library's values</button>}</div>}
        </Section>
      </>}

      {results && current && <Section title="Last result"><p className="num m-0">{results.components.find((r: any) => r.id === current.id)?.tj?.toFixed(1) ?? '–'} °C junction</p></Section>}
    </>
  )
}
