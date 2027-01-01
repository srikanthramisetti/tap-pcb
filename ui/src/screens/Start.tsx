// What the user sees on launch: the two ways to use the program, and the projects to go on with.
import { ArrowRight, Box, CircuitBoard, FolderOpen, Rocket } from 'lucide-react'
import { useRef, useState } from 'react'
import { api } from '../api'
import { Modal } from '../components/ui'
import { save, useStore, type Mode } from '../store'
import { importFiles, loadSample, openRecent } from './ImportAssign'

const CARDS: { id: Mode; icon: typeof Rocket; title: string; question: string; files: string[]; optional: string; get: string[]; time: string }[] = [
  { id: 'board', icon: CircuitBoard, title: 'PCB only', question: 'How hot does my board get, and how much load can it take?',
    files: ['PCB with its parts, as STEP', 'Gerber files of every copper layer and the outline, and the drill files', 'Electronics BOM (CSV or XLSX)', 'Datasheets (PDF)'], optional: 'No structure needed. You type the supply voltage, the largest current of each rail, the hottest air, and the stack-up from your fabricator.',
    get: ['Temperature map of the board', 'Junction temperature and margin of each part', 'Maximum safe load of each rail, the part that limits it, and what would help'],
    time: 'Seconds for a small board, about half a minute for one with 100 parts' },
  { id: 'structure', icon: Rocket, title: 'PCB in structure', question: 'How does my board perform inside my rocket?',
    files: ['Everything of PCB only', 'Rocket structure, as STEP', 'Structure BOM with the materials (CSV or XLSX)'], optional: 'Optional: pick-and-place and netlist files. You type the bolts, the flight profile and the battery.',
    get: ['Temperatures on the ground, through the flight and over power cycles', 'Solder joint life, warping, vibration and shock', 'Battery sag and regulator resets when pyros fire'],
    time: 'About a minute for a quick check, 10 minutes and more for the full analysis' },
]

export function Start() {
  const project = useStore((s) => s.project)
  const boot = useStore((s) => s.boot)
  const { adopt, fail, set } = useStore.getState()
  const picker = useRef<HTMLInputElement>(null)
  const [next, setNext] = useState<null | (() => void)>(null)
  const open = !!project?.bodies.length
  /** Anything that replaces the open project asks first. */
  const go = (action: () => void) => (open ? setNext(() => action) : action())
  const begin = (mode: Mode) => async () => {
    try {
      await adopt(await api('new', { json: { mode } }))
      set({ start: false, step: mode === 'board' ? 1 : 0 })
    } catch (e) { fail(e) }
  }
  if (!boot) return <p className="text-muted px-4">Connecting…</p>
  return (
    <main className="viewport-grid enter min-h-0 flex-1 overflow-auto" data-testid="start">
      <div className="mx-auto max-w-[1080px] px-6 py-8">
        {open && (
          <button className="btn btn-primary mb-5" onClick={() => set({ start: false })} data-testid="resume"><ArrowRight size={13} />Back to {project!.name}</button>
        )}
        <h1 className="font-display text-title m-0 mb-4">What do you want to find out?</h1>
        <div className="grid grid-cols-2 gap-4 max-[860px]:grid-cols-1">
          {CARDS.map((c) => (
            <section key={c.id} className="bg-line chamfer p-px" aria-label={c.title}>
              <div className="bg-panel chamfer flex h-full flex-col gap-3 p-5">
                <header className="flex items-center gap-3"><c.icon size={26} className="text-cyan shrink-0" aria-hidden /><h2 className="font-display text-readout text-cyan m-0">{c.title}</h2></header>
                <p className="text-title m-0">{c.question}</p>
                <div><div className="cap mb-1">Files you need</div><ul className="m-0 list-disc pl-4">{c.files.map((f) => <li key={f}>{f}</li>)}</ul><p className="text-muted text-dense mt-1 mb-0">{c.optional}</p></div>
                <div><div className="cap mb-1">What you get</div><ul className="m-0 list-disc pl-4">{c.get.map((f) => <li key={f}>{f}</li>)}</ul></div>
                <div><div className="cap mb-1">Typical run time</div><p className="m-0">{c.time}</p></div>
                <div className="mt-auto flex gap-2 pt-2">
                  <button className="btn btn-primary !h-10 flex-1" data-testid={`start-${c.id}`} onClick={() => go(begin(c.id))}>Start {c.title}</button>
                  <button className="btn !h-10" data-testid={c.id === 'board' ? 'sample-board' : 'tutorial-sample'} onClick={() => go(() => loadSample(c.id))}><Box size={13} />Try the sample</button>
                </div>
              </div>
            </section>
          ))}
        </div>
        <section className="mt-6" aria-label="Projects">
          <div className="mb-2 flex items-center gap-2">
            <button className="btn" onClick={() => picker.current?.click()}><FolderOpen size={13} />Open project</button>
            {boot.autosave && !open && <button className="btn" onClick={() => openRecent({ autosave: true })}>Restore last autosave</button>}
            <span className="text-muted text-dense">or drop a .pcbsim file on this window</span>
            <input ref={picker} type="file" accept=".pcbsim" hidden data-testid="open-project" onChange={(e) => { const f = [...(e.target.files ?? [])]; if (f.length) go(() => importFiles(f)); e.target.value = '' }} />
          </div>
          {boot.recent.length > 0 && <>
            <div className="cap mb-1">Recent projects</div>
            <div className="grid grid-cols-2 gap-1 max-[860px]:grid-cols-1">
              {boot.recent.map((path: string) => (
                <button key={path} className="btn !justify-start overflow-hidden" title={path} onClick={() => go(() => openRecent({ path }))}><FolderOpen size={13} /><span className="truncate">{path.split(/[\\/]/).pop()}</span></button>
              ))}
            </div>
          </>}
        </section>
      </div>
      {next && (
        <Modal title={`Save ${project!.name} first?`} onClose={() => setNext(null)}>
          <p className="mt-0">It is open now and will be closed.</p>
          <div className="flex gap-2">
            <button className="btn btn-primary" onClick={async () => { if (await save()) { setNext(null); next() } }}>Save and go on</button>
            <button className="btn btn-danger" onClick={() => { setNext(null); next() }}>Go on without saving</button>
            <button className="btn" onClick={() => setNext(null)}>Cancel</button>
          </div>
        </Modal>
      )}
    </main>
  )
}
