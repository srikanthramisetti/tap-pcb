// Steps 4 to 7: placement, connections, environment, power.
import { Move3d, Plus, Rotate3d, Trash2 } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { api } from '../api'
import { Chart } from '../components/Chart'
import { bodyCentre, bodyMatrices } from '../components/geometry'
import { Badge, Empty, NumberField, Section, Select, TextField, fmt, cycles } from '../components/ui'
import { useStore } from '../store'

export function Placement() {
  const project = useStore((s) => s.project)!
  const selected = useStore((s) => s.selected)
  const gizmo = useStore((s) => s.gizmo)
  const clear = useStore((s) => s.clearances)
  const { set, edit, fail } = useStore.getState()
  const [checking, setChecking] = useState(false)
  const body = gizmo.target === 'body' ? project.bodies.find((b) => b.id === selected) : null
  const value = body ? project.placement.bodies[body.id] ?? { t: [0, 0, 0], r: [0, 0, 0] } : project.placement.board

  const placementKey = JSON.stringify([project.placement, project.bodies.map((b) => [b.id, b.role])])
  useEffect(() => {
    if (!project.bodies.length) return
    let live = true
    setChecking(true)
    const t = setTimeout(() => api<any[]>('clearance', { json: project }).then((c) => live && set({ clearances: c }), fail).finally(() => live && setChecking(false)), 500)
    return () => { live = false; clearTimeout(t) }
  }, [placementKey])

  const write = (kind: 't' | 'r', i: number, v: number) => edit((p) => {
    const target = body ? (p.placement.bodies[body.id] ??= { t: [0, 0, 0], r: [0, 0, 0] }) : p.placement.board
    target[kind][i] = v
  }, `place${body?.id ?? ''}${kind}${i}`)

  if (!project.bodies.length) return <Empty title="Nothing to place">Import geometry first.</Empty>
  return (
    <>
      <Section title="Gizmo">
        <div className="flex gap-1">
          <button className={`btn ${gizmo.mode === 'translate' ? 'btn-on' : ''}`} onClick={() => set({ gizmo: { ...gizmo, mode: 'translate' } })}><Move3d size={13} />Move</button>
          <button className={`btn ${gizmo.mode === 'rotate' ? 'btn-on' : ''}`} onClick={() => set({ gizmo: { ...gizmo, mode: 'rotate' } })}><Rotate3d size={13} />Rotate</button>
          <Select tip="What the gizmo and fields move" value={gizmo.target} options={[['board', 'Board assembly'], ['body', 'Selected body']]} onChange={(target) => set({ gizmo: { ...gizmo, target: target as 'board' | 'body' } })} />
        </div>
      </Section>
      <Section title={body ? body.name : 'Board assembly offset'} actions={<button className="btn" onClick={() => edit((p) => { if (body) delete p.placement.bodies[body.id]; else p.placement.board = { t: [0, 0, 0], r: [0, 0, 0] } })}>Reset</button>}>
        {gizmo.target === 'body' && !body ? <p className="text-muted m-0">Click a body in the view to select it.</p> : (
          <div className="grid grid-cols-3 gap-2">
            {['X', 'Y', 'Z'].map((a, i) => <NumberField key={'t' + a + body?.id} label={a} unit="mm" tip={`Offset along ${a}`} value={value.t[i]} onChange={(v) => v != null && write('t', i, v)} />)}
            {['X', 'Y', 'Z'].map((a, i) => <NumberField key={'r' + a + body?.id} label={`Rot ${a}`} unit="deg" tip={`Rotation about ${a}, applied X then Y then Z`} value={value.r[i]} onChange={(v) => v != null && write('r', i, v)} />)}
          </div>
        )}
      </Section>
      <Section title={checking ? 'Clearances (checking…)' : 'Clearances'}>
        {!clear.length ? <p className="text-muted m-0">No structure near the board.</p> : (
          <table><thead><tr><th>Against</th><th>Gap mm</th><th>State</th></tr></thead><tbody>
            {clear.map((c) => <tr key={c.b}><td>{c.b_name}</td><td className="num">{c.distance.toFixed(2)}</td>
              <td>{c.collision ? <Badge level="critical" text={`collides ${c.overlap.toFixed(0)} mm³`} /> : c.near ? <Badge level="caution" text="near" /> : <Badge level="ok" text="clear" />}</td></tr>)}
          </tbody></table>
        )}
      </Section>
      <Sweep />
    </>
  )
}

