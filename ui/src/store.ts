import { create } from 'zustand'
import { api, events, fields as fetchFields, saveFile, type Field } from './api'
import { checks } from './checks'

export type Body = { id: string; name: string; role?: string; group?: string; material?: string | null; mesh?: boolean; ref?: string; part?: string; part_why?: string; src?: Record<string, string>; bbox: number[][]; volume: number; bc?: any; emissivity?: number | null }
export type Project = {
  name: string; bodies: Body[]; placement: { board: { t: number[]; r: number[] }; bodies: Record<string, { t: number[]; r: number[] }> }
  components: any[]; connections: any[]; environment: any; power: any; solver: any; targets: any; custom_materials: any; pcb?: any; calibration?: any; fab?: any; bom?: any; dynamics?: any; currents?: any; connectors?: any[]
  scope?: { kind?: string; margin_mm?: number; planes?: number[]; payload?: number[]; ticks?: Record<string, boolean>; cut_thermal?: string }
  analysis?: { preset?: string; stages?: string[] }
  mode?: Mode; load?: any; structure_bom?: any
}
export type Mode = 'board' | 'structure'
export type ViewMode = 'model' | 'thermal' | 'solder' | 'flow'
export const STEPS = ['Fab data', 'PCB model', 'Structure', 'BOM & datasheets', 'Placement', 'Power', 'Simulate', 'Results', 'Report', 'Load'] as const
/** The steps of each mode, by their number in STEPS. A step keeps its number in both modes; only the rail counts what is shown. */
const SHOWN: Record<Mode, number[]> = { board: [1, 0, 3, 9, 6, 7, 8], structure: [0, 1, 2, 3, 4, 5, 6, 7, 8] }
export const stepsOf = (p: Pick<Project, 'mode'> | null) => SHOWN[p?.mode === 'board' ? 'board' : 'structure']

interface State {
  boot: any | null
  project: Project | null
  results: any | null
  fields: Record<string, Field> | null
  stale: boolean
  problems: string[]
  /** What is missing to take the copper from the Gerber files. While it is not empty no temperature is shown. */
  copper: string[]
  /** Why stored results are not shown. */
  hidden: string | null
  /** Fabrication layer drawn over the 3D board on the Fab data step. */
  overlay: string | null
  /** Copper layer shown in the results, -1 for the outside of the board and parts. */
  layer: number
  step: number
  /** The start screen is shown instead of the project. */
  start: boolean
  selected: string | null
  past: Project[]
  future: Project[]
  job: { kind: string; fraction: number; message: string; stage?: string } | null
  estimate: any | null
  /** Why the last run stopped or was refused, with the lighter setting to offer. */
  stopped: { message: string; suggest?: any; refused?: boolean } | null
  log: { at: string; text: string; level: 'info' | 'error' }[]
  error: string | null
  view: ViewMode
  structure: 'ghost' | 'solid' | 'hidden'
  series: 'peak' | 'steady' | 'cycle' | 'flight'
  frame: number
  playing: boolean
  clip: { on: boolean; axis: 0 | 1 | 2; pos: number }
  probes: { pos: [number, number, number]; vertex: number }[]
  sweep: any[] | null
  calibration: any | null
  validation: any[] | null
  clearances: any[]
  gizmo: { mode: 'translate' | 'rotate'; target: 'board' | 'body' }
  prefs: { reducedMotion: boolean; highContrast: boolean }

  load: () => Promise<void>
  adopt: (state: any, stay?: boolean) => Promise<void>
  edit: (change: (p: Project) => void, key?: string) => void
  undo: () => void
  redo: () => void
  flush: () => Promise<void>
  run: (kind: string, args?: unknown, force?: boolean) => Promise<void>
  refreshEstimate: () => void
  cancel: (what: 'import' | 'solver') => Promise<void>
  note: (text: string, level?: 'info' | 'error') => void
  fail: (e: unknown) => void
  set: (patch: Partial<State>) => void
}

let timer: number | undefined
let ranWith: Project | null = null
let dirty = false
let sending: Promise<void> = Promise.resolve()     // the last save of the project: the next request waits for it, so it cannot overwrite the answer
let lastKey = { key: '', at: 0 }
let socket: WebSocket | null = null

const prefs = () => {
  try { return { reducedMotion: false, highContrast: false, ...JSON.parse(localStorage.getItem('prefs') ?? '{}') } } catch { return { reducedMotion: false, highContrast: false } }
}

