// Vibration and shock inputs (Power step) and their results (Results, Structural tab). Every number is the user's; nothing is assumed.
import { Plus, Trash2, Upload } from 'lucide-react'
import { useRef } from 'react'
import { api, upload } from '../api'
import { Badge, NumberField, Section, Select } from '../components/ui'
import { useStore } from '../store'

const AXES: [string, string][] = [['0', 'X'], ['1', 'Y'], ['2', 'Z']]

export function DynamicsInputs() {
  const dyn = useStore((s) => s.project!.dynamics) ?? {}
  const edit = useStore((s) => s.edit)
  const flight = useStore((s) => s.project!.environment.flight)
  const picker = useRef<HTMLInputElement>(null)
  const put = (patch: object, key = '') => edit((p) => { p.dynamics = { ...(p.dynamics ?? {}), ...patch } }, key)
  const q = dyn.quasi_static ?? {}
  const v = dyn.vibration ?? {}
  const psd: number[][] = v.psd ?? []
  const shocks: any[] = dyn.shock ?? []
  const setShock = (i: number, patch: object) => put({ shock: shocks.map((s, j) => (j === i ? { ...s, ...patch } : s)) }, `shock${i}`)
  async function openRocket(file: File) {
    const s = useStore.getState()
    try {
      const f = await upload('flight', 'file', [file])
      edit((p) => { p.environment.flight = f })
      s.note(`Flight read: apogee ${f.apogee_m.toFixed(0)} m, peak ${f.max_g.toFixed(1)} g`)
    } catch (e) { s.fail(e) }
  }
  return (
    <>
      <Section title="Flight events (OpenRocket CSV)" actions={<button className="btn" onClick={() => picker.current?.click()}><Upload size={13} />Import CSV</button>}>
        <input ref={picker} type="file" accept=".csv" hidden data-testid="flight-input" onChange={(e) => { const f = e.target.files?.[0]; if (f) openRocket(f); e.target.value = '' }} />
        {!flight ? <p className="text-muted m-0">Export the simulation from OpenRocket with Time, Altitude, Vertical velocity and Total acceleration, then import it. Events fill the suggestions below; you still choose what is analysed.</p> : (
          <>
            <p className="mt-0">Apogee {flight.apogee_m.toFixed(0)} m at {flight.apogee_t_s.toFixed(1)} s. Peak acceleration {flight.max_g.toFixed(1)} g. Descent {flight.descent_mps ? `${flight.descent_mps.toFixed(1)} m/s` : 'not found'}, landing {flight.landing_mps.toFixed(1)} m/s.</p>
            <div className="flex flex-wrap gap-2">
              <button className="btn" onClick={() => put({ quasi_static: { ...q, g: Math.round(flight.max_g * 10) / 10 } })}>Use peak {flight.max_g.toFixed(1)} g as the steady load</button>
              <button className="btn" onClick={() => edit((p) => { p.environment.profile = flight.rows.map((r: any) => ({ t_s: r.t_s, alt_m: r.alt_m, accel_g: r.accel_g })) })}>Use altitude and acceleration as the flight profile</button>
              {flight.landing_mps != null && <button className="btn" onClick={() => put({ shock: [...shocks, { kind: 'landing', name: 'Landing', descent_mps: Math.round(flight.landing_mps * 10) / 10 }] })}>Add a landing shock at {flight.landing_mps.toFixed(1)} m/s</button>}
            </div>
            {flight.notes.map((n: string) => <p key={n} className="text-muted text-dense mb-0">{n}</p>)}
          </>
        )}
      </Section>
      <Section title="Steady acceleration">
        <div className="grid grid-cols-3 gap-2">
          <NumberField label="Load" unit="g" tip="Constant acceleration of the whole assembly" optional min={0} value={q.g} onChange={(g) => put({ quasi_static: { ...q, g: g ?? undefined } }, 'qs')} />
          <Select label="Along" tip="World axis of the load" value={String(q.axis ?? 2)} options={AXES} onChange={(a) => put({ quasi_static: { ...q, axis: Number(a) } })} />
        </div>
      </Section>
      <Section title="Random vibration" actions={<button className="btn" onClick={() => put({ vibration: { ...v, psd: [...psd, [psd.length ? psd[psd.length - 1][0] * 2 : 20, 0.01]] } })}><Plus size={13} />Point</button>}>
        <p className="text-muted mt-0">Power spectral density points, log-log between them. Enter the spec your launch or test requires.</p>
        {psd.map((row, i) => (
          <div key={i} className="mb-1 grid grid-cols-[1fr_1fr_auto] items-end gap-2">
            <NumberField label="Frequency" unit="Hz" tip="Frequency" min={1} value={row[0]} onChange={(f) => f != null && put({ vibration: { ...v, psd: psd.map((r, j) => (j === i ? [f, r[1]] : r)) } }, `psdf${i}`)} />
            <NumberField label="PSD" unit="g²/Hz" tip="Acceleration spectral density" min={1e-9} value={row[1]} onChange={(w) => w != null && put({ vibration: { ...v, psd: psd.map((r, j) => (j === i ? [r[0], w] : r)) } }, `psdw${i}`)} />
            <button className="btn btn-danger" aria-label="Remove point" onClick={() => put({ vibration: { ...v, psd: psd.filter((_, j) => j !== i) } })}><Trash2 size={13} /></button>
          </div>
        ))}
        <div className="mt-2 grid grid-cols-3 gap-2">
          <NumberField label="Q" tip="Amplification at resonance. Empty uses the square root of each frequency, and the results say so" optional min={1} value={v.Q} onChange={(Q) => put({ vibration: { ...v, Q: Q ?? undefined } }, 'Q')} />
          <Select label="Along" tip="World axis of the vibration" value={String(v.axis ?? 2)} options={AXES} onChange={(a) => put({ vibration: { ...v, axis: Number(a) } })} />
        </div>
      </Section>
      <Section title="Shock" actions={<>
        <button className="btn" onClick={() => put({ shock: [...shocks, { kind: 'peak', name: 'Deployment', peak_g: 20, pulse_ms: 10 }] })}><Plus size={13} />Deployment</button>
        <button className="btn" onClick={() => put({ shock: [...shocks, { kind: 'landing', name: 'Landing', descent_mps: flight?.landing_mps ?? 5 }] })}><Plus size={13} />Landing</button>
      </>}>
        {shocks.length === 0 && <p className="text-muted m-0">Half-sine pulses. A landing needs the speed and either a stopping distance or a pulse length: the app assumes neither.</p>}
        {shocks.map((s, i) => (
          <div key={i} className="border-line mb-2 grid grid-cols-3 gap-2 border p-2">
            <span className="col-span-3 flex items-center justify-between"><strong>{s.name} ({s.kind === 'landing' ? 'landing' : 'pulse'})</strong>
              <button className="btn btn-danger" aria-label={`Remove ${s.name}`} onClick={() => put({ shock: shocks.filter((_, j) => j !== i) })}><Trash2 size={13} /></button></span>
            {s.kind === 'landing' ? <>
              <NumberField label="Descent speed" unit="m/s" tip="Speed at touchdown" min={0} value={s.descent_mps} onChange={(x) => setShock(i, { descent_mps: x })} />
              <NumberField label="Stopping distance" unit="mm" tip="How far the body travels while stopping" optional min={0.1} value={s.stop_mm} onChange={(x) => setShock(i, { stop_mm: x ?? undefined })} />
              <NumberField label="Or pulse length" unit="ms" tip="Duration of the deceleration pulse" optional min={0.1} value={s.pulse_ms} onChange={(x) => setShock(i, { pulse_ms: x ?? undefined })} />
            </> : <>
              <NumberField label="Peak" unit="g" tip="Peak acceleration of the pulse" min={0} value={s.peak_g} onChange={(x) => setShock(i, { peak_g: x })} />
              <NumberField label="Pulse length" unit="ms" tip="Half-sine duration" min={0.1} value={s.pulse_ms} onChange={(x) => setShock(i, { pulse_ms: x })} />
            </>}
            <Select label="Along" tip="World axis" value={String(s.axis ?? 2)} options={AXES} onChange={(a) => setShock(i, { axis: Number(a) })} />
          </div>
        ))}
      </Section>
    </>
  )
}