const list = (s: string) => s.split(/[,; ]+/).filter(Boolean).map(Number).filter(Number.isFinite)

function Sweep() {
  const sweep = useStore((s) => s.sweep)
  const job = useStore((s) => s.job)
  const { run, edit } = useStore.getState()
  const [grid, setGrid] = useState<Record<string, string>>({ tx: '0', ty: '-2, 0, 2', tz: '0', rx: '0', ry: '0, 90', rz: '0' })
  const count = Object.values(grid).reduce((n, v) => n * Math.max(list(v).length, 1), 1)
  const max = Math.max(...(sweep ?? []).map((r) => r.T_max ?? 0), 1)
  return (
    <Section title="Placement sweep">
      <p className="text-muted text-dense mt-0">Offsets from the current position, comma separated. Each position is meshed and solved (steady state).</p>
      <div className="grid grid-cols-3 gap-2">
        {Object.keys(grid).map((k) => <TextField key={k} label={`${k[0] === 't' ? 'Δ' : 'rot '}${k[1].toUpperCase()} ${k[0] === 't' ? 'mm' : 'deg'}`} tip="Values to try" value={grid[k]} onChange={(v) => setGrid({ ...grid, [k]: v })} />)}
      </div>
      <button className="btn mt-2" disabled={!!job || count > 100} onClick={() => run('sweep', Object.fromEntries(Object.entries(grid).map(([k, v]) => [k, list(v)])))}>Run {count} positions</button>
      {count > 100 && <span className="text-magenta ml-2">Keep it under 100.</span>}
      {sweep && (
        <table className="mt-2"><thead><tr><th>Offset</th><th>Peak °C</th><th>Min life</th><th></th></tr></thead><tbody>
          {sweep.map((r, i) => (
            <tr key={i}>
              <td className="num">{Object.entries(r.offset).filter(([, v]) => v).map(([k, v]) => `${k} ${v}`).join(' ') || 'current'}</td>
              <td className="num">{r.status === 'ok' ? <><div>{fmt(r.T_max)}</div><div className="bg-cyan h-0.5" style={{ width: `${(r.T_max / max) * 100}%` }} /></> : <Badge level={r.status === 'collision' ? 'critical' : 'caution'} text={r.status} />}</td>
              <td className="num">{cycles(r.min_cycles)}</td>
              <td><button className="btn" disabled={r.status !== 'ok'} onClick={() => edit((p) => { p.placement.board = r.placement })}>Apply</button></td>
            </tr>
          ))}
        </tbody></table>
      )}
    </Section>
  )
}