export const useStore = create<State>((set, get) => {
  const connect = () => {
    socket = events()
    socket.onmessage = async (msg) => {
      const e = JSON.parse(msg.data)
      if (e.type === 'progress') {
        // An import's request may already have returned when its last event arrives: that one must not start a job nobody ends.
        if (e.kind === 'import' && get().job?.kind !== 'import') return
        set({ job: { ...get().job, kind: e.kind, fraction: e.fraction, message: e.message } })
        if (e.kind !== 'import') get().note(e.message)
      } else if (e.type === 'stage') {
        const job = get().job
        if (job) set({ job: { ...job, stage: e.stage } })
      } else if (e.type === 'partial') {
        // A stage finished: its results are shown now, while the next one runs.
        await keep()
        get().note(`Results so far: ${e.done.join(', ')} finished; ${e.running} running`)
      } else if (e.type === 'done') {
        set({ job: null })
        if (e.kind === 'simulate') {
          try {
            const [results, f] = await Promise.all([api('results'), fetchFields()])
            set({ results, fields: f, stale: get().project !== ranWith, view: 'thermal', series: 'peak', frame: 0, probes: [], step: 7 })
            get().note(`Simulation finished: peak ${results.thermal.T_max.toFixed(1)} °C, ${results.warnings.length} warnings`)
          } catch (err) { get().fail(err) }
        } else if (e.kind === 'sweep') set({ sweep: e.payload })
        else if (e.kind === 'calibrate') set({ calibration: e.payload })
        else set({ validation: e.payload })
      } else if (e.type === 'error') {
        set({ job: null, error: e.message, stopped: { message: e.message, suggest: e.suggest } })
        get().note(e.message, 'error')
        if (e.partial) await keep()
      } else if (e.type === 'cancelled') {
        set({ job: null })
        get().note(e.partial ? 'Run cancelled: the stages that finished are kept' : 'Run cancelled')
        if (e.partial) await keep()
      }
    }
    socket.onclose = () => setTimeout(connect, 1000)
  }

  /** Fetch the results the server holds now (a partial run's, or what a stopped run kept), staying on this step. */
  const keep = async () => {
    try {
      const [results, f] = await Promise.all([api('results'), fetchFields()])
      set({ results, fields: f, stale: get().project !== ranWith })
    } catch (err) { get().fail(err) }
  }

  let estimating: number | undefined

  const push = () => {
    dirty = true
    window.clearTimeout(timer)
    timer = window.setTimeout(() => get().flush(), 350)
  }

  return {
    boot: null, project: null, results: null, fields: null, stale: false, problems: [], copper: [], hidden: null, overlay: null, layer: -1, step: 0, start: true, selected: null,
    past: [], future: [], job: null, estimate: null, stopped: null, log: [], error: null, view: 'model', structure: 'ghost', series: 'peak', frame: 0, playing: false,
    clip: { on: false, axis: 2, pos: 0.5 }, probes: [], sweep: null, calibration: null, validation: null, clearances: [],
    gizmo: { mode: 'translate', target: 'board' },
    prefs: prefs(),

    set: (patch) => {
      set(patch)
      if (patch.prefs) localStorage.setItem('prefs', JSON.stringify(patch.prefs))
    },
    note: (text, level = 'info') => set((s) => ({ log: [...s.log.slice(-300), { at: new Date().toLocaleTimeString(), text, level }] })),
    fail: (e) => {
      const message = e instanceof Error ? e.message : String(e)
      set({ error: message })
      get().note(message, 'error')
    },

    load: async () => {
      if (!socket) connect()
      try {
        const boot = await api('state')
        await get().adopt(boot)
        if (boot.project.bodies.length) set({ start: false })       // the page was reloaded, or the service was given a project
      } catch (e) { get().fail(e) }
    },

    // Take a whole new document from the server (load, import, sample, open).
    // stay: the same document after a change made by the service (BOM, parts library): the selection and the view stay as they are.
    adopt: async (boot, stay = false) => {
      window.clearTimeout(timer)
      dirty = false
      let f = null
      if (boot.results) f = await fetchFields().catch(() => null)
      const ids = stepsOf(boot.project)
      set({ boot, project: boot.project, step: ids.includes(get().step) ? get().step : ids[0], results: boot.results, fields: f, problems: boot.problems, copper: boot.copper_problems, hidden: boot.hidden, stale: boot.stale, past: [], future: [],
            ...(stay ? { view: f ? get().view : 'model' } : { selected: null, probes: [], sweep: null, calibration: null, view: f ? 'thermal' : 'model', series: 'peak', frame: 0 }) })
      if (stay) get().refreshEstimate()
    },

    edit: (change, key = '') => {
      const current = get().project
      if (!current) return
      const next = structuredClone(current)
      change(next)
      const now = Date.now()
      // Typing into one field is one undo step, not one per keystroke.
      const merge = key !== '' && lastKey.key === key && now - lastKey.at < 1200
      lastKey = { key, at: now }
      set((s) => ({ project: next, past: merge ? s.past : [...s.past.slice(-80), current], future: [], stale: !!s.results }))
      push()
    },
    undo: () => {
      const { past, project, future } = get()
      if (!past.length || !project) return
      lastKey.key = ''
      set({ project: past[past.length - 1], past: past.slice(0, -1), future: [project, ...future], stale: !!get().results })
      push()
    },
    redo: () => {
      const { past, project, future } = get()
      if (!future.length || !project) return
      lastKey.key = ''
      set({ project: future[0], future: future.slice(1), past: [...past, project], stale: !!get().results })
      push()
    },
    flush: async () => {
      window.clearTimeout(timer)
      await sending
      const project = get().project
      if (!project || !dirty) return
      dirty = false
      let sent = () => {}
      sending = new Promise((ok) => { sent = ok })
      try {
        const { problems, stale, copper_problems, hidden } = await api('project', { method: 'PUT', json: project })
        const back = get().hidden && !hidden && !get().results
        set({ problems, stale, copper: copper_problems, hidden, ...(hidden ? { results: null, fields: null, view: 'model' } : {}) })
        if (back) { await keep(); set({ stale }) }
      } catch (e) { get().fail(e) } finally { sent() }
      get().refreshEstimate()
    },
    refreshEstimate: () => {
      window.clearTimeout(estimating)
      estimating = window.setTimeout(async () => {
        if (!get().project?.bodies.length) return set({ estimate: null })
        try { set({ estimate: await api('estimate') }) } catch (e) { get().note(`Estimate not available: ${e instanceof Error ? e.message : e}`, 'error') }
      }, 150)
    },

    run: async (kind, args = {}, force = false) => {
      try {
        await get().flush()
        if (kind === 'simulate') ranWith = get().project
        set({ job: { kind, fraction: 0, message: 'starting' }, error: null, stopped: null })
        await api('job', { json: { kind, args, force } })
      } catch (e: any) {
        set({ job: null })
        if (e?.status === 409 && e.detail?.memory) set({ stopped: { message: e.message, suggest: e.detail.suggest, refused: true } })
        get().fail(e)
      }
    },
    cancel: async (what) => { await api('cancel', { json: { what } }).catch(get().fail) },
  }
})

