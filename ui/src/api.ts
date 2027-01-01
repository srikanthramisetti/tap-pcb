const token = document.querySelector<HTMLMetaElement>('meta[name="pcbsim-token"]')!.content

export async function api<T = any>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  const headers: Record<string, string> = { 'x-token': token }
  let body = init.body
  if (init.json !== undefined) {
    headers['content-type'] = 'application/json'
    body = JSON.stringify(init.json)
  }
  let res: Response
  try {
    res = await fetch(`/api/${path}`, { ...init, headers, body, method: init.method ?? (body ? 'POST' : 'GET') })
  } catch {
    throw new Error('The simulation service is not responding. Restart the application.')
  }
  if (!res.ok) {
    const detail = await res.json().then((j) => j.detail, () => res.statusText)
    throw Object.assign(new Error(typeof detail === 'string' ? detail : detail?.message ?? JSON.stringify(detail)), { status: res.status, detail })
  }
  const type = res.headers.get('content-type') ?? ''
  return (type.includes('json') ? res.json() : res.blob()) as Promise<T>
}

export function upload<T = any>(path: string, field: string, files: File[]) {
  const form = new FormData()
  files.forEach((f) => form.append(field, f))
  return api<T>(path, { method: 'POST', body: form })
}

export const events = () => new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws?token=${token}`)

// Display meshes are fetched, decoded and edge-extracted in a few Web Workers, so none of it runs on the page's main thread.
let workers: Worker[] = []
const waiting = new Map<number, { ok: (m: BodyMesh) => void; no: (e: Error) => void }>()
let serial = 0
export interface BodyMesh { positions: Float32Array; indices: Uint32Array; edges: Float32Array }

export function bodyMesh(id: string): Promise<BodyMesh> {
  if (!workers.length) {
    workers = Array.from({ length: Math.min(3, Math.max(1, (navigator.hardwareConcurrency ?? 4) - 1)) }, () => {
      const w = new Worker(new URL('./meshWorker.ts', import.meta.url), { type: 'module' })
      w.onmessage = (e) => {
        const { n, buf, nv, nt, edges, error } = e.data
        const job = waiting.get(n)
        waiting.delete(n)
        if (!job) return
        if (error) job.no(new Error(error))
        else job.ok({ positions: new Float32Array(buf, 8, nv * 3), indices: new Uint32Array(buf, 8 + nv * 12, nt * 3), edges })
      }
      return w
    })
  }
  return new Promise((ok, no) => {
    const n = ++serial
    waiting.set(n, { ok, no })
    workers[n % workers.length].postMessage({ n, id, token })
  })
}

export interface Field { data: Float32Array | Uint32Array | Uint16Array | Uint8Array; shape: number[] }

export async function fields(): Promise<Record<string, Field>> {
  const buf = await (await api<Blob>('fields')).arrayBuffer()
  const headLen = new Uint32Array(buf, 0, 1)[0]
  const header: { name: string; dtype: string; shape: number[] }[] = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, headLen)))
  let at = 4 + headLen
  const out: Record<string, Field> = {}
  for (const h of header) {
    const n = h.shape.reduce((a, b) => a * b, 1)
    const Type = h.dtype === 'float32' ? Float32Array : h.dtype === 'uint32' ? Uint32Array : h.dtype === 'uint8' ? Uint8Array : Uint16Array
    out[h.name] = { data: new Type(buf, at, n), shape: h.shape }
    at += Math.ceil((n * Type.BYTES_PER_ELEMENT) / 4) * 4
  }
  return out
}

/** Save a server-generated file: native dialog in the desktop shell, download in a browser. */
export async function saveFile(endpoint: 'save' | 'report' | 'structure-template', filename: string, body: Record<string, unknown> = {}) {
  const native = (window as any).pywebview?.api
  if (native?.save_dialog) {
    const path: string | null = await native.save_dialog(filename)
    if (!path) return null
    return (await api<{ path: string }>(endpoint, { json: { ...body, path } })).path
  }
  const blob = await api<Blob>(endpoint, { json: body })
  const url = URL.createObjectURL(blob)
  const a = Object.assign(document.createElement('a'), { href: url, download: filename })
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
  return filename
}
