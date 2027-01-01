// Fetches a body's display mesh and finds its sharp edges, off the page's main thread. Orbiting and typing never wait for either.
import { BufferAttribute, BufferGeometry, EdgesGeometry } from 'three'

self.onmessage = async (e: MessageEvent<{ n: number; id: string; token: string }>) => {
  const { n, id, token } = e.data
  try {
    const res = await fetch(`/api/mesh/${id}`, { headers: { 'x-token': token } })
    if (!res.ok) throw new Error(`mesh ${id}: ${res.status}`)
    const buf = await res.arrayBuffer()
    const [nv, nt] = new Uint32Array(buf, 0, 2)
    const g = new BufferGeometry()
    g.setAttribute('position', new BufferAttribute(new Float32Array(buf, 8, nv * 3), 3))
    g.setIndex(new BufferAttribute(new Uint32Array(buf, 8 + nv * 12, nt * 3), 1))
    const edges = new EdgesGeometry(g, 30).getAttribute('position').array as Float32Array
    ;(self as unknown as Worker).postMessage({ n, buf, nv, nt, edges }, [buf, edges.buffer])
  } catch (err) {
    ;(self as unknown as Worker).postMessage({ n, error: String(err) })
  }
}