/** Saves to a .pcbsim file the user picks. False when nothing was saved. */
export async function save() {
  const s = useStore.getState()
  if (!s.project?.bodies.length) return false
  try {
    await s.flush()
    const where = await saveFile('save', `${s.project.name.replace(/[^\w -]/g, '') || 'project'}.pcbsim`)
    if (where) s.note(`Saved ${where}`)
    return !!where
  } catch (e) { s.fail(e); return false }
}

export type Status = 'todo' | 'partial' | 'ready' | 'done'

export type Group = 'board' | 'structure'
const BOARD_ROLES = new Set(['pcb', 'component', 'standoff', 'bolt', 'thermal_pad'])
/** Which step's table a body belongs to. A body with no role yet stays where it was imported. */
export const groupOf = (b: { role?: string; group?: string }): Group => (b.role ? (BOARD_ROLES.has(b.role) ? 'board' : 'structure') : ((b.group as Group) ?? 'board'))

/** State of each step and, when unfinished, exactly what is missing. The reasons come from checks.ts, the same list the panel shows. */
export function stepStatus(s: State): [Status, string][] {
  const p = s.project
  if (!p) return STEPS.map(() => ['todo', 'Loading'])
  const n = p.bodies.length
  const board = p.bodies.filter((b) => groupOf(b) === 'board')
  const structure = p.bodies.filter((b) => groupOf(b) === 'structure')
  const c = checks(s)
  // Errors and cautions make a step incomplete; information never does.
  const need = (i: number, ok: [Status, string]): [Status, string] => {
    const open = (c[i] ?? []).filter((x) => x.level !== 'info')
    return open.length ? ['partial', open.map((x) => x.text.replace(/\.$/, '')).join('; ')] : ok
  }
  const noBoard: [Status, string] = ['todo', 'Import the PCB model first']
  return [
    !n && !p.fab ? ['todo', 'Drop the Gerber and drill files'] : need(0, ['done', 'Copper, holes and stack-up complete']),
    !board.length ? ['todo', 'Drop the PCB STEP file'] : need(1, ['done', 'Complete']),
    !structure.length ? ['ready', 'Optional: drop the rocket structure STEP file'] : need(2, ['done', 'Complete']),
    !n ? noBoard : need(3, ['done', 'Complete']),
    !n ? noBoard : need(4, ['done', p.connections.length ? `${p.connections.length} fasteners` : 'No fasteners (optional)']),
    p.power.battery ? ['done', 'Battery and loads set'] : ['todo', 'Optional: needed for the UVLO check'],
    s.problems.length ? ['partial', s.problems.join(' ')] : s.results && !s.stale ? ['done', 'Results are current'] : ['ready', s.stale ? 'Inputs changed: run again' : 'Ready to run'],
    s.results ? [s.stale ? 'partial' : 'ready', s.stale ? 'Results are out of date' : 'View results'] : ['todo', 'Run a simulation'],
    s.results ? ['ready', 'Export PDF'] : ['todo', 'Run a simulation'],
    !n ? noBoard : need(9, ['done', 'Complete']),
  ]
}