export function StructuralTab({ r }: { r: any }) {
  const d = r.dynamics
  if (!d) return <Section title="Structural"><p className="text-muted m-0">No steady, vibration or shock case was set up in the Power step.</p></Section>
  if (d.error) return <Section title="Structural"><p><Badge level="caution" text="Not run" /> {d.error}</p></Section>
  return (
    <>
      <Section title="Modes"><p className="num m-0">{d.modes_Hz.map((f: number) => `${f.toFixed(0)} Hz`).join(', ')}</p></Section>
      <Section title="Board deflection by case">
        <table><thead><tr><th>Case</th><th>Max mm</th></tr></thead><tbody>
          {d.cases.map((c: any, i: number) => <tr key={i} title={c.note ?? ''}><td>{c.title}{c.note && <div className="text-dense text-muted">{c.note}</div>}{c.error && <div className="text-amber">{c.error}</div>}</td><td className="num">{c.max_mm == null ? '–' : c.max_mm.toFixed(3)}</td></tr>)}
        </tbody></table>
      </Section>
      {d.cases.filter((c: any) => c.joints_mm && Object.keys(c.joints_mm).length).slice(0, 1).map((c: any) => (
        <Section key="j" title={`Deflection at each part: ${c.title}`}>
          <table><tbody>{Object.entries(c.joints_mm as Record<string, number>).sort((a, b) => b[1] - a[1]).map(([k, x]) => <tr key={k}><td>{k}</td><td className="num">{x.toFixed(4)} mm</td></tr>)}</tbody></table>
        </Section>
      ))}
      <Section title="What this rests on"><ul className="m-0 pl-4">{d.notes.map((n: string) => <li key={n}>{n}</li>)}</ul></Section>
    </>
  )
}