export function Connections() {
  const project = useStore((s) => s.project)!
  const boot = useStore((s) => s.boot)
  const edit = useStore((s) => s.edit)
  const [open, setOpen] = useState(0)
  if (!project.bodies.length) return <Empty title="No geometry yet">Import geometry first.</Empty>
  const c = project.connections[Math.min(open, project.connections.length - 1)]
  const index = Math.min(open, project.connections.length - 1)
  const update = (patch: object, key = '') => edit((p) => Object.assign(p.connections[index], patch), key && `con${index}${key}`)
  const materials = { ...boot.materials, ...project.custom_materials }
  const fromStandoffs = () => edit((p) => {
    const pcb = p.bodies.find((b) => b.role === 'pcb')
    if (!pcb) return
    // Connection positions are stored in the unplaced board frame.
    const inverse = bodyMatrices(p)[pcb.id].clone().invert()
    const matrices = bodyMatrices(p)
    p.bodies.filter((b) => b.role === 'standoff' || b.role === 'bolt').forEach((b, i) => {
      const at = bodyCentre(b).applyMatrix4(matrices[b.id]).applyMatrix4(inverse)
      const ext = pcb.bbox[1].map((v, k) => v - pcb.bbox[0][k])
      const n = ext.indexOf(Math.min(...ext))
      at.setComponent(n, pcb.bbox[at.getComponent(n) < (pcb.bbox[0][n] + pcb.bbox[1][n]) / 2 ? 1 : 0][n])
      const pos = at.toArray().map((v) => Math.round(v * 100) / 100)
      if (!p.connections.some((x) => x.pos.every((v: number, k: number) => Math.abs(v - pos[k]) < 1)))
        p.connections.push({ id: `B${Date.now().toString(36)}${i}`, name: `M3 bolt ${p.connections.length + 1}`, pos, size: 'M3', torque_Nm: 0.5, washer_od_mm: 6, interface: 'bolted', roughness_um: 1.6, standoff: { material: 'al6061', length_mm: 8, od_mm: 6, id_mm: 3.2 } })
    })
  })
  const add = () => {
    const pcb = project.bodies.find((b) => b.role === 'pcb')
    const pos = pcb ? bodyCentre(pcb).toArray() : [0, 0, 0]
    edit((p) => { p.connections.push({ id: `B${Date.now().toString(36)}`, name: `M3 bolt ${p.connections.length + 1}`, pos, size: 'M3', torque_Nm: 0.5, washer_od_mm: 6, interface: 'bolted', roughness_um: 1.6, standoff: { material: 'al6061', length_mm: 8, od_mm: 6, id_mm: 3.2 } }) })
    setOpen(project.connections.length)
  }
  return (
    <>
      <Section title="Bolts and fasteners" actions={<>
        <button className="btn" onClick={fromStandoffs} title="One bolt for every standoff or bolt body">From standoffs</button>
        <button className="btn" onClick={add}><Plus size={13} />Bolt</button>
      </>}>
        {!c ? <p className="text-muted m-0">Without a fastener the board only loses heat through air and radiation.</p> : (
          <table><thead><tr><th>Name</th><th>Size</th><th>Torque N·m</th><th>Interface</th></tr></thead><tbody>
            {project.connections.map((x, i) => <tr key={x.id} className={`selectable ${i === index ? 'selected' : ''}`} onClick={() => setOpen(i)}><td>{x.name}</td><td>{x.size}</td><td className="num">{x.torque_Nm}</td><td>{x.interface}</td></tr>)}
          </tbody></table>
        )}
      </Section>
      {c && (
        <Section title={c.name} actions={<button className="btn btn-danger" onClick={() => edit((p) => { p.connections.splice(index, 1) })}><Trash2 size={13} />Remove</button>}>
          <div className="grid grid-cols-3 gap-2">
            <TextField label="Name" tip="Label" value={c.name} onChange={(name) => update({ name }, 'name')} />
            <Select label="Size" tip="Thread size" value={c.size} options={['M2', 'M2.5', 'M3', 'M4', 'M5', 'M6', 'M8']} onChange={(size) => update({ size, washer_od_mm: ({ M2: 5, 'M2.5': 6, M3: 7, M4: 9, M5: 10, M6: 12 } as Record<string, number>)[size] ?? c.washer_od_mm })} />
            <Select label="Interface" tip="How heat crosses the joint" value={c.interface} options={[['bolted', 'Bolted, dry'], ['pad', 'Thermal pad'], ['bonded', 'Bonded']]} onChange={(i) => update({ interface: i })} />
            {['X', 'Y', 'Z'].map((a, i) => <NumberField key={c.id + a} label={a} unit="mm" tip="Position on the board, CAD coordinates of the unmoved assembly" value={c.pos[i]} onChange={(v) => v != null && update({ pos: c.pos.map((x: number, j: number) => (j === i ? v : x)) }, 'pos' + i)} />)}
            <NumberField key={c.id + 't'} label="Torque" unit="N·m" tip="Sets preload F = T / (0.2 d), then contact conductance" min={0} value={c.torque_Nm} onChange={(torque_Nm) => update({ torque_Nm }, 'torque')} />
            <NumberField key={c.id + 'w'} label="Washer OD" unit="mm" tip="Washer outer diameter" min={1} value={c.washer_od_mm} onChange={(washer_od_mm) => update({ washer_od_mm }, 'washer')} />
            <NumberField key={c.id + 'r'} label="Roughness" unit="µm" tip="RMS surface roughness of both faces" min={0.05} value={c.roughness_um} onChange={(roughness_um) => update({ roughness_um }, 'rough')} />
            <NumberField key={c.id + 'h'} label="h override" unit="W/m²K" tip="Replaces the correlation" optional min={0} placeholder="computed" value={c.h_override} onChange={(h_override) => update({ h_override }, 'h')} />
            {c.interface === 'pad' && <>
              <NumberField key={c.id + 'pk'} label="Pad k" unit="W/m·K" tip="Thermal pad conductivity" min={0.01} value={c.pad_k ?? 3} onChange={(pad_k) => update({ pad_k }, 'padk')} />
              <NumberField key={c.id + 'pt'} label="Pad thickness" unit="mm" tip="Compressed thickness" min={0.01} value={c.pad_t_mm ?? 1} onChange={(pad_t_mm) => update({ pad_t_mm }, 'padt')} />
            </>}
          </div>
          <h4 className="cap mt-3 mb-1">Standoff, used when the parts do not touch</h4>
          <div className="grid grid-cols-3 gap-2">
            <div className="col-span-3"><Select label="Material" tip="Standoff material" value={c.standoff?.material ?? 'al6061'} options={Object.entries(materials).map(([k, m]: [string, any]) => [k, m.name] as [string, string])} onChange={(material) => update({ standoff: { ...c.standoff, material } })} /></div>
            {([['length_mm', 'Length'], ['od_mm', 'Outer ⌀'], ['id_mm', 'Inner ⌀']] as const).map(([k, l]) => <NumberField key={c.id + k} label={l} unit="mm" tip="Standoff geometry" min={0} value={c.standoff?.[k]} onChange={(v) => update({ standoff: { ...c.standoff, [k]: v } }, k)} />)}
          </div>
        </Section>
      )}
    </>
  )
}

