// Step 4: the bill of materials, what it says about the board, and the datasheets the solver needs.
import { checkValues } from '../datasheet'
import { FileText, Save, Upload } from 'lucide-react'
import { useRef, useState } from 'react'
import { api, upload } from '../api'
import { Badge, NumberField, Section, Select } from '../components/ui'
import { useStore } from '../store'

const FIELDS: [string, string][] = [['ref', 'Designator'], ['value', 'Value'], ['footprint', 'Footprint'], ['mpn', 'Part number (MPN)'], ['manufacturer', 'Manufacturer'], ['qty', 'Quantity']]
const LABEL: Record<string, string> = { theta_jc: 'θJC (top)', theta_jc_bot: 'θJC (bottom)', theta_jb: 'θJB', theta_ja: 'θJA', psi_jt: 'ψJT', tj_max: 'Tj max', t_shutdown: 'Thermal shutdown', rds_on_mOhm: 'Rds(on) mΩ', uvlo_rising: 'UVLO rising V', uvlo_falling: 'UVLO falling V', efficiency: 'Efficiency', iout_max: 'Rated output A' }
const UNIT: Record<string, string> = { theta_jc: '°C/W', theta_jc_bot: '°C/W', theta_jb: '°C/W', theta_ja: '°C/W', psi_jt: '°C/W', tj_max: '°C', t_shutdown: '°C', rds_on_mOhm: 'mΩ', uvlo_rising: 'V', uvlo_falling: 'V', efficiency: '0–1', iout_max: 'A' }
type Row = { field: string; value: number; page: number; snippet: string; keep: boolean; candidates?: number[]; typ?: number; max?: number }
type Review = { file: string; parts: string[]; rows: Row[]; error?: string; part?: string }

