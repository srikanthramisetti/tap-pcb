// PCB only results: how much load the board can take, and how far every part is from its limit.
import { Badge, Section, fmt } from '../components/ui'
import { useStore } from '../store'

/** "Safe load: 54% of what you entered", rounded down. */
export const safePercent = (r: any) => `${Math.floor(r.limits.all.factor * 100 + 1e-6)}%`
const safeOf = (r: any) => (r.loads?.over?.length ? 'the load the ratings allow' : 'what you entered')

export const caseShort = (r: any) => (r.loads.over?.length ? 'at the load you entered, cut to the ratings' : 'at the load you entered')

/** What a junction temperature means for the part: the one limit is the datasheet maximum minus the wanted margin (core/simulate.py). */
export const levelOf = (c: any) => (c.shuts_down || (c.tj_max != null && c.tj > c.tj_max) ? 'critical' : c.margin == null ? 'info' : c.margin < 0 ? 'caution' : 'ok')
export const roomText = (c: any) => (c.margin == null ? 'no limit known' : c.margin < 0 ? `${(-c.margin).toFixed(0)} K over the limit` : `${c.margin.toFixed(0)} K to the limit`)

/** The load case of the numbers on this page, and what the two kinds of temperature are. */
export function CaseNote({ r }: { r: any }) {
  const air = r.assumptions?.find((t: string) => t.startsWith('Air at'))
  const off = r.components.filter((c: any) => c.shuts_down)
  return (
    <div className="text-dense px-3 pt-3" data-testid="case-note">
      <p className="m-0"><b>Load case:</b> {r.loads ? `${r.loads.case}. Steady state.` : 'the worst of all cases that were run; the table names the case of each part.'} {air}</p>
      {off.map((c: any) => <p key={c.name} role="alert" className="text-magenta my-1">{c.name} would shut down: its junction would pass the {c.t_shutdown} °C at which it switches itself off. The map shows the calculation with every part kept running ({c.tj.toFixed(0)} °C for {c.name}); the board does not reach that state.</p>)}
      <details className="text-muted"><summary className="cursor-pointer">Surface and junction temperature</summary>
        <p className="mt-1 mb-0">Surface: the hottest point you could touch, on the board or the outside of a part. Junction: the chip inside the part. It is hotter than the surface, and the datasheet limit is for the junction.</p></details>
    </div>
  )
}

export function MaxLoad({ r }: { r: any }) {
  const lim = r.limits
  if (!lim) return <Section title="Maximum safe load"><p className="text-muted m-0">Not worked out in this run.</p></Section>
  const all = lim.all
  return (
    <div data-testid="max-load">
      <Section title="Maximum safe load, all outputs together">
        {!all ? <p className="m-0">{r.loads?.outputs?.length ? 'No part has a maximum junction temperature, so there is no limit to compare with.' : 'No steady load was entered.'}</p> : <>
          <p className="text-readout text-cyan m-0" data-testid="max-factor">Safe load: {safePercent(r)} of {safeOf(r)}</p>
          <p className="mt-1 mb-2">At the safe load {all.text}</p>
          {all.factor < 1 && <p className="mt-0"><Badge level="critical" text="The load you entered is above the safe load" /></p>}
          <table><thead><tr><th>Output</th><th>Entered A</th><th>Applied A</th><th>Safe A</th></tr></thead><tbody>
            {r.loads.outputs.map((o: any) => <tr key={o.id}><td>{o.name}{o.assumed && <span className="text-amber text-cap block">assumed: {o.assumed}</span>}</td><td className="num">{fmt(o.asked, 2)}</td><td className="num">{fmt(o.amps, 2)}</td><td className="num"><span className="font-medium">{fmt(all.amps[o.id], 2)}</span></td></tr>)}
          </tbody></table>
          <Why row={all} />
        </>}
      </Section>
      {lim.each.length > 0 && (
        <Section title="Safe load of each output alone, the others as entered">
          {lim.each.map((e: any) => (
            <details key={e.id} className="border-line border-b py-1">
              <summary className="cursor-pointer"><span>{e.name}</span> <span className="num font-medium">{fmt(e.amps, 2)} A</span> <span className="text-muted num text-dense">of {fmt(e.design, 2)} A entered</span><span className="text-dense block">{e.text}</span></summary>
              <Why row={e} />
            </details>
          ))}
        </Section>
      )}
      {lim.blind.length > 0 && <Section title="Not checked"><p className="m-0">No maximum junction temperature is known for: {lim.blind.join(', ')}. Enter it in BOM & datasheets.</p></Section>}
    </div>
  )
}

function Why({ row }: { row: any }) {
  return (
    <div className="mt-2">
      {row.rise_K > 0 && <>
        <div className="cap mb-1">At that load: where the {row.rise_K.toFixed(0)} K above the air come from</div>
        <table><tbody>
          <tr><td>Its own {row.watts.toFixed(2)} W</td><td className="num">{row.own_K.toFixed(0)} K</td></tr>
          <tr><td>Heat of the other parts</td><td className="num">{row.others_K.toFixed(0)} K</td></tr>
        </tbody></table>
      </>}
      {row.fixes.length > 0 && <><div className="cap mt-2 mb-1">What would help</div><ul className="m-0 list-disc pl-4">{row.fixes.map((f: string) => <li key={f}>{f}</li>)}</ul></>}
    </div>
  )
}

export function BoardParts({ r }: { r: any }) {
  const want = r.limits?.margin_K ?? useStore.getState().project!.targets.tj_margin_K
  return (
    <Section title={r.loads ? `Junction temperatures ${caseShort(r)}` : 'Junction temperatures, worst case of each part'}>
      <p className="text-dense text-muted mt-0">Limit: datasheet Tj max minus {want} K. The safe load is found against the same limit.</p>
      <table data-testid="board-parts"><thead><tr><th>Part</th><th>W</th><th>Tj °C</th><th>Tj max °C</th><th>Limit °C</th><th>Room K</th>{!r.loads && <th>Case</th>}</tr></thead><tbody>
        {[...r.components].sort((a: any, b: any) => (a.margin ?? 1e9) - (b.margin ?? 1e9)).map((c: any) => (
          <tr key={c.name} className="selectable" title={`${c.method}. ${c.formula}`} onClick={() => useStore.getState().set({ selected: useStore.getState().project!.components.find((x) => x.id === c.id)?.body ?? null })}>
            <td>{c.name}</td><td className="num">{c.power_W.toFixed(2)}</td><td className="num">{c.shuts_down ? <span className="text-magenta">shuts down above {c.t_shutdown}</span> : c.tj.toFixed(1)}</td><td className="num">{c.tj_max ?? '–'}</td><td className="num">{c.limit ?? '–'}</td>
            <td className="num">{c.margin == null ? '–' : <Badge level={levelOf(c)} text={c.shuts_down ? 'over' : c.margin.toFixed(1)} />}</td>{!r.loads && <td>{c.case}</td>}</tr>
        ))}
      </tbody></table>
    </Section>
  )
}