const COLUMNS: [string, string, string][] = [['t_s', 't', 's'], ['alt_m', 'Alt', 'm'], ['ambient_C', 'Air', '°C'], ['skin_C', 'Skin', '°C'], ['flux_W_m2', 'Flux', 'W/m²'], ['accel_g', 'Accel', 'g']]

export function Environment() {
  const env = useStore((s) => s.project!.environment)
  const targets = useStore((s) => s.project!.targets)
  const edit = useStore((s) => s.edit)
  const [paste, setPaste] = useState('')
  const rows: any[] = env.profile ?? []
  const set = (patch: object, key = '') => edit((p) => Object.assign(p.environment, patch), key)
  const cell = (i: number, k: string, v: string) => set({ profile: rows.map((r, j) => (j === i ? { ...r, [k]: v === '' ? null : Number(v) } : r)) }, `prof${i}${k}`)
  const plot = useMemo(() => {
    const s = [...rows].sort((a, b) => a.t_s - b.t_s)
    return { x: s.map((r) => r.t_s), lines: [{ name: 'skin °C', values: s.map((r) => r.skin_C ?? r.ambient_C) }, { name: 'air °C', values: s.map((r) => r.ambient_C) }] }
  }, [JSON.stringify(rows)])
  return (
    <>
      <Section title="Flight profile" actions={<button className="btn" onClick={() => set({ profile: [...rows, { t_s: (rows.at(-1)?.t_s ?? -10) + 10, alt_m: 0, ambient_C: 25, skin_C: null, flux_W_m2: null, accel_g: 1 }] })}><Plus size={13} />Row</button>}>
        {rows.length > 0 && (
          <div className="border-line max-h-56 overflow-auto border">
            <table><thead><tr>{COLUMNS.map(([k, l, u]) => <th key={k}>{l} <span className="normal-case">{u}</span></th>)}<th /></tr></thead><tbody>
              {rows.map((r, i) => <tr key={i}>{COLUMNS.map(([k, l]) => <td key={k} className="!px-0.5"><input aria-label={`${l} row ${i + 1}`} className="!px-1" defaultValue={r[k] ?? ''} key={`${rows.length}-${r[k]}`} onBlur={(e) => e.target.value !== String(r[k] ?? '') && Number.isFinite(Number(e.target.value)) && cell(i, k, e.target.value)} /></td>)}
                <td><button className="btn !px-1" aria-label={`Delete row ${i + 1}`} onClick={() => set({ profile: rows.filter((_, j) => j !== i) })}><Trash2 size={12} /></button></td></tr>)}
            </tbody></table>
          </div>
        )}
        {rows.length >= 2 && <Chart x={plot.x} lines={plot.lines} xLabel="time s" yLabel="°C" height={140} />}
        <p className="text-muted text-dense">Skin temperature is imposed on the outside of structure bodies. Leave it empty to use convection and any aero heat flux.</p>
        <textarea aria-label="Paste CSV profile" rows={2} className="w-full" placeholder="Paste CSV: t, altitude, air, skin, flux, accel" value={paste} onChange={(e) => setPaste(e.target.value)} />
        <button className="btn mt-1" disabled={!paste.trim()} onClick={() => {
          const parsed = paste.trim().split(/\r?\n/).map((l) => l.split(/[,;\t]/).map((v) => (v.trim() === '' ? null : Number(v)))).filter((r) => r[0] != null && Number.isFinite(r[0]))
          if (parsed.length >= 2) { set({ profile: parsed.map((r) => Object.fromEntries(COLUMNS.map(([k], i) => [k, r[i] ?? null]))) }); setPaste('') }
          else useStore.getState().fail(new Error('Paste at least two rows of numbers, time first.'))
        }}>Replace with pasted rows</button>
      </Section>
      <Section title="Cavity and ground">
        <div className="grid grid-cols-3 gap-2">
          <Select label="Cavity" tip="Sealed keeps its gas; vented follows outside pressure" value={env.cavity ?? 'sealed'} options={[['sealed', 'Sealed'], ['vented', 'Vented']]} onChange={(cavity) => set({ cavity })} />
          {env.cavity === 'vented' && <NumberField label="Vent flow" unit="L/s" tip="Air exchanged with outside" min={0} value={env.vent_flow_lps ?? 0.5} onChange={(v) => set({ vent_flow_lps: v }, 'vent')} />}
          <NumberField label="Ground ambient" unit="°C" tip="Air temperature for steady state and power cycles" value={env.ground_ambient_C} onChange={(v) => set({ ground_ambient_C: v }, 'ground')} />
        </div>
      </Section>
      <Section title="Power cycles and targets">
        <div className="grid grid-cols-3 gap-2">
          <NumberField label="On time" unit="s" tip="Powered part of a cycle" min={1} value={env.cycle?.on_s} onChange={(v) => v && set({ cycle: { ...env.cycle, on_s: v } }, 'on')} />
          <NumberField label="Off time" unit="s" tip="Cooldown" min={1} value={env.cycle?.off_s} onChange={(v) => v && set({ cycle: { ...env.cycle, off_s: v } }, 'off')} />
          <NumberField label="Cycles planned" tip="Power cycles in the service life" min={0} value={env.cycle?.cycles} onChange={(v) => v != null && set({ cycle: { ...env.cycle, cycles: v } }, 'cycles')} />
          <NumberField label="Flights" tip="Flight thermal excursions, added by Miner's rule" min={0} value={env.flights ?? 0} onChange={(v) => v != null && set({ flights: v }, 'flights')} />
          <NumberField label="Target life" unit="cycles" tip="Every joint should outlast this" min={1} value={targets.cycles} onChange={(v) => v && edit((p) => { p.targets.cycles = v }, 'target')} />
          <NumberField label="Tj margin" unit="K" tip="Warn below this junction margin" min={0} value={targets.tj_margin_K} onChange={(v) => v != null && edit((p) => { p.targets.tj_margin_K = v }, 'tjm')} />
        </div>
      </Section>
    </>
  )
}