export function BomStep() {
  const project = useStore((s) => s.project)!
  const boot = useStore((s) => s.boot)
  const bom = project.bom
  const info = boot.bom
  const picker = useRef<HTMLInputElement>(null)
  const pdfs = useRef<HTMLInputElement>(null)
  const [reviews, setReviews] = useState<Review[]>([])
  const [manual, setManual] = useState<string | null>(null)
  const { fail, note } = useStore.getState()

  async function importBom(files: File[]) {
    const s = useStore.getState()
    s.set({ job: { kind: 'import', fraction: 0.5, message: `reading ${files[0].name}` }, error: null })
    try { await s.flush(); await s.adopt(await upload('bom', 'file', files.slice(0, 1)), true) } catch (e) { s.fail(e) } finally { useStore.setState({ job: null }) }
  }
  async function readPdfs(files: File[]) {
    const s = useStore.getState()
    let done = 0
    const status = () => s.set({ job: { kind: 'import', fraction: done / files.length, message: `datasheet ${Math.min(done + 1, files.length)} of ${files.length}: ${done < files.length ? queue[0]?.name ?? 'finishing' : 'done'}` } })
    const queue = [...files]
    status()
    try {
      // Three at a time: the service reads each in its own worker process, and one already seen comes back instantly from its cache.
      const lane = async () => {
        for (let f = queue.shift(); f; f = queue.shift()) {
          const [o] = await upload<any[]>('datasheets', 'files', [f])
          setReviews((old) => [...old, { file: o.file, parts: o.parts, error: o.error, part: o.parts[0], rows: o.suggestions.map((r: any) => ({ ...r, keep: true })) }])
          done++
          status()
        }
      }
      await Promise.all([lane(), lane(), lane()])
    } catch (e) { s.fail(e) } finally { useStore.setState({ job: null }) }
  }
  async function save(part: string, fields: Record<string, number>, sources: Record<string, { file: string; page?: number; snippet?: string }>) {
    const part_ = {
      ...fields, sources: Object.fromEntries(Object.entries(sources).map(([k, v]) => [k, v.page ? `${v.file} p.${v.page}` : v.file])),
      snippets: Object.fromEntries(Object.entries(sources).filter(([, v]) => v.snippet).map(([k, v]) => [k, v.snippet])),
      source: [...new Set(Object.values(sources).map((v) => v.file.replace(/ p\.\d+$/, '')))].join(', '),
    }
    return changeLibrary('library', { part_number: part, part: part_ }, `Saved ${part} to the parts library`)
  }
  const dropFiles = (files: File[], kind: 'bom' | 'pdf') => (files.length ? (kind === 'bom' ? importBom(files) : readPdfs(files.filter((f) => /\.pdf$/i.test(f.name)))) : null)

  return (
    <>
      <Section title="Bill of materials">
        <button className="border-line hover:border-cyan bg-raised/40 text-muted flex w-full cursor-pointer flex-col items-center gap-2 border border-dashed py-5" onClick={() => picker.current?.click()}
          onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); e.stopPropagation(); dropFiles([...e.dataTransfer.files], 'bom') }}>
          <Upload size={20} /><span>Drop a BOM (.csv or .xlsx) or click to browse</span>
          <span className="text-dense">KiCad, Altium or supplier layouts. The header row is found automatically.</span>
        </button>
        <input ref={picker} type="file" accept=".csv,.xlsx,.xlsm,.tsv,.txt" hidden data-testid="bom-input" onChange={(e) => { dropFiles([...(e.target.files ?? [])], 'bom'); e.target.value = '' }} />
        {bom && <Remove what="BOM" className="float-right mt-2" go={async () => { const s = useStore.getState(); try { await s.flush(); await s.adopt(await api('bom/remove', { method: 'POST' }), true); note('BOM removed. Values you typed are kept.') } catch (e) { fail(e) } }} />}
        {bom && <p className="mb-0 mt-2">{bom.file}: {bom.rows} lines, {bom.parts.length} designators{bom.skipped ? `, ${bom.skipped} lines without a designator ignored` : ''}.</p>}
      </Section>

      {bom && (
        <Section title="Columns">
          <p className="text-muted mt-0">{bom.remembered ? 'Columns remembered from the last BOM with these headings.' : 'Columns guessed from the headings. Correct any that is wrong; the choice is remembered for BOMs with the same headings.'}</p>
          <div className="grid grid-cols-2 gap-2">
            {FIELDS.map(([f, label]) => (
              <Select key={f} label={label} tip={`Which column holds ${label.toLowerCase()}`} value={bom.mapping[f] == null ? '' : String(bom.mapping[f])}
                options={[['', f === 'ref' ? 'choose column' : 'not used'], ...bom.headers.map((h: string, i: number) => [String(i), h || `column ${i + 1}`] as [string, string])]}
                onChange={async (v) => { try { await useStore.getState().adopt(await api('bom/mapping', { json: { mapping: { ...bom.mapping, [f]: v === '' ? null : Number(v) } } }), true) } catch (e) { fail(e) } }} />
            ))}
          </div>
        </Section>
      )}

      {info && <Reconcile r={info.reconcile} />}

      {info && (
        <Section title="Datasheets the solver needs">
          {info.datasheets.length === 0 ? <p className="text-muted m-0">No part in this BOM needs a datasheet: none is an IC, transistor or LED.</p> : (
            <table className="w-full">
              <thead><tr><th>Part number</th><th>Used by</th><th>Status</th></tr></thead>
              <tbody>
                {info.datasheets.map((d: any) => (
                  <tr key={d.part_number}>
                    <td title={d.why}>{d.part_number}<div className="text-dense text-muted">{d.why}</div></td>
                    <td>{d.refs.slice(0, 6).join(', ')}{d.refs.length > 6 ? ` +${d.refs.length - 6}` : ''}</td>
                    <td>{d.in_library ? <><Badge level="ok" text="In library" />{d.library_key !== d.part_number && <div className="text-dense text-muted">as {d.library_key}</div>}<button className="btn mt-1" onClick={() => setManual(d.library_key)}>Edit</button></> : <><Badge level="caution" text="Missing" /><button className="btn mt-1" onClick={() => setManual(d.part_number)}>Enter by hand</button></>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <button className="border-line hover:border-cyan bg-raised/40 text-muted mt-3 flex w-full cursor-pointer flex-col items-center gap-1 border border-dashed py-4" onClick={() => pdfs.current?.click()}
            onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); e.stopPropagation(); dropFiles([...e.dataTransfer.files], 'pdf') }}>
            <FileText size={18} /><span>Drop all the datasheet PDFs at once</span>
            <span className="text-dense">Each is matched to a part number by its file name or first pages. Nothing leaves this computer and the PDFs are not kept.</span>
          </button>
          <input ref={pdfs} type="file" accept=".pdf" multiple hidden data-testid="pdf-input" onChange={(e) => { dropFiles([...(e.target.files ?? [])], 'pdf'); e.target.value = '' }} />
        </Section>
      )}

      {reviews.map((r, i) => (
        <ReviewCard key={r.file + i} r={r} wanted={info?.datasheets.map((d: any) => d.part_number) ?? []}
          update={(n) => setReviews(reviews.map((x, j) => (j === i ? n : x)))} dismiss={() => setReviews(reviews.filter((_, j) => j !== i))} save={async (...a) => { const ok = await save(...a); if (ok) setReviews((old) => old.filter((x) => x.file !== r.file)); return ok }} />
      ))}
      {manual && <Manual key={manual} part={manual} known={boot.library[manual]} close={() => setManual(null)} save={save} />}
      <Library edit={setManual} />
    </>
  )
}

type Save_ = (p: string, f: Record<string, number>, s: Record<string, any>) => Promise<boolean>

/** A change of the parts library: the service brings the parts of this project in step with it and sends everything back. */
export async function changeLibrary(path: string, json: object, done: string) {
  const s = useStore.getState()
  try {
    await s.flush()
    const boot = await api(path, { json })
    await s.adopt(boot, true)
    s.note(`${done}. ${boot.updated.length ? `Updated here: ${boot.updated.join(', ')}` : 'No part of this project uses it'}`)
    return true
  } catch (e) { s.fail(e); return false }
}

function Remove({ what, go, className = '' }: { what: string; go: () => void; className?: string }) {
  const [sure, setSure] = useState(false)
  return <button className={`btn btn-danger ${className}`} aria-label={`Remove ${what}`} onBlur={() => setSure(false)} onClick={() => (sure ? (setSure(false), go()) : setSure(true))}>{sure ? 'Click again to remove' : 'Remove'}</button>
}

/** Every stored part, and which parts of this project it feeds. */
function Library({ edit }: { edit: (key: string) => void }) {
  const library = useStore((s) => s.boot.library)
  const components = useStore((s) => s.project!.components)
  const keys = Object.keys(library).sort()
  return (
    <Section title={`Parts library: ${keys.length}`}>
      {!keys.length ? <p className="text-muted m-0">Empty. Confirm a datasheet or enter a part by hand. The library is shared by all your projects.</p> : (
        <table className="w-full" data-testid="library"><thead><tr><th>Part</th><th>Values</th><th /></tr></thead><tbody>
          {keys.map((k) => {
            const users = components.filter((c) => c.library_key === k).map((c) => c.name)
            return (
              <tr key={k}>
                <td className="break-all">{k}<div className="text-dense text-muted">{users.length ? `used by ${users.join(', ')}` : 'not used here'}</div></td>
                <td className="text-dense">{Object.entries(library[k]).filter(([, v]) => typeof v === 'number').map(([f, v]) => `${LABEL[f] ?? f} ${v}`).join(', ')}<div className="text-muted break-all">{library[k].source}</div></td>
                <td><div className="flex flex-col gap-1"><button className="btn" aria-label={`Edit ${k}`} onClick={() => edit(k)}>Edit</button><Remove what={k} go={() => changeLibrary('library/remove', { part_number: k }, `Removed ${k} from the parts library`)} /></div></td>
              </tr>)
          })}
        </tbody></table>)}
    </Section>
  )
}

function Reconcile({ r }: { r: any }) {
  const rows: [string, any][] = [['BOM against pick-and-place', r.bom_vs_pnp], ['BOM against the STEP model', r.bom_vs_step], ['Pick-and-place against the STEP model', r.pnp_vs_step]]
  return (
    <Section title="Do the three sources agree?">
      <p className="mt-0">{r.bom} designators in the BOM, {r.pnp} in the pick-and-place file, {r.step} bodies with a designator in the STEP model.</p>
      {rows.map(([name, x]) => x && (
        <div key={name} className="mb-2">
          <div className="flex items-center gap-2"><Badge level={x.n_a || x.n_c ? x.level : 'ok'} /><span>{name}: {x.n_a || x.n_c ? `${x.n_a} only in the first, ${x.n_c} only in the second` : 'same parts'}{x.n_quiet ? `; ${x.n_quiet} more need no thermal data and are left out` : ''}</span></div>
          {(x.n_a > 0 || x.n_c > 0) && x.level === 'info' && <p className="text-dense text-muted m-0 pl-1">Information only. Parts missing from the STEP are normal for connectors, test points and custom footprints: they are skipped unless they dissipate power.</p>}
          {x.n_a > 0 && <p className="text-dense m-0 pl-1">Only in the first: {x.only_a.join(', ')}{x.n_a > x.only_a.length ? ' …' : ''}</p>}
          {x.n_c > 0 && <p className="text-dense m-0 pl-1">Only in the second: {x.only_c.join(', ')}{x.n_c > x.only_c.length ? ' …' : ''}</p>}
        </div>
      ))}
      {!r.bom_vs_pnp && !r.bom_vs_step && <p className="text-muted mb-0">Load the pick-and-place file and the PCB STEP model to compare.</p>}
    </Section>
  )
}

function ReviewCard({ r, wanted, update, dismiss, save }: { r: Review; wanted: string[]; update: (r: Review) => void; dismiss: () => void; save: Save_ }) {
  const part = r.part ?? ''
  const kept = r.rows.filter((x) => x.keep)
  const warnings = checkValues(Object.fromEntries(kept.map((x) => [x.field, x.value])))
  const set = (i: number, v: number) => update({ ...r, rows: r.rows.map((y, j) => (j === i ? { ...y, value: v } : y)) })
  return (
    <Section title={r.file} actions={<button className="btn" onClick={dismiss}>Dismiss</button>}>
      {r.error && <p className="text-amber mt-0">{r.error}</p>}
      <Select label="This datasheet is for" tip="The part number these values will be saved under" value={part} options={[['', r.parts.length ? 'choose part' : 'no match: choose part'], ...wanted.map((w) => [w, w] as [string, string])]} onChange={(p) => update({ ...r, part: p })} />
      {r.rows.length === 0 && !r.error && <p className="text-muted">No values the solver uses were recognised. Enter them by hand with the button next to the part.</p>}
      {r.rows.map((x, i) => (
        <div key={i} className="mt-2 flex items-start gap-2">
          <input type="checkbox" aria-label={`Use ${LABEL[x.field] ?? x.field}`} checked={x.keep} onChange={(e) => update({ ...r, rows: r.rows.map((y, j) => (j === i ? { ...y, keep: e.target.checked } : y)) })} />
          <div className="min-w-0 flex-1">
            <NumberField label={LABEL[x.field] ?? x.field} unit={UNIT[x.field]} tip="" value={x.value} onChange={(v) => update({ ...r, rows: r.rows.map((y, j) => (j === i ? { ...y, value: v ?? y.value } : y)) })} />
            <p className="text-dense text-muted m-0">page {x.page}: “{x.snippet}”</p>
            {x.typ != null && x.max != null && (
              <p className="text-dense text-muted m-0 mt-1 flex flex-wrap items-center gap-1">Found typical and maximum:
                <button className="btn" aria-pressed={x.value === x.max} onClick={() => set(i, x.max!)}>maximum {x.max} (default)</button>
                <button className="btn" aria-pressed={x.value === x.typ} onClick={() => set(i, x.typ!)}>typical {x.typ}</button>
                <span>The solver applies the temperature coefficient at the operating temperature.</span></p>
            )}
            {(x.candidates?.length ?? 0) > 1 && !(x.typ != null && x.max != null) && (
              <p className="text-dense text-muted m-0 mt-1 flex flex-wrap items-center gap-1">Other values found:
                {x.candidates!.map((c) => <button key={c} className="btn" aria-pressed={x.value === c} onClick={() => set(i, c)}>{c}</button>)}</p>
            )}
          </div>
        </div>
      ))}
      {warnings.map((w) => <p key={w} role="alert" className="text-amber mt-2 mb-0">{w}</p>)}
      {r.rows.length > 0 && <button className="btn btn-primary mt-3" disabled={!part || !kept.length}
        onClick={() => save(part, Object.fromEntries(kept.map((x) => [x.field, x.value])), Object.fromEntries(kept.map((x) => [x.field, { file: r.file, page: x.page, snippet: x.snippet }])))}><Save size={13} />Save confirmed values for {part || '…'}</button>}
    </Section>
  )
}

/** One library entry typed by hand, or changed: a value that is not touched keeps its source. */
function Manual({ part, known, close, save }: { part: string; known?: any; close: () => void; save: Save_ }) {
  const old: Record<string, number> = Object.fromEntries(Object.entries(known ?? {}).filter(([, x]) => typeof x === 'number')) as any
  const [v, setV] = useState<Record<string, number | null>>(old)
  const [where, setWhere] = useState('')
  const same = (k: string) => known && v[k] === old[k]
  const filled = Object.entries(v).filter(([, x]) => x != null) as [string, number][]
  const warnings = checkValues(v)
  return (
    <Section title={`Enter ${part} by hand`} actions={<button className="btn" onClick={close}>Close</button>}>
      <p className="text-muted mt-0">Only values you can read in the datasheet. Say where they came from.</p>
      <div className="grid grid-cols-2 gap-2">
        {[...new Set(['theta_jc', 'theta_jb', 'theta_jc_bot', 'theta_ja', 'psi_jt', 'tj_max', 't_shutdown', 'rds_on_mOhm', ...Object.keys(old)])].map((f) => <NumberField key={f} label={LABEL[f] ?? f} unit={UNIT[f]} tip={known?.sources?.[f] ? `From ${known.sources[f]}` : 'From the datasheet'} optional value={v[f]} onChange={(x) => setV({ ...v, [f]: x })} />)}
      </div>
      {warnings.map((w) => <p key={w} role="alert" className="text-amber mt-2 mb-0">{w}</p>)}
      <label className="mt-2 flex flex-col gap-1"><span className="cap">Source</span><input aria-label="Source" placeholder="Datasheet name, revision and page" value={where} onChange={(e) => setWhere(e.target.value)} /></label>
      <button className="btn btn-primary mt-2" disabled={!filled.length || (!where.trim() && filled.some(([k]) => !same(k)))} onClick={async () => { if (await save(part, Object.fromEntries(filled), Object.fromEntries(filled.map(([k]) => [k, { file: same(k) ? known.sources?.[k] ?? known.source ?? 'unknown' : where.trim() }])))) close() }}><Save size={13} />Save to library</button>
    </Section>
  )
}
