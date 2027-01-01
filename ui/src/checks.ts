// What is unmet on each step, in plain words, and the one click that fixes it. This is the single place the step rail and the
// "What is blocking this step" list both read, so they cannot disagree.
import { api } from './api'
import { groupOf, useStore, type Body } from './store'

type S = ReturnType<typeof useStore.getState>
/** error: the simulation cannot run. caution: it runs but a value is a guess. info: for your attention, never counted. */
export type Check = { level: 'error' | 'caution' | 'info'; text: string; fix?: { label: string; run: () => void | Promise<void> } }

const DISSIPATING = ['ic', 'transistor', 'led']
/** Which values each part type needs before its power can be computed (mirrors core/components.py power()). */
const NEEDS: Record<string, string[]> = { ldo: ['vin', 'vout', 'iload'], buck: ['vout', 'iload'], boost: ['vout', 'iload'], mosfet: ['iload', 'rds_on_mOhm'], resistor: ['iload', 'resistance_ohm'], diode: ['iload', 'vf'] }
/** PCB only mode works these out from the loads (Load step). */
const WORKED_OUT = ['vin', 'iload']
export const hasPower = (c: any, board = false) => c.power_override != null && c.power_override !== '' || (NEEDS[c.type] ? NEEDS[c.type].filter((k) => !board || !WORKED_OUT.includes(k)).every((k) => c[k] != null && c[k] !== '') : Number(c.watts) > 0)

const FIELD: Record<string, string> = { vin: 'input voltage', vout: 'output voltage', iload: 'load current', rds_on_mOhm: 'Rds(on)', resistance_ohm: 'resistance', vf: 'forward voltage' }
/** What a row still lacks, in the words the user sees: "type not set", "needs load current", "needs θJC". Empty when the row is complete. */
export function rowNeeds(c: any, board = false): string[] {
  const out: string[] = []
  const has = (k: string) => c[k] != null && c[k] !== ''
  if (!(c.power_override != null && c.power_override !== '')) {
    if (c.type === 'generic' && !Number(c.watts)) out.push('type not set')
    else if (NEEDS[c.type]) out.push(...NEEDS[c.type].filter((k) => !has(k) && !(board && WORKED_OUT.includes(k))).map((k) => `needs ${FIELD[k] ?? k}`))
    else if (!Number(c.watts)) out.push('needs power')
  }
  if (!['theta_jc', 'theta_jb', 'theta_jc_bot', 'psi_jt', 'theta_ja'].some(has)) out.push('needs θJC')
  if (!has('tj_max')) out.push('needs Tj max')
  return out
}

const go = (step: number, selected?: string) => useStore.getState().set({ step, ...(selected ? { selected } : {}) })
/** Brings the power list in step with the board, the BOM and the parts library. */
export const relink = async () => {
  const s = useStore.getState()
  try { await s.flush(); await s.adopt(await api('components/auto', { method: 'POST' }), true) } catch (e) { s.fail(e) }
}

let last: { key: unknown[]; out: Check[][] } | null = null

/** The list for every step. Cached on the things it reads, so the 60 store updates a second of result playback (which change
 *  only `frame`) cost five comparisons, not a pass over every body. */
export function checks(s: S): Check[][] {
  const key = [s.project, s.boot, s.clearances, s.problems, s.copper, s.results, s.stale]
  if (last && key.every((k, i) => k === last!.key[i])) return last.out
  const out = compute(s)
  last = { key, out }
  return out
}