const DEFAULT_POWER = {
  battery: { series: 2, parallel: 1, capacity_mAh: 500, soc: 0.8, r0_mohm: 40, rc: [{ r_mohm: 20, c_F: 40 }], temp_C: 20 },
  harness: { awg: 22, length_m: 0.5, inductance_uH: 0.6, connector_mohm: 20, fuse_mohm: 20 },
  capacitor: { uF: 470, esr_mohm: 60 }, regulators: [], pyros: [],
}

export function Power() {
  const power = useStore((s) => s.project!.power)
  const targets = useStore((s) => s.project!.targets)
  const edit = useStore((s) => s.edit)
  const { fail, note } = useStore.getState()
  const [curve, setCurve] = useState({ i1: '', p1: '', i2: '', p2: '' })
  if (!power.battery) return <><Empty title="No power system" action={<button className="btn btn-primary" onClick={() => edit((p) => { p.power = structuredClone(DEFAULT_POWER) })}>Add battery and harness</button>}>Enter a battery, harness, regulators and pyro channels to check bus sag and UVLO margins during firing.</Empty>{(power.pyros ?? []).length > 0 && <PyroChannels />}</>
  const patch = (key: 'battery' | 'harness' | 'capacitor', field: string, v: unknown) => edit((p) => { p.power[key] = { ...p.power[key], [field]: v } }, `pw${key}${field}`)
  const f = (key: 'battery' | 'harness' | 'capacitor', field: string, label: string, unit: string, tip: string, min = 0, max?: number) => (
    <NumberField label={label} unit={unit || undefined} tip={tip} min={min} max={max} value={power[key]?.[field]} onChange={(v) => v != null && patch(key, field, v)} />
  )
  const item = (list: 'regulators', i: number, value: object) => edit((p) => { Object.assign(p.power[list][i], value) }, `${list}${i}${Object.keys(value)[0]}`)
  const remove = (list: 'regulators', i: number) => <button className="btn btn-danger !px-1" aria-label="Remove" onClick={() => edit((p) => { p.power[list].splice(i, 1) })}><Trash2 size={12} /></button>
  const points = (t: string) => t.trim().split(/\r?\n/).map((l) => l.split(/[,; \t]+/).map(Number)).filter((r) => r.length >= 2 && r.every(Number.isFinite)).map((r) => [r[0], r[1]])
  return (
    <>
      <Section title="Battery (per cell values)">
        <div className="grid grid-cols-3 gap-2">
          {f('battery', 'series', 'Cells in series', '', 'Series cell count', 1)}
          {f('battery', 'parallel', 'In parallel', '', 'Parallel strings', 1)}
          {f('battery', 'capacity_mAh', 'Capacity', 'mAh', 'Per cell', 1)}
          {f('battery', 'soc', 'State of charge', '0–1', 'At the moment of firing', 0, 1)}
          {f('battery', 'r0_mohm', 'R0', 'mΩ', 'Series resistance per cell at 25 °C', 0)}
          {f('battery', 'temp_C', 'Temperature', '°C', 'Cold raises internal resistance', -60, 90)}
          <NumberField label="R1" unit="mΩ" tip="Polarisation resistance" min={0} value={power.battery.rc?.[0]?.r_mohm ?? 0} onChange={(v) => v != null && patch('battery', 'rc', [{ r_mohm: v, c_F: power.battery.rc?.[0]?.c_F ?? 40 }])} />
          <NumberField label="C1" unit="F" tip="Polarisation capacitance" min={0.001} value={power.battery.rc?.[0]?.c_F ?? 40} onChange={(v) => v != null && patch('battery', 'rc', [{ r_mohm: power.battery.rc?.[0]?.r_mohm ?? 0, c_F: v }])} />
        </div>
        <details className="mt-2">
          <summary className="text-muted cursor-pointer">Fit from datasheet discharge curves</summary>
          <p className="text-muted text-dense">One line per point: state of charge (0–1), cell voltage. Two curves at different currents give R0 too.</p>
          <div className="grid grid-cols-2 gap-2">
            {([['1', curve.i1, curve.p1], ['2', curve.i2, curve.p2]] as const).map(([n, i, p]) => (
              <div key={n}>
                <input aria-label={`Curve ${n} current`} placeholder={`Curve ${n} current A`} value={i} onChange={(e) => setCurve({ ...curve, [`i${n}`]: e.target.value })} />
                <textarea aria-label={`Curve ${n} points`} rows={4} className="mt-1 w-full" placeholder={'0, 3.3\n0.5, 3.75\n1, 4.15'} value={p} onChange={(e) => setCurve({ ...curve, [`p${n}`]: e.target.value })} />
              </div>
            ))}
          </div>
          <button className="btn mt-1" onClick={async () => {
            const curves = [[curve.i1, curve.p1], [curve.i2, curve.p2]].filter(([i, p]) => i && points(p).length >= 2).map(([i, p]) => ({ current_A: Number(i), points: points(p) }))
            try {
              if (!curves.length) throw new Error('Enter a current and at least two points.')
              const fit = await api('fit-battery', { json: { curves, r0_ohm: power.battery.r0_mohm / 1000 } })
              edit((p) => { Object.assign(p.power.battery, fit) })
              note(`Fitted R0 = ${fit.r0_mohm.toFixed(1)} mΩ`)
            } catch (e) { fail(e) }
          }}>Fit</button>
        </details>
      </Section>
      <Section title="Harness and bulk capacitor">
        <div className="grid grid-cols-3 gap-2">
          {f('harness', 'awg', 'Wire gauge', 'AWG', 'Copper wire gauge', 0, 40)}
          {f('harness', 'length_m', 'Length', 'm', 'One way; the return is included')}
          {f('harness', 'inductance_uH', 'Inductance', 'µH', 'Loop inductance')}
          {f('harness', 'connector_mohm', 'Connectors', 'mΩ', 'Total contact resistance')}
          {f('harness', 'fuse_mohm', 'Fuse', 'mΩ', 'Fuse or protection resistance')}
          <div />
          {f('capacitor', 'uF', 'Bulk capacitance', 'µF', 'Near the loads')}
          {f('capacitor', 'esr_mohm', 'ESR', 'mΩ', 'Capacitor series resistance')}
          <NumberField label="UVLO margin" unit="V" tip="Warn below this margin" min={0} value={targets.uvlo_margin_V} onChange={(v) => v != null && edit((p) => { p.targets.uvlo_margin_V = v }, 'uvm')} />
        </div>
      </Section>
      <Section title="Regulators" actions={<button className="btn" onClick={() => edit((p) => { (p.power.regulators ??= []).push({ name: `REG${p.power.regulators.length + 1}`, type: 'buck', vout: 5, iload: 0.5, efficiency: 0.88, uvlo_rising: 6.5, uvlo_falling: 6, restart_ms: 2, branch_mohm: 10 }) })}><Plus size={13} />Regulator</button>}>
        {(power.regulators ?? []).map((r: any, i: number) => (
          <div key={i} className="border-line mb-2 border p-2">
            <div className="grid grid-cols-3 gap-2">
              <TextField label="Name" tip="Label" value={r.name} onChange={(name) => item('regulators', i, { name })} />
              <Select label="Type" tip="Converters draw constant power, LDOs constant current" value={r.type} options={['buck', 'boost', 'ldo']} onChange={(type) => item('regulators', i, { type })} />
              <div className="flex items-end justify-end">{remove('regulators', i)}</div>
              {([['vout', 'Vout', 'V'], ['iload', 'Load', 'A'], r.type === 'ldo' ? ['dropout', 'Dropout', 'V'] : ['efficiency', 'Efficiency', '0–1'], ['uvlo_rising', 'UVLO rising', 'V'], ['uvlo_falling', 'UVLO falling', 'V'], ['restart_ms', 'Restart delay', 'ms'], ['branch_mohm', 'Branch R', 'mΩ']] as string[][]).map(([k, l, u]) =>
                <NumberField key={k + i + r.type} label={l} unit={u} tip={l} min={0} optional={k === 'dropout'} value={r[k]} onChange={(v) => v != null && item('regulators', i, { [k]: v })} />)}
            </div>
          </div>
        ))}
        <NumberField label="Other steady current" unit="A" tip="Loads not behind a listed regulator" optional min={0} value={power.constant_current_A} onChange={(v) => edit((p) => { p.power.constant_current_A = v ?? 0 }, 'const')} />
      </Section>
      <PyroChannels />
    </>
  )
}

