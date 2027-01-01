import { Plus, Trash2, Upload } from 'lucide-react'
import { useRef, useState } from 'react'
import { api, upload } from '../api'
import { Empty, Modal, NumberField, Section, Select, TextField } from '../components/ui'
import { groupOf, useStore, type Body, type Group, type Mode } from '../store'

export async function importFiles(files: File[], group: Group = 'board') {
  const s = useStore.getState()
  const project = files.find((f) => f.name.toLowerCase().endsWith('.pcbsim'))
  const step = files.filter((f) => /\.(step|stp)$/i.test(f.name))
  if (!project && !step.length) return s.fail(new Error('Drop STEP (.step, .stp) geometry or a .pcbsim project. Fabrication files go in Fab data; a BOM and datasheets in BOM & datasheets.'))
  s.set({ job: { kind: 'import', fraction: 0.5, message: `reading ${files.map((f) => f.name).join(', ')}` }, error: null })
  try {
    await s.flush()
    const state = project ? await upload('open', 'file', [project]) : await upload(`import?group=${group}`, 'files', step)
    await s.adopt(state)
    if (project) s.set({ step: state.results ? 7 : 1, start: false })
    s.note(`Loaded ${state.project.bodies.length} bodies`)
  } catch (e) {
    s.fail(e)
  } finally {
    useStore.setState({ job: null })
  }
}

export async function loadSample(mode: Mode = 'structure') {
  const s = useStore.getState()
  s.set({ job: { kind: 'import', fraction: 0.5, message: 'building the sample project' }, error: null })
  try {
    await s.adopt(await api(`sample?mode=${mode}`, { method: 'POST' }))
    s.set({ step: 1, start: false })
    s.note(mode === 'board' ? 'Sample board loaded: a buck converter, an LDO, a microcontroller and a pyro switch' : 'Sample project loaded: a small avionics board on a sled in an aluminium tube')
  } catch (e) {
    s.fail(e)
  } finally {
    useStore.setState({ job: null })
  }
}

export async function openRecent(body: { path?: string; autosave?: boolean }) {
  const s = useStore.getState()
  try {
    const state = await api('open-recent', { json: body })
    await s.adopt(state)
    s.set({ step: state.results ? 7 : 1, start: false })
  } catch (e) { s.fail(e) }
}

export function Import({ group }: { group: Group }) {
  const project = useStore((s) => s.project)!
  const picker = useRef<HTMLInputElement>(null)
  const mine = project.bodies.filter((b) => groupOf(b) === group)
  return (
    <>
      <Section title={group === 'board' ? 'PCB assembly (STEP)' : 'Rocket structure (STEP)'}>
        <button className="border-line hover:border-cyan bg-raised/40 text-muted flex w-full cursor-pointer flex-col items-center gap-2 border border-dashed py-8" onClick={() => picker.current?.click()}>
          <Upload size={20} />
          <span>Drop STEP files here or click to browse</span>
          <span className="text-dense">{group === 'board' ? 'The board with its components, exported as STEP' : 'Airframe, payload bay, avionics bay and brackets'}</span>
        </button>
        <input ref={picker} type="file" accept=".step,.stp,.pcbsim" multiple hidden data-testid="file-input"
          onChange={(e) => { importFiles([...(e.target.files ?? [])], group); e.target.value = '' }} />
      </Section>
      {mine.length > 0 && <p className="text-muted px-3 pt-3 m-0">{mine.length} bodies. Names and positions come from the STEP file. Check each role and material below.</p>}
    </>
  )
}

export const ROLES: [string, string][] = [['', 'choose role'], ['pcb', 'PCB'], ['component', 'Component'], ['structure', 'Structure'], ['bolt', 'Bolt'], ['standoff', 'Standoff'], ['thermal_pad', 'Thermal pad'], ['other', 'Other']]
const MATERIAL_FIELDS: [string, string, string, number, string][] = [
  ['k', 'Conductivity', 'W/m·K', 1, 'Thermal conductivity'], ['density', 'Density', 'kg/m³', 1, 'Mass per volume'], ['cp', 'Specific heat', 'J/kg·K', 1, 'Heat capacity per mass'],
  ['cte', 'CTE', 'ppm/K', 1e-6, 'Linear thermal expansion coefficient'], ['E', "Young's modulus", 'GPa', 1e9, 'Elastic stiffness'], ['nu', "Poisson's ratio", '', 1, 'Lateral contraction ratio'],
  ['emissivity', 'Emissivity', '0–1', 1, 'Surface emissivity for radiation'],
]

