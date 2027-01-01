import { AlertOctagon, AlertTriangle, CheckCircle2, Info } from 'lucide-react'
import { useEffect, useState, type ReactNode } from 'react'

export function NumberField({ label, unit, tip, value, onChange, optional, min, max, placeholder }: {
  label: string; unit?: string; tip: string; value: number | string | null | undefined
  onChange: (v: number | null) => void; optional?: boolean; min?: number; max?: number; placeholder?: string
}) {
  const [text, setText] = useState(value == null ? '' : String(value))
  useEffect(() => {
    // Follow outside changes (undo, load) without fighting what is being typed.
    setText((t) => (t !== '' && Number(t) === Number(value) ? t : value == null ? '' : String(value)))
  }, [value])
  const n = Number(text)
  const error = text === '' ? (optional ? '' : 'Required') : !Number.isFinite(n) ? 'Enter a number'
    : min !== undefined && n < min ? `At least ${min}` : max !== undefined && n > max ? `At most ${max}` : ''
  return (
    <label className="flex min-w-0 flex-col gap-1">
      <span className="cap" data-tip={tip || undefined} tabIndex={-1}>{label}{unit && <span className="normal-case"> [{unit}]</span>}</span>
      <input inputMode="decimal" value={text} placeholder={placeholder} aria-invalid={!!error} aria-label={label}
        onChange={(e) => {
          const s = e.target.value.replace(',', '.')
          setText(s)
          const v = Number(s)
          if (s === '') { if (optional) onChange(null) }
          else if (Number.isFinite(v) && (min === undefined || v >= min) && (max === undefined || v <= max)) onChange(v)
        }} />
      {error && <span className="text-magenta text-cap">{error}</span>}
    </label>
  )
}

export function TextField({ label, tip, value, onChange }: { label: string; tip: string; value: string; onChange: (v: string) => void }) {
  return (
    <label className="flex min-w-0 flex-col gap-1">
      <span className="cap" data-tip={tip} tabIndex={-1}>{label}</span>
      <input value={value ?? ''} aria-label={label} onChange={(e) => onChange(e.target.value)} />
    </label>
  )
}

export function Select({ label, tip, value, options, onChange }: {
  label?: string; tip?: string; value: string; options: [string, string][] | string[]; onChange: (v: string) => void
}) {
  const select = (
    <select value={value} aria-label={label ?? tip} onChange={(e) => onChange(e.target.value)}>
      {options.map((o) => { const [v, t] = typeof o === 'string' ? [o, o] : o; return <option key={v} value={v}>{t}</option> })}
    </select>
  )
  if (!label) return select
  return <label className="flex min-w-0 flex-col gap-1"><span className="cap" data-tip={tip} tabIndex={-1}>{label}</span>{select}</label>
}

export function Section({ title, actions, children }: { title: string; actions?: ReactNode; children: ReactNode }) {
  return (
    <section className="border-line border-b px-3 py-3">
      <header className="mb-2 flex items-center justify-between gap-2">
        <h3 className="cap m-0">{title}</h3>
        <div className="flex gap-1">{actions}</div>
      </header>
      {children}
    </section>
  )
}

export function Empty({ title, children, action }: { title: string; children: ReactNode; action?: ReactNode }) {
  return (
    <div className="enter flex flex-col items-start gap-3 px-4 py-6">
      <h3 className="text-title m-0">{title}</h3>
      <p className="text-muted m-0">{children}</p>
      {action}
    </div>
  )
}

const SEVERITY = {
  critical: { icon: AlertOctagon, color: 'text-magenta', word: 'Critical' },
  caution: { icon: AlertTriangle, color: 'text-amber', word: 'Caution' },
  info: { icon: Info, color: 'text-muted', word: 'Info' },
  ok: { icon: CheckCircle2, color: 'text-green', word: 'OK' },
} as const

export function Badge({ level, text }: { level: keyof typeof SEVERITY; text?: string }) {
  const { icon: Icon, color, word } = SEVERITY[level]
  return <span className={`${color} inline-flex items-center gap-1 whitespace-nowrap`}><Icon size={13} aria-hidden />{text ?? word}</span>
}

export function Readout({ label, value, unit, tone = 'text-text' }: { label: string; value: ReactNode; unit?: string; tone?: string }) {
  return (
    <div className="bg-raised chamfer px-3 py-2">
      <div className="cap">{label}</div>
      <div className={`num text-readout ${tone}`}>{value}<span className="text-muted text-dense"> {unit}</span></div>
    </div>
  )
}

export function Modal({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  useEffect(() => {
    const key = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [onClose])
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/60 pt-[10vh]" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div role="dialog" aria-label={title} className={`bg-line chamfer enter p-px ${wide ? 'w-[760px]' : 'w-[520px]'} max-w-[94vw]`}>
        <div className="bg-panel chamfer max-h-[76vh] overflow-auto p-4">
          <h2 className="text-title mt-0 mb-3">{title}</h2>
          {children}
        </div>
      </div>
    </div>
  )
}

export const fmt = (v: number | null | undefined, d = 1) => (v == null ? '–' : v.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d }))
export const cycles = (v: number | null | undefined) => (v == null ? '–' : v > 1e9 ? '>1e9' : Math.round(v).toLocaleString('en-US'))

/** What file this step needs and how to export it from each design tool. */
export function HowTo({ title = 'Which file, and how to export it', rows }: { title?: string; rows: [string, string, string][] }) {
  return (
    <details className="border-line border-b px-3 py-2">
      <summary className="text-muted cursor-pointer">{title}</summary>
      <table className="mt-2"><thead><tr><th>File</th><th>KiCad</th><th>Altium</th></tr></thead><tbody>
        {rows.map(([file, kicad, altium]) => <tr key={file}><td className="align-top">{file}</td><td className="align-top">{kicad}</td><td className="align-top">{altium}</td></tr>)}
      </tbody></table>
    </details>
  )
}
