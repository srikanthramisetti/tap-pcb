// Step 2: every body of the board assembly, with an automatic first guess from its designator that the user can override in bulk.
import { ChevronDown, ChevronRight, RefreshCw, Undo2 } from 'lucide-react'
import { useRef, useState } from 'react'
import { api } from '../api'
import { Badge, Section, Select } from '../components/ui'
import { groupOf, useStore } from '../store'
import { BodyDetail, ROLES, useMaterials } from './ImportAssign'

const SRC_LABEL: Record<string, string> = { default: 'default', user: 'user', bom: 'BOM' }

export function Parts() {
  const project = useStore((s) => s.project)!
  const boot = useStore((s) => s.boot)
  const selected = useStore((s) => s.selected)
  const set = useStore((s) => s.set)
  const edit = useStore((s) => s.edit)
  const materials = useMaterials()
  const [query, setQuery] = useState('')
  const [checked, setChecked] = useState<string[]>([])
  const [closed, setClosed] = useState<string[]>(['quiet'])
  const last = useRef<string | null>(null)
  const classes: Record<string, { label: string }> = boot.part_classes
  const rows = project.bodies.filter((b) => groupOf(b) === 'board')
  if (!rows.length) return null

  const partOptions: [string, string][] = [['review', 'Needs review'], ...Object.entries(classes).map(([k, v]) => [k, v.label] as [string, string])]
  // One list for what a body is: a part class (a component) or another role.
  const kindOptions: [string, string][] = [...partOptions, ...ROLES.filter((r) => r[0] && r[0] !== 'component').map(([k, t]) => [`role:${k}`, t] as [string, string])]
  const quiet = new Set<string>(boot.quiet_refs ?? [])
  const isQuiet = (b: { ref?: string; role?: string }) => b.role === 'component' && !!b.ref && quiet.has(b.ref.toUpperCase())
  const kindOf = (b: { role?: string; part?: string; ref?: string }) => (isQuiet(b) ? 'quiet' : b.role && b.role !== 'component' ? `role:${b.role}` : b.part ?? 'review')
  const setKind = (ids: string[], v: string) => change(ids, v.startsWith('role:') ? { role: v.slice(5) } : { part: v, role: 'component' })
  const materialOptions: [string, string][] = [['', 'choose material'], ...Object.entries(materials).map(([k, m]) => [k, m.name] as [string, string])]
  const q = query.trim().toLowerCase()
  const shown = rows.filter((b) => !q || `${b.name} ${b.ref ?? ''} ${classes[b.part ?? '']?.label ?? ''} ${b.role ?? ''}`.toLowerCase().includes(q))
  const groups = (() => {
    const g = new Map<string, typeof shown>()
    for (const b of shown) {
      const key = kindOf(b)
      g.set(key, [...(g.get(key) ?? []), b])
    }
    const title = (k: string) => k === 'quiet' ? 'No thermal data needed' : k.startsWith('role:') ? ROLES.find((r) => r[0] === k.slice(5))?.[1] ?? k : k === 'review' ? 'Needs review' : classes[k]?.label ?? k
    const order = (k: string) => (k === 'review' ? '0' : k === 'quiet' ? '3' : k.startsWith('role:') ? '1' : '2') + title(k)
    return [...g.entries()].sort((a, b) => order(a[0]).localeCompare(order(b[0]))).map(([k, v]) => ({ key: k, title: title(k), rows: v }))
  })()

  const change = (ids: string[], patch: Record<string, any>) => edit((p) => {
    for (const b of p.bodies) {
      if (!ids.includes(b.id)) continue
      Object.assign(b, patch)
      b.src = { ...(b.src ?? {}), ...Object.fromEntries(Object.keys(patch).map((k) => [k, 'user'])) } as any
      if (patch.part && patch.part !== 'review' && !b.role) b.role = 'component'
    }
  })
  const ignore = async (on: boolean) => {
    const refs = rows.filter((b) => checked.includes(b.id) && b.ref).map((b) => b.ref!)
    await useStore.getState().flush()
    const out = await api('ignore', { json: { refs, ignore: on } })
    await useStore.getState().adopt(out)
    if (out.refused?.length) alert(`Not ignored, because they have a power value entered: ${out.refused.join(', ')}`)
    setChecked([])
  }
  const toggle = (id: string, shift: boolean) => {
    const ids = shown.map((b) => b.id)
    if (shift && last.current && ids.includes(last.current)) {
      const [a, z] = [ids.indexOf(last.current), ids.indexOf(id)].sort((x, y) => x - y)
      setChecked([...new Set([...checked, ...ids.slice(a, z + 1)])])
    } else setChecked(checked.includes(id) ? checked.filter((x) => x !== id) : [...checked, id])
    last.current = id
  }
  const body = rows.find((b) => b.id === selected)
  const same = body?.part ? rows.filter((b) => b.part === body.part) : []
  const match = boot.match
  const review = rows.filter((b) => (b.role === 'component' || !b.role) && (b.part ?? 'review') === 'review').length   // live: edits do not refresh boot.match

  return (
    <>
      <Section title="Board bodies" actions={<>
        <button className="btn" title="Undo the last change" onClick={() => useStore.getState().undo()}><Undo2 size={13} />Undo</button>
        <button className="btn" title="Read designators again. Rows you set yourself are kept" onClick={async () => { await useStore.getState().flush(); await useStore.getState().adopt(await api('reclassify', { method: 'POST' })) }}><RefreshCw size={13} />Reclassify</button>
      </>}>
        <input className="mb-2 w-full" placeholder="Search by designator, type or role" aria-label="Search bodies" value={query} onChange={(e) => setQuery(e.target.value)} />
        {checked.length > 0 && (
          <div className="border-cyan bg-raised mb-2 grid grid-cols-2 gap-2 border p-2" data-testid="bulk">
            <span className="col-span-2 text-dense">{checked.length} selected. Choose a value to set it for all of them.</span>
            <Select label="Type" tip="Part type or role for the selected bodies" value="" options={[['', 'keep'], ...kindOptions]} onChange={(v) => v && setKind(checked, v)} />
            <Select label="Material" tip="Material for the selected bodies" value="" options={[['', 'keep'], ...materialOptions.slice(1)]} onChange={(v) => v && change(checked, { material: v })} />
            <button className="btn" title="These parts dissipate nothing. They leave the thermal data lists and the model remembers this in this project and for the same value and footprint in later projects" onClick={() => ignore(true)}>Ignore: no dissipation</button>
            <button className="btn" onClick={() => ignore(false)}>Stop ignoring</button>
            <button className="btn col-span-2" onClick={() => setChecked([])}>Clear selection</button>
          </div>
        )}
        <div className="border-line max-h-[46vh] overflow-auto border">
          <table>
            <thead><tr><th></th><th>Body</th><th>Type</th><th>Material</th></tr></thead>
            {groups.map((g) => (
              <tbody key={g.key}>
                <tr className="bg-raised">
                  <td><input type="checkbox" aria-label={`Select all ${g.title}`} checked={g.rows.every((b) => checked.includes(b.id))}
                    onChange={(e) => setChecked(e.target.checked ? [...new Set([...checked, ...g.rows.map((b) => b.id)])] : checked.filter((x) => !g.rows.some((b) => b.id === x)))} /></td>
                  <td colSpan={3}>
                    <button className="flex cursor-pointer items-center gap-1 bg-transparent p-0" onClick={() => setClosed(closed.includes(g.key) ? closed.filter((k) => k !== g.key) : [...closed, g.key])}>
                      {closed.includes(g.key) ? <ChevronRight size={13} /> : <ChevronDown size={13} />}
                      <span className={g.key === 'review' ? 'text-amber' : ''}>{g.title} ({g.rows.length})</span>
                    </button>
                  </td>
                </tr>
                {!closed.includes(g.key) && g.rows.map((b) => (
                  <tr key={b.id} className={`selectable ${selected === b.id ? 'selected' : ''}`} onClick={() => set({ selected: b.id })}>
                    <td><input type="checkbox" aria-label={`Select ${b.name}`} checked={checked.includes(b.id)} onClick={(e) => e.stopPropagation()} onChange={(e) => toggle(b.id, (e.nativeEvent as MouseEvent).shiftKey)} /></td>
                    <td className={!b.role || !b.material ? 'text-amber' : ''}>{b.name}{(() => { const c = b.ref && boot.project.connector_class?.[b.ref.toUpperCase()]; return c ? <div className={`text-dense ${c.level === 'high' ? 'text-amber' : 'text-muted'}`} title={c.why}>{c.level === 'high' ? 'carries power: ' : c.level === 'signal' ? 'signal only: ' : ''}{c.why}</div> : null })()}</td>
                    <td><Select tip={`Type of ${b.name}`} value={kindOf(b)} options={kindOptions} onChange={(v) => setKind([b.id], v)} /></td>
                    <td>
                      <Select tip={`Material of ${b.name}`} value={b.material ?? ''} options={materialOptions} onChange={(material) => change([b.id], { material: material || null })} />
                      {b.material && b.src?.material && <div className="text-dense text-muted">{SRC_LABEL[b.src.material]}</div>}
                    </td>
                  </tr>
                ))}
              </tbody>
            ))}
          </table>
        </div>
        {!shown.length && <p className="text-muted mb-0">No body matches the search.</p>}
      </Section>
      {body && same.length > 1 && body.material && (
        <Section title={`All ${classes[body.part ?? '']?.label ?? 'similar'} parts`}>
          <button className="btn" onClick={() => change(same.map((b) => b.id), { material: body.material })}>Apply {materials[body.material]?.name} to all {same.length} {classes[body.part!]?.label.toLowerCase()} bodies</button>
        </Section>
      )}
      {body && <BodyDetail body={body} />}
      {boot.step_info && (() => {
        const i = boot.step_info, skipped = Object.entries(i.skipped ?? {}) as [string, number][]
        return (
          <Section title="What the STEP file held">
            <p className="m-0">{i.solids} solids read, grouped into {i.components} components; {i.named} carry a reference designator{i.kept ? `; ${i.kept} replaced an earlier import and kept your choices` : ''}.</p>
            {skipped.length > 0 && <p className="m-0 text-muted">Set aside as board copper (it comes from the Gerbers): {skipped.map(([k, v]) => `${k} ${v}`).join(', ')}.</p>}
            {i.position_match && <p className="m-0 text-muted">Pick-and-place position match: {i.position_match}.</p>}
            {i.components - i.named > 1 && <p className="m-0 text-amber">{i.components - i.named} components have no designator. If the export dropped the names, use the KiCad option that keeps reference designators (Export STEP, "Substitute models with …" off, names on).</p>}
          </Section>
        )
      })()}
      <Section title="Match to the pick-and-place list">
        {!match.have_parts ? <p className="text-muted m-0">No pick-and-place file yet. Parts are classified from the names in the STEP file only.</p> : (
          <>
            <div className="mb-1 flex items-center gap-2"><Badge level={match.unmatched_bodies.length || match.unmatched_parts.length ? 'info' : 'ok'} />
              <span>{match.matched} of {match.parts} listed parts have a 3D body ({match.bodies} component bodies).</span></div>
            {match.quiet_missing > 0 && <p className="m-0 text-muted">{match.quiet_missing} listed parts have no 3D body and need none (test points, holes, signal connectors or ones you marked): {(boot.quiet_refs as string[]).filter((r) => !rows.some((b) => b.ref?.toUpperCase() === r)).slice(0, 40).join(', ')}.</p>}
            {match.unmatched_parts.length > 0 && <p className="m-0"><b>No 3D body:</b> {match.unmatched_parts.slice(0, 60).join(', ')}{match.unmatched_parts.length > 60 ? ` and ${match.unmatched_parts.length - 60} more` : ''}</p>}
            {match.unmatched_bodies.length > 0 && <p className="m-0"><b>Not in the list:</b> {match.unmatched_bodies.slice(0, 60).join(', ')}</p>}
          </>
        )}
        {review > 0 && <p className="text-amber mb-0">{review} bodies need review: their name is not a designator the app knows. Choose a type for each.</p>}
        {match.no_designator.length > 0 && <p className="text-muted mb-0">Without a designator: {match.no_designator.slice(0, 12).join(', ')}{match.no_designator.length > 12 ? '…' : ''}</p>}
      </Section>
    </>
  )
}