function CustomMaterial({ onClose }: { onClose: () => void }) {
  const edit = useStore((s) => s.edit)
  const [name, setName] = useState('')
  const [v, setV] = useState<Record<string, number | null>>({})
  const complete = name.trim() && MATERIAL_FIELDS.every(([k]) => v[k] != null)
  return (
    <Modal title="Add a material" onClose={onClose}>
      <TextField label="Name" tip="Shown in the material lists" value={name} onChange={setName} />
      <div className="mt-2 grid grid-cols-2 gap-2">
        {MATERIAL_FIELDS.map(([k, label, unit, , tip]) => <NumberField key={k} label={label} unit={unit || undefined} tip={tip} value={v[k]} min={0} onChange={(x) => setV({ ...v, [k]: x })} />)}
      </div>
      <button className="btn btn-primary mt-3" disabled={!complete} onClick={() => {
        edit((p) => {
          const id = `user_${name.trim().toLowerCase().replace(/[^a-z0-9]+/g, '_')}`
          p.custom_materials[id] = { name: name.trim(), source: 'entered by user', unverified: [], ...Object.fromEntries(MATERIAL_FIELDS.map(([k, , , scale]) => [k, v[k]! * scale])) }
        })
        onClose()
      }}>Add material</button>
    </Modal>
  )
}

export function useMaterials() {
  const boot = useStore((s) => s.boot)
  const custom = useStore((s) => s.project?.custom_materials)
  return { ...boot?.materials, ...custom } as Record<string, any>
}

export function BodyDetail({ body }: { body: Body }) {
  const edit = useStore((s) => s.edit)
  const materials = useMaterials()
  const change = (id: string, patch: object) => edit((p) => Object.assign(p.bodies.find((b) => b.id === id)!, patch))
  const mat = body.material ? materials[body.material] : null
  return (

        <Section title={body.name} actions={<button className="btn btn-danger" title="Remove this body from the project" onClick={() => edit((p) => {
          p.bodies = p.bodies.filter((b) => b.id !== body.id)
          p.components = p.components.filter((c) => c.body !== body.id)
        })}><Trash2 size={13} />Remove</button>}>
          <p className="text-muted num text-dense mt-0">{body.bbox[0].map((v, i) => (body.bbox[1][i] - v).toFixed(1)).join(' × ')} mm</p>
          {mat && (
            <div className="mb-2">
              <div className="num text-dense grid grid-cols-3 gap-1">
                <span>k {mat.k}</span><span>CTE {(mat.cte * 1e6).toFixed(1)} ppm</span><span>E {(mat.E / 1e9).toFixed(1)} GPa</span>
              </div>
              <p className="text-muted text-cap mb-0">Source: {mat.source}{mat.unverified?.length ? `. Not verified: ${mat.unverified.join(', ')}` : ''}</p>
              <details className="mt-1"><summary className="cap cursor-pointer">Every value and its source</summary>
                <table data-testid="material-sources"><tbody>
                  {[...MATERIAL_FIELDS, ['strength', 'Strength (listed only)', 'MPa', 1e6, ''] as const].filter(([k]) => mat[k] != null).map(([k, label, unit, scale]) => (
                    <tr key={k}><td>{label}</td><td className="num">{+(mat[k] / scale).toPrecision(5)} {unit}</td><td className="text-dense">{mat.sources?.[k] ?? 'library'}{mat.unverified?.includes(k) ? ', not verified' : ''}</td></tr>
                  ))}
                </tbody></table>
              </details>
            </div>
          )}
          <div className="grid grid-cols-2 gap-2">
            <Select label="Boundary" tip="How this body's exposed surfaces lose heat" value={body.bc?.mode ?? 'auto'}
              options={[['auto', 'Automatic'], ['adiabatic', 'Insulated'], ['fixed', 'Fixed temperature'], ['h', 'Convection coefficient'], ['flux', 'Heat flux']]}
              onChange={(mode) => change(body.id, { bc: { mode, T: 25, h: 10, q: 0 } })} />
            {body.bc?.mode === 'fixed' && <NumberField label="Temperature" unit="°C" tip="Surface held at this temperature" value={body.bc.T} onChange={(T) => change(body.id, { bc: { ...body.bc, T } })} />}
            {body.bc?.mode === 'h' && <NumberField label="h" unit="W/m²K" tip="Convection coefficient to the given temperature" min={0} value={body.bc.h} onChange={(h) => change(body.id, { bc: { ...body.bc, h } })} />}
            {body.bc?.mode === 'flux' && <NumberField label="Flux" unit="W/m²" tip="Heat into the exposed surfaces" value={body.bc.q} onChange={(q) => change(body.id, { bc: { ...body.bc, q } })} />}
            <NumberField label="Emissivity" tip="Overrides the material value" optional min={0} max={1} placeholder={mat ? String(mat.emissivity) : ''} value={body.emissivity} onChange={(emissivity) => change(body.id, { emissivity })} />
            <NumberField label="Mesh size" unit="mm" tip="Element size for this body only" optional min={0.2} placeholder="auto" value={(body as any).mesh_mm} onChange={(mesh_mm) => change(body.id, { mesh_mm })} />
            {body.role === 'component' && <label className="col-span-2 flex items-center gap-2"><input type="checkbox" checked={body.mesh === true} onChange={(e) => change(body.id, { mesh: e.target.checked })} />Always mesh this body. On boards with more than 150 bodies, passives without power are left out otherwise.</label>}
          </div>
        </Section>
      
  )
}

