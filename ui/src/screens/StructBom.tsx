// Structure BOM: import a sheet of part names and materials, and review what it means for each body. All matching happens in core/structbom.py.
import { Check, Download, Upload, X } from 'lucide-react'
import { useRef, useState } from 'react'
import { api, saveFile, upload } from '../api'
import { Badge, Section, Select } from '../components/ui'
import { useStore } from '../store'
import { useMaterials } from './ImportAssign'

export const isSheet = (f: File) => /\.(csv|tsv|txt|xlsx|xlsm)$/i.test(f.name)

export async function importStructBom(file: File) {
  const s = useStore.getState()
  try {
    await s.flush()
    await s.adopt(await upload('structure-bom', 'file', [file]))
    s.note(`Read ${file.name}`)
  } catch (e) { s.fail(e) }
}

async function update(body: object) {
  const s = useStore.getState()
  try { await s.flush(); await s.adopt(await api('structure-bom/update', { json: body })) } catch (e) { s.fail(e) }
}

const STATE: Record<string, [string, 'ok' | 'caution' | 'critical' | 'info']> = {
  matched: ['matched', 'ok'], hand: ['set by hand', 'info'], confirm: ['confirm', 'caution'], missing: ['properties missing', 'caution'], error: ['bad value', 'critical'], unmatched: ['not in the file', 'caution'],
}