function compute(s: S): Check[][] {
  const p = s.project
  if (!p) return []
  const bodies = p.bodies
  const quiet = new Set<string>(s.boot?.quiet_refs ?? [])
  const isQuiet = (b: Body) => !!b.ref && quiet.has(b.ref.toUpperCase())
  const board = bodies.filter((b) => groupOf(b) === 'board')
  const structure = bodies.filter((b) => groupOf(b) === 'structure')
  const lacking = (list: Body[]) => list.filter((b) => !b.material || !b.role)
  const candidates = bodies.filter((b) => b.role === 'component' && DISSIPATING.includes(b.part ?? '') && !isQuiet(b))
  const listed = new Set(p.components.map((c) => c.body))
  const missing = candidates.filter((b) => !listed.has(b.id))
  const alone = p.mode === 'board'
  const noPower = p.components.filter((c) => !hasPower(c, alone) && !(c.name && quiet.has(String(c.name).toUpperCase())))
  const noPcb = !bodies.some((b) => b.role === 'pcb')
  const collide = s.clearances.filter((c: any) => c.collision)
  const out: Check[][] = Array.from({ length: 10 }, () => [])

  // The service says in which step a problem is solved; it is listed there and at the Simulate button.
  if (alone) for (const m of s.problems) {
    const at = m.includes('(Load step)') ? 9 : m.includes('(BOM & datasheets step)') ? 3 : 0
    if (at) out[at].push({ level: 'error', text: m.replace(/ \((Load|BOM & datasheets) step\)/, '') })
  }
  for (const m of s.copper) out[0].push({ level: 'error', text: m })
  if (board.length) {
    if (noPcb) out[1].push({ level: 'caution', text: 'No body has the role PCB, so the board is not modelled as a board.' })
    if (lacking(board).length) out[1].push({ level: 'caution', text: `${lacking(board).length} bodies lack a role or material.` })
  }
  if (structure.length && lacking(structure).length) out[2].push({ level: 'caution', text: `${lacking(structure).length} structure bodies lack a material.` })

  const file = s.boot?.structure_review
  const unsure = p.structure_bom && file ? file.bodies.filter((r: any) => r.status !== 'matched' && !structure.find((b) => b.id === r.id)?.material).length : 0
  if (unsure) out[2].push({ level: 'info', text: `${unsure} bodies of the structure BOM need your decision in the table below.` })

  if (bodies.length) {
    if (!p.bom) out[3].push({ level: 'info', text: 'No BOM loaded: it is optional, and lets the datasheets be matched to part numbers.' })
    if (missing.length) out[3].push({ level: 'caution', text: `${missing.length} IC, transistor or LED bodies are not in the list of parts that dissipate power.`, fix: { label: `Add the ${missing.length} parts`, run: relink } })
    for (const c of noPower.slice(0, 12)) out[3].push({ level: 'caution', text: `${c.name}: ${rowNeeds(c, alone).filter((n) => !n.includes('θ') && !n.includes('Tj')).join(', ') || 'no power'}. It counts as 0 W until you fix this.`, fix: { label: `Assign power to ${c.name}`, run: () => go(3, c.body ?? c.id) } })
    const noLimit = p.components.filter((c) => c.tj_max == null || c.tj_max === '')
    if (noLimit.length) out[3].push({ level: 'caution', text: `Maximum junction temperature needed for ${noLimit.map((c) => c.name).join(', ')}: drop the datasheet below or type it. Without it the safe load cannot protect ${noLimit.length === 1 ? 'this part' : 'these parts'}.`, fix: { label: `Go to ${noLimit[0].name}`, run: () => go(3, noLimit[0].body ?? noLimit[0].id) } })
    if (noPower.length > 12) out[3].push({ level: 'caution', text: `${noPower.length - 12} more parts have no power entered.` })
    const r = s.boot?.bom?.reconcile
    if (r?.bom_vs_pnp && (r.bom_vs_pnp.n_a || r.bom_vs_pnp.n_c)) out[3].push({ level: 'info', text: `The BOM and the pick-and-place file differ in ${r.bom_vs_pnp.n_a + r.bom_vs_pnp.n_c} designators. Nothing is blocked.` })
    const gone = (r?.bom_vs_step?.n_a ?? 0) + (r?.pnp_vs_step?.n_a ?? 0)
    if (gone) out[3].push({ level: 'info', text: `${r.bom_vs_step?.n_a ?? 0} BOM designators are missing from the STEP model. Connectors, test points and custom footprints often are: they need no thermal data.` })
    const lib = s.boot?.bom?.datasheets?.filter((d: any) => !d.in_library) ?? []
    if (lib.length) out[3].push({ level: 'caution', text: `${lib.length} part numbers have no datasheet values yet: ${lib.slice(0, 4).map((d: any) => d.part_number).join(', ')}${lib.length > 4 ? ' …' : ''}.` })
    if (collide.length) out[4].push({ level: 'caution', text: `${collide.length} body pair(s) collide: ${collide.slice(0, 3).map((c: any) => `${c.a_name ?? ''} / ${c.b_name ?? ''}`).join(', ')}.` })
    if (!p.connections.length) out[4].push({ level: 'info', text: 'No fasteners: the board has no bolted heat path to the structure.', fix: p.fab?.holes?.length ? { label: `Place bolts in the ${p.fab.holes.length} detected holes`, run: async () => { const t = useStore.getState(); try { await t.flush(); await t.adopt(await api('hardware/bolts', { json: {} })) } catch (e) { t.fail(e) } } } : undefined })
  }
  if (!p.power?.battery) out[5].push({ level: 'info', text: 'No battery entered: it is only needed for the UVLO check.' })
  for (const m of s.problems) out[6].push({ level: 'error', text: m, fix: s.copper.includes(m) ? { label: 'Go to Fab data', run: () => go(0) } : alone && m.includes('(Load step)') ? { label: 'Go to Load', run: () => go(9) } : undefined })
  if (!s.results) out[7].push({ level: 'error', text: s.hidden ?? 'No results yet.', fix: s.problems.length || !bodies.length ? undefined : { label: 'Run the simulation', run: () => useStore.getState().run('simulate') } })
  else if (s.stale) out[7].push({ level: 'caution', text: 'The inputs changed since this run.', fix: { label: 'Run again', run: () => useStore.getState().run('simulate') } })
  return out
}