export function Assign({ group }: { group: Group }) {
  const project = useStore((s) => s.project)!
  const selected = useStore((s) => s.selected)
  const set = useStore((s) => s.set)
  const edit = useStore((s) => s.edit)
  const materials = useMaterials()
  const [adding, setAdding] = useState(false)
  const rows = project.bodies.filter((b) => groupOf(b) === group)
  if (!rows.length) return null
  const options: [string, string][] = [['', 'choose material'], ...Object.entries(materials).map(([k, m]) => [k, m.name] as [string, string])]
  const body = project.bodies.find((b) => b.id === selected)
  const change = (id: string, patch: object) => edit((p) => Object.assign(p.bodies.find((b) => b.id === id)!, patch))
  const mat = body?.material ? materials[body.material] : null
  return (
    <>
      <Section title={group === 'board' ? 'Board bodies' : 'Structure bodies'} actions={<button className="btn" onClick={() => setAdding(true)}><Plus size={13} />Material</button>}>
        <div className="border-line max-h-[46vh] overflow-auto border">
          <table>
            <thead><tr><th>Body</th><th>Role</th><th>Material</th></tr></thead>
            <tbody>
              {rows.map((b) => (
                <tr key={b.id} className={`selectable ${selected === b.id ? 'selected' : ''}`} onClick={() => set({ selected: b.id })} ref={(el) => { if (el && selected === b.id) el.scrollIntoView({ block: 'nearest' }) }}>
                  <td className={!b.role || !b.material ? 'text-amber' : ''}>{b.name}</td>
                  <td><Select tip={`Role of ${b.name}`} value={b.role ?? ''} options={ROLES} onChange={(role) => change(b.id, { role })} /></td>
                  <td><Select tip={`Material of ${b.name}`} value={b.material ?? ''} options={options} onChange={(material) => change(b.id, { material: material || null, src: { ...b.src, material: 'user' } })} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Section>
      {body && <BodyDetail body={body} />}
      {adding && <CustomMaterial onClose={() => setAdding(false)} />}
    </>
  )
}