export function StructBom() {
  const project = useStore((s) => s.project)!
  const review = useStore((s) => s.boot?.structure_review)
  const selected = useStore((s) => s.selected)
  const { set, edit, note, fail } = useStore.getState()
  const materials = useMaterials()
  const picker = useRef<HTMLInputElement>(null)
  const [ticked, setTicked] = useState<string[]>([])
  const [bulk, setBulk] = useState('')
  const [open, setOpen] = useState(false)
  const sheet = project.structure_bom
  const bodies = new Map(project.bodies.map((b) => [b.id, b]))
  const choices: [string, string][] = [['', 'choose material'], ...Object.entries(materials).map(([k, m]) => [k, m.name] as [string, string])]
  const library = choices.filter(([k]) => !materials[k]?.bom)
  const template = async () => {
    try {
      await useStore.getState().flush()
      const where = await saveFile('structure-template', 'structure-bom-template.xlsx')
      if (where) note(`Saved ${where}`)
    } catch (e) { fail(e) }
  }
  // A material set by hand wins over the file, and is shown as such; it is worked out here because manual edits do not go through the service.
  const rows = (review?.bodies ?? []).filter((r: any) => bodies.has(r.id)).map((r: any) => {
    const b = bodies.get(r.id)!
    return { ...r, now: b.material, state: b.material && b.src?.material !== 'bom' ? 'hand' : r.status }
  })
  const count = (s: string) => rows.filter((r: any) => r.state === s).length
  const todo = rows.filter((r: any) => !['matched', 'hand'].includes(r.state))
  const needMap = !!sheet && (!sheet.mapping.part || review?.no_unit.length > 0)

  return (
    <Section title="Materials from a structure BOM" actions={<>
      <button className="btn" onClick={template} title="An Excel sheet with the names of your bodies filled in"><Download size={13} />Download template</button>
      <button className={`btn ${sheet ? '' : 'btn-primary'}`} onClick={() => picker.current?.click()}><Upload size={13} />{sheet ? 'Import again' : 'Import BOM'}</button>
      {sheet && <button className="btn" title="Forget the file. Materials already given stay." aria-label="Remove the structure BOM" onClick={() => update({ remove: true })}><X size={13} /></button>}
    </>}>
      <input ref={picker} type="file" accept=".csv,.tsv,.txt,.xlsx,.xlsm" hidden data-testid="struct-bom-input" onChange={(e) => { const f = e.target.files?.[0]; if (f) importStructBom(f); e.target.value = '' }} />
      {!sheet && <p className="text-muted m-0">An Excel or CSV file with part names and materials. A parts list exported from your CAD tool works too. Values in the file win over the material library.</p>}
      {sheet && review && <div data-testid="struct-bom">
        <p className="mt-0"><span className="font-medium">{sheet.file}</span>, {review.rows} rows{sheet.remembered ? ', with the columns you chose before' : ''}.
          {' '}{Object.keys(STATE).filter(count).map((s) => <span key={s} className="mr-2" data-testid={`count-${s}`}><Badge level={STATE[s][1]} text={`${count(s)} ${STATE[s][0]}`} /></span>)}</p>

        <details open={open || needMap} onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)} className="mb-2">
          <summary className="cap cursor-pointer">Columns{needMap && ': please choose'}</summary>
          <Mapping key={sheet.file + JSON.stringify(sheet.mapping)} sheet={sheet} review={review} />
        </details>

        {review.errors.length > 0 && (
          <div className="border-magenta mb-2 border p-2" role="alert" data-testid="row-errors">
            <div className="cap mb-1">Rows to correct in the file. None of these values is used.</div>
            <ul className="m-0 max-h-32 list-disc overflow-auto pl-4">{review.errors.map((e: any, i: number) => <li key={i}>Row <span className="num">{e.row}</span>{e.column && `, ${e.column}`}: {e.text}</li>)}</ul>
          </div>
        )}

        {ticked.length > 0 && (
          <div className="border-line mb-2 flex items-end gap-2 border p-2" data-testid="struct-bulk">
            <Select label={`Material for ${ticked.length} selected`} tip="Set by hand; it wins over the file" value={bulk} options={choices} onChange={setBulk} />
            <button className="btn btn-primary" disabled={!bulk} onClick={() => { edit((p) => { for (const b of p.bodies) if (ticked.includes(b.id)) { b.material = bulk; b.src = { ...b.src, material: 'user' } } }); setTicked([]) }}>Assign to {ticked.length}</button>
            {rows.some((r: any) => ticked.includes(r.id) && r.state === 'hand' && r.status === 'matched') && <button className="btn" onClick={() => { update({ use_file: ticked }); setTicked([]) }}>Use the file's</button>}
          </div>
        )}
        <div className="border-line max-h-[46vh] overflow-auto border">
          <table data-testid="struct-review" className="table-fixed"><colgroup><col className="w-8" /><col className="w-28" /><col /><col className="w-32" /></colgroup>
            <thead><tr><th><input type="checkbox" aria-label="Select all bodies that need something" checked={ticked.length > 0} onChange={(e) => setTicked(e.target.checked ? (todo.length ? todo : rows).map((r: any) => r.id) : [])} /></th><th>Body</th><th>From the file</th><th>State</th></tr></thead>
            <tbody>
              {[...todo, ...rows.filter((r: any) => !todo.includes(r))].map((r: any) => (
                <tr key={r.id} className={`selectable ${selected === r.id ? 'selected' : ''}`} onClick={() => set({ selected: r.id })}>
                  <td onClick={(e) => e.stopPropagation()}><input type="checkbox" aria-label={`Select ${r.name}`} checked={ticked.includes(r.id)} onChange={(e) => setTicked(e.target.checked ? [...ticked, r.id] : ticked.filter((x) => x !== r.id))} /></td>
                  <td className="break-words">{r.name}</td>
                  <td><Answer r={r} library={library} /></td>
                  <td><Badge level={STATE[r.state][1]} text={STATE[r.state][0]} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {review.unused.length > 0 && (
          <details className="mt-2" data-testid="unused-rows"><summary className="cap cursor-pointer">{review.unused.length} rows match no body</summary>
            <ul className="text-dense my-1 max-h-32 overflow-auto pl-4">{review.unused.map((u: any) => <li key={u.row}>Row <span className="num">{u.row}</span>: {u.part}{u.material && `, ${u.material}`}</li>)}</ul>
          </details>
        )}
      </div>}
    </Section>
  )
}

/** What the file says about one body and, where it is not certain, the choice the user has to make. */
function Answer({ r, library }: { r: any; library: [string, string][] }) {
  const [row, setRow] = useState(String(r.options[0]?.row ?? ''))
  const [mat, setMat] = useState(r.like[0]?.id ?? '')
  const materials = useMaterials()
  const stop = (e: React.MouseEvent) => e.stopPropagation()
  if (r.options.length) return (
    <div onClick={stop}>
      <div className="flex items-center gap-1">
        <div className="min-w-0 flex-1"><Select tip={`Row for ${r.name}`} value={row} options={r.options.map((o: any) => [String(o.row), `Row ${o.row}: ${o.part}${o.material ? `, ${o.material}` : ''}`])} onChange={setRow} /></div>
        <button className="btn" onClick={() => update({ rows: { [r.name]: Number(row) } })} aria-label={`Confirm ${r.name}`}><Check size={13} />Yes</button>
        <button className="btn" onClick={() => update({ rows: { [r.name]: null } })} aria-label={`No row fits ${r.name}`}>No</button>
      </div>
      {r.notes.map((n: string) => <p key={n} className="text-dense text-amber m-0">{n}</p>)}
    </div>
  )
  if (r.row == null) return <span className="text-muted text-dense">{r.how || (r.state === 'hand' ? 'no row' : 'no row: assign it by hand')}</span>
  const ask = r.status === 'missing' || r.status === 'confirm'
  const options = r.status === 'confirm' ? [...r.like.map((l: any) => [l.id, l.name] as [string, string]), ...library.slice(1).filter(([k]) => !r.like.some((l: any) => l.id === k))] : library
  return (
    <div title={`${r.how}. ${Object.entries(r.sources).map(([k, v]) => `${k}: ${v}`).join('; ')}`}>
      <span>{r.material_name || 'no material'}</span> <span className="text-muted text-cap">row {r.row}, {r.how}</span>
      {r.state === 'hand' && <p className="text-dense m-0">In use: {materials[r.now]?.name ?? r.now}{r.status === 'matched' && r.now !== r.material && <button className="btn ml-1" onClick={(e) => { stop(e); update({ use_file: [r.id] }) }}>Use the file's</button>}</p>}
      {r.status === 'missing' && <p className="text-dense text-amber m-0">Missing: {r.missing.join(', ').toLowerCase()}</p>}
      {r.notes.map((n: string) => <p key={n} className="text-dense text-amber m-0">{n}</p>)}
      {ask && r.state !== 'hand' && (
        <div className="mt-1 flex items-center gap-1" onClick={stop}>
          <div className="min-w-0 flex-1"><Select tip={`Library material for ${r.name}`} value={mat} options={options} onChange={setMat} /></div>
          <button className="btn" disabled={!mat} aria-label={`Use library values for ${r.name}`} onClick={() => update({ materials: { [r.key]: mat } })}><Check size={13} />{r.status === 'confirm' ? 'Yes' : 'Fill from it'}</button>
        </div>
      )}
    </div>
  )
}

function Mapping({ sheet, review }: { sheet: any; review: any }) {
  const [m, setM] = useState<Record<string, { col?: number; unit?: string | null }>>(sheet.mapping)
  const columns: [string, string][] = [['', 'not in the file'], ...sheet.headers.map((h: string, i: number) => [String(i), h || `column ${i + 1}`] as [string, string])]
  return (
    <div className="pt-1" data-testid="struct-mapping">
      <table><tbody>
        {review.fields.map(([f, label]: [string, string]) => {
          const units: [string, string][] = review.units[f] ?? []
          return (
            <tr key={f}><td>{label}</td>
              <td><Select tip={`Column for ${label}`} value={m[f]?.col == null ? '' : String(m[f].col)} options={columns} onChange={(v) => setM({ ...m, [f]: v === '' ? {} : { col: Number(v), unit: m[f]?.unit ?? (units.length === 1 || units[0]?.[1] === 'plain number' ? units[0][0] : null) } })} /></td>
              <td>{units.length > 1 && m[f]?.col != null && <Select tip={`Unit of ${label}`} value={m[f].unit ?? '?'} options={[...(m[f].unit == null ? [['?', 'choose unit'] as [string, string]] : []), ...units, ...(m[f].unit != null && !units.some(([u]) => u === m[f].unit) ? [[m[f].unit!, 'as in the heading'] as [string, string]] : [])]} onChange={(unit) => setM({ ...m, [f]: { ...m[f], unit: unit === '?' ? null : unit } })} />}</td></tr>
          )
        })}
      </tbody></table>
      <button className="btn btn-primary mt-2" disabled={m.part?.col == null} onClick={() => update({ mapping: Object.fromEntries(Object.entries(m).filter(([, v]) => v.col != null)) })}>Use these columns and remember them</button>
      {review.no_unit.length > 0 && <p className="text-amber mb-0">No known unit in the heading of: {review.no_unit.join(', ')}. Choose it, or the column is not read.</p>}
    </div>
  )
}