/** The pyro channels. A connector set to Pyro owns its channel; only channels entered by hand can be added or removed here. */
function PyroChannels() {
  const project = useStore((s) => s.project)!
  const edit = useStore((s) => s.edit)
  const { power } = project
  const channels: any[] = power.pyros ?? []
  const fets = project.components.filter((c) => c.type === 'mosfet')
  const fetName = (id?: string) => fets.find((c) => c.id === id)?.name
  const set = (i: number, value: object) => edit((p) => { Object.assign(p.power.pyros[i], value) }, `pyros${i}${Object.keys(value)[0]}`)
  const amps = (i: number, ref: string | undefined, v: number) => edit((p) => {
    p.power.pyros[i].current_A = v
    const c = (p.connectors ?? []).find((x: any) => x.ref === ref)
    if (c) c.amps = v
  }, `pyros${i}amps`)
  const times = channels.map((q) => [q.t_fire_ms ?? 0, (q.t_fire_ms ?? 0) + (q.duration_ms ?? 0)])
  const together = channels.filter((_, i) => times.some((t, j) => j !== i && t[0] < times[i][1] && times[i][0] < t[1]))
  const regs = (power.regulators ?? []).length
  return (
    <Section title="Pyro channels" actions={<button className="btn" onClick={() => edit((p) => { (p.power.pyros ??= []).push({ name: `Pyro ${p.power.pyros.length + 1}`, mode: 'current', current_A: 5, t_fire_ms: 20 + 100 * p.power.pyros.length, duration_ms: 50 }) })}><Plus size={13} />Channel without connector</button>}>
      {!channels.length && <p className="text-muted m-0">No pyro channels: only the steady load is checked. Set a connector to Pyro below and its channel appears here.</p>}
      {channels.map((q, i) => (
        <div key={q.connector ?? i} className="border-line mb-2 grid grid-cols-3 items-end gap-2 border p-2">
          <h4 className="col-span-2 m-0">{q.connector ? `Connector ${q.connector}` : q.name}{q.driver && fetName(q.driver) ? `, switched by ${fetName(q.driver)}` : ''}</h4>
          <div className="flex justify-end">{!q.connector && <button className="btn btn-danger !px-1" aria-label={`Remove ${q.name}`} onClick={() => edit((p) => { p.power.pyros.splice(i, 1) })}><Trash2 size={12} /></button>}</div>
          <TextField label="Name" tip="Channel name in the results" value={q.name} onChange={(name) => set(i, { name })} />
          <Select label="Driven by" tip="MOSFET that switches this channel. It is then heated by the pulse only, not all the time" value={q.driver ?? ''} options={[['', 'not set'], ...fets.map((c) => [c.id, c.name] as [string, string])]} onChange={(driver) => set(i, { driver })} />
          <Select label="Load" tip="Constant current source or resistive igniter" value={q.mode ?? 'current'} options={[['current', 'Current'], ['resistance', 'Resistance']]} onChange={(mode) => set(i, { mode, resistance_ohm: q.resistance_ohm ?? 1 })} />
          {q.mode === 'resistance'
            ? <NumberField key="r" label="Igniter" unit="Ω" tip="Igniter plus firing circuit resistance" min={0.01} value={q.resistance_ohm} onChange={(v) => v && set(i, { resistance_ohm: v })} />
            : <NumberField key="a" label="Peak current" unit="A" tip={q.connector ? 'The same value as in the connector table' : 'Firing current'} min={0} value={q.current_A} onChange={(v) => v != null && amps(i, q.connector, v)} />}
          <NumberField label="Fires at" unit="ms" tip="Firing time; equal times fire together" min={0} value={q.t_fire_ms} onChange={(v) => v != null && set(i, { t_fire_ms: v })} />
          <NumberField label="Pulse" unit="ms" tip="How long the MOSFET stays on" min={0.1} value={q.duration_ms} onChange={(v) => v && set(i, { duration_ms: v })} />
        </div>
      ))}
      {channels.length > 0 && (
        <div className="text-dense" data-testid="pyro-summary">
          <h4 className="cap mt-3 mb-1">What the pyro check will compute</h4>
          <ul className="m-0 pl-4">
            <li>{power.battery ? `Bus voltage from the first firing to ${Math.max(...times.map((t) => t[1])) + 200} ms, from battery, harness and capacitor above.` : 'Nothing yet: enter the battery and harness first.'}</li>
            <li>{channels.map((q) => `${q.connector ?? q.name}: ${q.mode === 'resistance' ? `${q.resistance_ohm} Ω` : `${q.current_A} A`} at ${q.t_fire_ms} ms for ${q.duration_ms} ms`).join('; ')}.</li>
            <li>{together.length ? `Fire at the same time, so their currents add up: ${together.map((q) => q.connector ?? q.name).join(', ')}.` : 'No two channels overlap: the bus sees one firing current at a time.'}</li>
            <li>{regs ? `Lowest input voltage and undervoltage lockout margin of ${regs} regulator${regs > 1 ? 's' : ''}.` : 'No regulator is listed, so there is a lowest bus voltage but no lockout margin to compare it with.'}</li>
            <li>Junction rise of each driving MOSFET during its pulse. The pulses add no steady heat to the board.</li>
          </ul>
          {channels.some((q) => !q.driver) && <p className="text-amber mb-0">No driving MOSFET set for {channels.filter((q) => !q.driver).map((q) => q.connector ?? q.name).join(', ')}: a MOSFET that carries this current is counted as on all the time.</p>}
          <p className="text-muted mb-0">New channels start with a 50 ms pulse, 100 ms apart. Set the values of your flight computer.</p>
        </div>
      )}
    </Section>
  )
}
