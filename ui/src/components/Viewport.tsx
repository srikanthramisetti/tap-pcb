import { AdaptiveDpr, Html, OrbitControls, TransformControls } from '@react-three/drei'
import { Canvas, useThree, type ThreeEvent } from '@react-three/fiber'
import { Crosshair, Focus, Scissors } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import * as THREE from 'three'
import { mergeGeometries } from 'three/examples/jsm/utils/BufferGeometryUtils.js'
import { api, bodyMesh } from '../api'
import { gradient, lookup, sample, texture } from '../colormap'
import { useStore, type ViewMode } from '../store'
import { bodyCentre, bodyMatrices, boardPivot } from './geometry'
import { INTEGRATED, perf, recordRender, setGpu, SOFTWARE, startPerf } from '../perf'
import { usePlacement } from '../screens/Fab'
import { caseShort, levelOf, roomText } from '../screens/MaxLoad'
import { cycles } from './ui'

const ROLE_COLORS: Record<string, string> = {
  pcb: '#1f7a5c', component: '#8b93b5', structure: '#4a5276', standoff: '#b59a5a', bolt: '#c9ccd8', thermal_pad: '#8c6fb0', other: '#5d6488',
}

const geometries = new Map<string, THREE.BufferGeometry>()
const edgeCache = new Map<THREE.BufferGeometry, THREE.BufferGeometry>()      // each body's sharp edges, found by the mesh worker
let pending = false

function useGeometries(ids: string[]) {
  const [, setTick] = useState(0)
  const fail = useStore((s) => s.fail)
  useEffect(() => {
    let live = true
    ids.filter((id) => !geometries.has(id)).forEach((id) => {
      bodyMesh(id).then(({ positions, indices, edges }) => {
        const g = new THREE.BufferGeometry()
        g.setAttribute('position', new THREE.BufferAttribute(positions, 3))
        g.setIndex(new THREE.BufferAttribute(indices, 1))
        g.computeBoundingBox()
        const lines = new THREE.BufferGeometry()
        lines.setAttribute('position', new THREE.BufferAttribute(edges, 3))
        edgeCache.set(g, lines)
        geometries.set(id, g)
        // Meshes arrive in a burst; redraw once per burst, not once per body (the merged mesh is rebuilt on each redraw).
        if (live && !pending) { pending = true; setTimeout(() => { pending = false; if (live) setTick((t) => t + 1) }, 150) }
      }, fail)
    })
    return () => { live = false }
  }, [ids.join(), fail])
}

function useClipPlanes() {
  const clip = useStore((s) => s.clip)
  const bodies = useStore((s) => s.project?.bodies)
  return useMemo(() => {
    if (!clip.on || !bodies?.length) return []
    const lo = Math.min(...bodies.map((b) => b.bbox[0][clip.axis])) - 60
    const hi = Math.max(...bodies.map((b) => b.bbox[1][clip.axis])) + 60
    return [new THREE.Plane(new THREE.Vector3().setComponent(clip.axis, -1), lo + (hi - lo) * clip.pos)]
  }, [clip, bodies])
}

function Solid({ id, role, matrix, ghost, onPick }: { id: string; role: string; matrix?: THREE.Matrix4; ghost?: boolean; onPick?: (e: ThreeEvent<MouseEvent>) => void }) {
  const selected = useStore((s) => s.selected === id)
  const planes = useClipPlanes()
  const geo = geometries.get(id)
  const edges = geo ? edgeCache.get(geo)! : null
  if (!geo) return null
  // Structure is drawn see-through so the board inside stays visible.
  const opacity = ghost ? 0.08 : role === 'structure' && !selected ? 0.22 : 1
  return (
    <group matrixAutoUpdate={false} matrix={matrix ?? new THREE.Matrix4()}>
      <mesh geometry={geo} onClick={onPick}>
        <meshStandardMaterial color={selected ? '#00f0ff' : ROLE_COLORS[role] ?? '#5d6488'} transparent={opacity < 1} opacity={opacity}
          depthWrite={opacity === 1} side={opacity < 1 ? THREE.FrontSide : THREE.DoubleSide} flatShading metalness={0.25} roughness={0.65} clippingPlanes={planes}
          polygonOffset={selected} polygonOffsetFactor={-2} polygonOffsetUnits={-2} />
      </mesh>
      <lineSegments geometry={edges!}>
        <lineBasicMaterial color={selected ? '#ffffff' : '#0a0a12'} transparent opacity={ghost ? 0.15 : 0.55} clippingPlanes={planes} />
      </lineSegments>
    </group>
  )
}

/** Every opaque body in one mesh and one line set: two draw calls however many parts the board has.
 *  Rebuilt only when the set of bodies, their placement or their roles change, never while orbiting. The selected body
 *  is drawn again on top by <Solid>, so selecting does not rebuild anything. */
function MergedBodies({ bodies, matrices, onPick, outline, tint, fade }: { bodies: { id: string; role?: string }[]; matrices: Record<string, THREE.Matrix4>; onPick?: (id: string, e: ThreeEvent<MouseEvent>) => void; outline?: boolean; tint?: string; fade?: number }) {
  const planes = useClipPlanes()
  const key = bodies.map((b) => b.id + (b.role ?? '') + matrices[b.id].elements.join(',')).join('|') + geometries.size + (outline ? 'o' : '')
  const built = useMemo(() => {
    const solids: THREE.BufferGeometry[] = [], lines: THREE.BufferGeometry[] = [], ranges: { id: string; end: number }[] = []
    let triangles = 0
    for (const b of bodies) {
      const g = geometries.get(b.id)
      if (!g) continue
      const m = matrices[b.id]
      const s = g.clone().applyMatrix4(m)
      if (!outline) {      // an outline body is only edges (drawn) and a hidden pick surface: no colours needed
        const color = new THREE.Color(ROLE_COLORS[b.role ?? 'other'] ?? '#5d6488')
        const n = s.getAttribute('position').count
        const rgb = new Float32Array(n * 3)
        for (let i = 0; i < n; i++) { rgb[i * 3] = color.r; rgb[i * 3 + 1] = color.g; rgb[i * 3 + 2] = color.b }
        s.setAttribute('color', new THREE.BufferAttribute(rgb, 3))
      }
      solids.push(s)
      triangles += s.getIndex()!.count / 3
      ranges.push({ id: b.id, end: triangles })
      lines.push(edgeCache.get(g)!.clone().applyMatrix4(m))     // edges were found in a worker when the mesh arrived
    }
    if (!solids.length) return null
    const out = { solid: mergeGeometries(solids, false)!, edges: mergeGeometries(lines, false)!, ranges }
    solids.forEach((g) => g.dispose()); lines.forEach((g) => g.dispose())
    return out
  }, [key])
  useEffect(() => () => { built?.solid.dispose(); built?.edges.dispose() }, [built])
  if (!built) return null
  const pick = (e: ThreeEvent<MouseEvent>) => {
    const face = e.faceIndex ?? 0
    let lo = 0, hi = built.ranges.length - 1
    while (lo < hi) { const mid = (lo + hi) >> 1; if (built.ranges[mid].end > face) hi = mid; else lo = mid + 1 }
    onPick?.(built.ranges[lo].id, e)
  }
  return (
    <group>
      <mesh geometry={built.solid} onClick={onPick ? pick : undefined}>
        {outline
          ? <meshBasicMaterial colorWrite={false} depthWrite={false} side={THREE.DoubleSide} />     // clickable, never drawn: no sorted transparent surfaces
          : <meshStandardMaterial vertexColors side={THREE.DoubleSide} flatShading metalness={0.25} roughness={0.65} clippingPlanes={planes} />}
      </mesh>
      <lineSegments geometry={built.edges}>
        <lineBasicMaterial color={tint ?? (outline ? '#7480b0' : '#0a0a12')} transparent opacity={fade ?? (outline ? 0.7 : 0.55)} clippingPlanes={planes} />
      </lineSegments>
    </group>
  )
}

/** On the Simulate step: the two planes that bound the scope, across the rocket's axis. Payload and custom planes can be dragged
 *  along the axis; the document changes on release, so Ctrl+Z undoes a drag. */
function ScopePlanes({ plan, kind }: { plan: any; kind: string }) {
  const bodies = useStore((s) => s.project!.bodies)
  const { edit } = useStore.getState()
  const invalidate = useThree((s) => s.invalidate)
  const lo = useMemo(() => new THREE.Object3D(), [])
  const hi = useMemo(() => new THREE.Object3D(), [])
  const k = plan.axis as 0 | 1 | 2
  const box = useMemo(() => {
    const b = new THREE.Box3()
    bodies.forEach((x) => x.bbox.forEach((p) => b.expandByPoint(new THREE.Vector3(...(p as [number, number, number])))))
    return b
  }, [bodies])
  const centre = box.getCenter(new THREE.Vector3())
  const size = box.getSize(new THREE.Vector3())
  const across = [0, 1, 2].filter((a) => a !== k).map((a) => size.getComponent(a) * 1.15)
  const rotation: [number, number, number] = k === 0 ? [0, Math.PI / 2, 0] : k === 1 ? [Math.PI / 2, 0, 0] : [0, 0, 0]
  useEffect(() => {
    for (const [o, v] of [[lo, plan.lo], [hi, plan.hi]] as const) { o.position.copy(centre); o.position.setComponent(k, v) }
    invalidate()
  }, [plan.lo, plan.hi, k, centre.x, centre.y, centre.z])
  const drag = kind === 'payload' || kind === 'custom'
  const release = () => {
    const a = Math.round(lo.position.getComponent(k) * 10) / 10, b = Math.round(hi.position.getComponent(k) * 10) / 10
    edit((p) => { p.scope = { ...p.scope, [kind === 'payload' ? 'payload' : 'planes']: [Math.min(a, b), Math.max(a, b)] } })
  }
  return (
    <>
      {[lo, hi].map((o, i) => (
        <primitive key={i} object={o}>
          <mesh rotation={rotation}><planeGeometry args={[across[0], across[1]]} /><meshBasicMaterial color="#00f0ff" transparent opacity={0.12} side={THREE.DoubleSide} depthWrite={false} /></mesh>
        </primitive>
      ))}
      {drag && [lo, hi].map((o, i) => <TransformControls key={i} object={o} mode="translate" showX={k === 0} showY={k === 1} showZ={k === 2} size={0.7} onMouseUp={release} />)}
    </>
  )
}

function ModelScene() {
  const project = useStore((s) => s.project)!
  const step = useStore((s) => s.step)
  const selected = useStore((s) => s.selected)
  const gizmo = useStore((s) => s.gizmo)
  const invalidate = useThree((s) => s.invalidate)
  const { set, edit } = useStore.getState()
  useGeometries(project.bodies.map((b) => b.id))
  const matrices = bodyMatrices(project)
  const pivot = boardPivot(project.bodies)
  const placing = step === 4 && project.bodies.length > 0
  const single = placing && gizmo.target === 'body' && selected ? project.bodies.find((b) => b.id === selected) : null
  const board = project.placement.board
  const proxy = useMemo(() => new THREE.Object3D(), [])
  const [ready, setReady] = useState(false)

  // The gizmo drives a proxy object placed at the pivot; the document is updated on release.
  const own = single ? project.placement.bodies?.[single.id] : null
  useEffect(() => {
    if (!placing) return
    if (single) {
      proxy.position.copy(bodyCentre(single).applyMatrix4(matrices[single.id]))
      proxy.rotation.set(0, 0, 0)
      proxy.userData = { base: proxy.position.clone() }
    } else {
      proxy.position.set(pivot.x + board.t[0], pivot.y + board.t[1], pivot.z + board.t[2])
      proxy.rotation.set(...(board.r.map(THREE.MathUtils.degToRad) as [number, number, number]), 'ZYX')
    }
    setReady(true)
    invalidate()
  }, [placing, single?.id, JSON.stringify(board), JSON.stringify(own)])

  const release = () => {
    const round = (v: number) => Math.round(v * 100) / 100
    const e = new THREE.Euler().setFromQuaternion(proxy.quaternion, 'ZYX')
    const r = [e.x, e.y, e.z].map((v) => round(THREE.MathUtils.radToDeg(v)))
    edit((p) => {
      if (single) {
        const prev = p.placement.bodies[single.id] ?? { t: [0, 0, 0], r: [0, 0, 0] }
        const move = proxy.position.clone().sub(proxy.userData.base)
        p.placement.bodies[single.id] = { t: prev.t.map((v, i) => round(v + move.getComponent(i))), r: prev.r.map((v, i) => round(v + r[i])) }
      } else {
        p.placement.board = { t: [0, 1, 2].map((i) => round(proxy.position.getComponent(i) - pivot.getComponent(i))), r }
      }
    })
  }

  const pcb = project.bodies.find((b) => b.role === 'pcb')
  const plan = useStore((s) => s.estimate?.plan)
  const scoping = step === 6 && !!plan?.frame
  const inScope = new Set<string>(scoping ? plan.included : project.bodies.map((b) => b.id))
  const frame = project.bodies.filter((b) => b.role === 'structure')
  const overlay = useStore((s) => (s.step === 0 && s.project?.fab?.layers.some((l: any) => l.file === s.overlay) ? s.overlay : null))
  const pickFrame = (id: string, e: ThreeEvent<MouseEvent>) => { if (e.intersections.length > 1 && selected !== id) return; e.stopPropagation(); set({ selected: id }) }
  return (
    <group>
      {overlay && <LayerOverlay file={overlay} />}
      <MergedBodies key={overlay ? 'lines' : 'solid'} outline={!!overlay} tint={overlay ? '#ffffff' : undefined} bodies={project.bodies.filter((b) => b.role !== 'structure')} matrices={matrices}
        onPick={(id, e) => { e.stopPropagation(); set({ selected: id }) }} />
      {/* The airframe is one outline: a single line draw, and clicks pass through it to whatever is behind. On the Simulate step the
          parts in scope are drawn bright and the rest faint. */}
      <MergedBodies outline bodies={frame.filter((b) => inScope.has(b.id))} matrices={matrices} tint={scoping ? '#00f0ff' : undefined} fade={scoping ? 0.8 : undefined} onPick={pickFrame} />
      {scoping && <MergedBodies outline bodies={frame.filter((b) => !inScope.has(b.id))} matrices={matrices} tint="#3a4060" fade={0.25} onPick={pickFrame} />}
      {scoping && plan.kind !== 'whole' && <ScopePlanes plan={plan} kind={plan.kind} />}
      {selected && project.bodies.find((b) => b.id === selected) && <Solid key={'sel' + selected} id={selected} role={project.bodies.find((b) => b.id === selected)!.role ?? 'other'} matrix={matrices[selected]} />}
      {placing && <primitive object={proxy} />}
      {placing && ready && <TransformControls object={proxy} mode={gizmo.mode} onMouseUp={release} size={0.8} />}
      {step === 4 && project.connections.map((c, i) => {
        const pos = new THREE.Vector3(...(c.pos as [number, number, number]))
        if (pcb) pos.applyMatrix4(matrices[pcb.id])
        return (
          <mesh key={i} position={pos}>
            <sphereGeometry args={[(c.washer_od_mm ?? 6) / 2, 12, 8]} />
            <meshBasicMaterial color="#00f0ff" wireframe />
          </mesh>
        )
      })}
    </group>
  )
}

type Where = { corners: number[][]; ex: number[]; ey: number[]; w_mm: number; h_mm: number }

/** A picture lying on the board: its top left corner is the Gerber corner (x min, y max) at depth `at`, `lift` mm out of that face. */
function BoardPicture({ where, at, lift, map, over, opacity = 1 }: { where: Where; at: number; lift: number; map: THREE.Texture; over?: boolean; opacity?: number }) {
  const matrix = useMemo(() => {
    const x = new THREE.Vector3(...(where.ex as [number, number, number])), y = new THREE.Vector3(...(where.ey as [number, number, number])), z = x.clone().cross(y)
    const o = new THREE.Vector3(...(where.corners[at] as [number, number, number])).addScaledVector(x, where.w_mm / 2).addScaledVector(y, -where.h_mm / 2).addScaledVector(z, lift)
    return new THREE.Matrix4().makeBasis(x, y, z).setPosition(o)
  }, [where, at, lift])
  const planes = useClipPlanes()
  return (
    <mesh matrixAutoUpdate={false} matrix={matrix} renderOrder={over ? 1 : 0}>
      <planeGeometry args={[where.w_mm, where.h_mm]} />
      <meshBasicMaterial map={map} side={THREE.DoubleSide} transparent opacity={opacity} alphaTest={0.02} depthTest={!over} depthWrite={!over} toneMapped={false} clippingPlanes={planes} />
    </mesh>
  )
}

/** On the Fab data step: one fabrication layer over the model. The parts are outlines, so pads can be compared with them. */
function LayerOverlay({ file }: { file: string }) {
  const at = usePlacement()
  const invalidate = useThree((s) => s.invalidate)
  const side = useStore((s) => s.project?.fab?.layers.find((l: any) => l.file === file)?.side)
  const [map, setMap] = useState<THREE.Texture | null>(null)
  useEffect(() => {
    let url = '', live = true
    api<Blob>(`fab/render?files=${encodeURIComponent(file)}`).then((b) => {
      url = URL.createObjectURL(b)
      new THREE.TextureLoader().load(url, (t) => { t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 8; if (live) { setMap(t); invalidate() } })
    }, useStore.getState().fail)
    return () => { live = false; if (url) URL.revokeObjectURL(url) }
  }, [file])
  useEffect(() => () => map?.dispose(), [map])
  useEffect(() => invalidate(), [at])
  if (!map || !at) return null
  const under = side === 'bottom'
  return <BoardPicture where={at} at={under ? 1 : 0} lift={under ? -0.1 : 0.1} map={map} over />
}

/** Picture of one copper layer's temperature (°C to colour), or of its copper. Rows go from the top of the board down. */
function useLayerTexture(layer: number, what: 'copper' | string, lo: number, hi: number) {
  const fields = useStore((s) => s.fields)
  const map = useMemo(() => {
    const f = fields?.[`layer_${what}`]
    if (!f || layer < 0 || layer >= f.shape[0]) return null
    const [, h, w] = f.shape
    const px = new Uint8Array(w * h * 4), from = f.data.subarray(layer * w * h, (layer + 1) * w * h), lut = lookup('inferno')
    for (let r = 0; r < h; r++) for (let c = 0; c < w; c++) {
      const v = from[r * w + c], to = ((h - 1 - r) * w + c) * 4
      if (what === 'copper') { const g = 26 + (v / 255) * 104; px[to] = g * 1.25; px[to + 1] = g * 0.8; px[to + 2] = g * 0.45; px[to + 3] = 255 }
      else if (Number.isFinite(v)) { const k = Math.min(255, Math.max(0, Math.round(((v - lo) / (hi - lo)) * 255))) * 4; px[to] = lut[k]; px[to + 1] = lut[k + 1]; px[to + 2] = lut[k + 2]; px[to + 3] = 255 }
    }
    const t = new THREE.DataTexture(px, w, h)
    t.colorSpace = THREE.SRGBColorSpace
    t.magFilter = THREE.NearestFilter
    t.minFilter = THREE.LinearFilter
    t.needsUpdate = true
    return t
  }, [fields, layer, what, lo, hi])
  useEffect(() => () => map?.dispose(), [map])
  return map
}

/** Heat flow arrows of one copper layer, from the solved flux: direction and length are the mean of the cells in one square of the board. */
export function arrowScale(fields: any, layer: number) {
  const q = fields?.arrow_q
  if (!q) return 0
  const n = q.shape[1], size: number[] = []
  for (let i = 0; i < n; i++) size.push(Math.hypot(q.data[(layer * n + i) * 2], q.data[(layer * n + i) * 2 + 1]))
  return size.sort((a, b) => a - b)[Math.floor(n * 0.98)] || 0
}

function FlowArrows({ where, layer }: { where: any; layer: number }) {
  const fields = useStore((s) => s.fields)
  const geometry = useMemo(() => {
    const g = new THREE.BufferGeometry()
    if (!fields?.arrow_q) return g
    const n = fields.arrow_q.shape[1], q = fields.arrow_q.data, xy = fields.arrow_xy.data, most = arrowScale(fields, layer), pos: number[] = []
    const x = new THREE.Vector3(...(where.ex as [number, number, number])), y = new THREE.Vector3(...(where.ey as [number, number, number])), z = x.clone().cross(y)
    const top = layer < where.corners.length / 2
    const o = new THREE.Vector3(...(where.corners[layer] as [number, number, number])).addScaledVector(z, top ? 0.15 : -0.15)
    const put = (u: number, v: number) => { const p = o.clone().addScaledVector(x, u - where.x0).addScaledVector(y, v - where.y1); pos.push(p.x, p.y, p.z) }
    for (let i = 0; i < n; i++) {
      const qx = q[(layer * n + i) * 2], qy = q[(layer * n + i) * 2 + 1], size = Math.hypot(qx, qy)
      if (size < most * 0.02) continue
      const len = where.step_mm * 1.7 * Math.min(size / most, 1), a = qx / size, b = qy / size, wide = Math.max(len * 0.28, where.step_mm * 0.08)
      const [cx, cy] = [xy[i * 2], xy[i * 2 + 1]], [hx, hy] = [cx + a * len / 2, cy + b * len / 2], [tx, ty] = [cx - a * len / 2, cy - b * len / 2]
      const [nx, ny] = [hx - a * wide * 1.4, hy - b * wide * 1.4], s = wide * 0.3
      put(hx, hy); put(nx - b * wide, ny + a * wide); put(nx + b * wide, ny - a * wide)
      put(tx - b * s, ty + a * s); put(tx + b * s, ty - a * s); put(nx + b * s, ny - a * s)
      put(tx - b * s, ty + a * s); put(nx + b * s, ny - a * s); put(nx - b * s, ny + a * s)
    }
    g.setAttribute('position', new THREE.BufferAttribute(new Float32Array(pos), 3))
    return g
  }, [fields, where, layer])
  useEffect(() => () => geometry.dispose(), [geometry])
  return <mesh geometry={geometry} renderOrder={2}><meshBasicMaterial color="#00f0ff" side={THREE.DoubleSide} depthTest={false} transparent toneMapped={false} /></mesh>
}

/** Scalar field on the simulated surface: the value goes into uv.x, the colormap texture colours it on the GPU. */
function useResultMesh() {
  const fields = useStore((s) => s.fields)
  // The mesh numbers the bodies it simulated: with a reduced scope that is not the project's list, so read the run's own.
  const bodies = useStore((s) => s.results?.bodies ?? s.project?.bodies)
  return useMemo(() => {
    if (!fields?.positions || !bodies) return null
    const position = new THREE.BufferAttribute(fields.positions.data as Float32Array, 3)
    const uv = new THREE.BufferAttribute(new Float32Array(fields.positions.shape[0] * 2), 2)
    const index = fields.indices.data as Uint32Array
    const vertexBody = fields.vertex_body.data as Uint16Array
    const part = (outer: boolean) => {
      const keep: number[] = []
      for (let t = 0; t < index.length; t += 3) if ((bodies[vertexBody[index[t]]]?.role === 'structure') === outer) keep.push(index[t], index[t + 1], index[t + 2])
      const g = new THREE.BufferGeometry()
      g.setAttribute('position', position)
      g.setAttribute('uv', uv)
      g.setIndex(new THREE.BufferAttribute(new Uint32Array(keep), 1))
      return { geometry: g, edges: new THREE.EdgesGeometry(g, 30) }
    }
    return { uv, board: part(false), structure: part(true) }
  }, [fields, bodies])
}

export function frameValues() {
  const { fields, series, frame } = useStore.getState()
  if (!fields?.positions) return null
  const n = fields.positions.shape[0]
  const f = fields[series] ?? fields.peak
  if (f.shape.length === 1) return f.data as Float32Array
  const i = Math.min(Math.floor(frame), f.shape[0] - 1)
  const j = Math.min(i + 1, f.shape[0] - 1)
  const a = frame - Math.floor(frame)
  const out = new Float32Array(n)
  for (let v = 0; v < n; v++) out[v] = f.data[i * n + v] * (1 - a) + f.data[j * n + v] * a
  return out
}

/** Fixed range over the whole series so colours do not rescale while playing. */
export function useRange(): [number, number] {
  const fields = useStore((s) => s.fields)
  const series = useStore((s) => s.series)
  return useMemo(() => {
    const d = fields?.[series]?.data ?? fields?.peak?.data
    if (!d) return [0, 1]
    let lo = Infinity, hi = -Infinity
    for (const from of [d, fields?.[`layer_${series}`]?.data ?? []]) for (const v of from) { if (v < lo) lo = v; if (v > hi) hi = v }
    return [lo, Math.max(hi, lo + 1)]
  }, [fields, series])
}

function ThermalScene() {
  const mesh = useResultMesh()
  const frame = useStore((s) => s.frame)
  const series = useStore((s) => s.series)
  const probes = useStore((s) => s.probes)
  const results = useStore((s) => s.results)
  const structure = useStore((s) => s.structure)
  const invalidate = useThree((s) => s.invalidate)
  const [lo, hi] = useRange()
  const planes = useClipPlanes()
  const layer = useStore((s) => s.layer)
  const where = results?.board_view
  const last = (where?.names.length ?? 1) - 1
  const still = series === 'steady' || series === 'peak' ? series : ''        // the layers are kept for these two, not for every moment of a transient
  const one = layer >= 0 && !!still && !!where
  const front = useLayerTexture(one ? layer : 0, still, lo, hi)
  const rear = useLayerTexture(one ? -1 : last, still, lo, hi)
  const values = useMemo(() => frameValues(), [frame, series, mesh])
  useEffect(() => {
    if (!mesh || !values) return
    for (let v = 0; v < values.length; v++) mesh.uv.setX(v, (values[v] - lo) / (hi - lo))
    mesh.uv.needsUpdate = true
    invalidate()
  }, [mesh, values, lo, hi])
  useEffect(() => invalidate(), [front, rear])
  if (!mesh) return null

  const probe = (e: ThreeEvent<MouseEvent>) => {
    if (e.delta > 4 || !e.face) return
    e.stopPropagation()
    const p = mesh.board.geometry.getAttribute('position')
    const near = [e.face.a, e.face.b, e.face.c]
      .map((i) => [i, new THREE.Vector3().fromBufferAttribute(p, i).distanceTo(e.point)])
      .sort((a, b) => a[1] - b[1])[0][0]
    useStore.setState((s) => ({ probes: [...s.probes.slice(-7), { pos: e.point.toArray(), vertex: near }] }))
  }

  return (
    <group>
      {([['board', 1], ['structure', structure === 'solid' ? 1 : 0.16]] as const).map(([part, opacity]) => (part === 'structure' && structure === 'hidden' ? null : (
        <group key={part + structure}>
          <mesh geometry={mesh[part].geometry} visible={!(one && part === 'board')} onClick={part === 'board' || structure === 'solid' ? probe : undefined}>
            <meshBasicMaterial map={texture('inferno')} side={THREE.DoubleSide} toneMapped={false} clippingPlanes={planes} transparent={opacity < 1} opacity={opacity} depthWrite={opacity === 1} />
          </mesh>
          <lineSegments geometry={mesh[part].edges}>
            <lineBasicMaterial color="#e4e8f5" transparent opacity={0.2} clippingPlanes={planes} />
          </lineSegments>
        </group>
      )))}
      {/* The board faces are drawn from the solved copper cells, finer than the surface mesh of the 3D model. */}
      {where && front && <BoardPicture where={where} at={one ? layer : 0} lift={one ? 0 : 0.03} map={front} over={one} />}
      {where && rear && !one && <BoardPicture where={where} at={last} lift={-0.03} map={rear} />}
      {results?.components.map((c: any) => (
        <Html key={c.id ?? c.name} position={c.pos_mm} zIndexRange={[20, 0]}>
          <div className="num bg-bg/90 border-line text-cap pointer-events-none -translate-y-full border px-1.5 whitespace-nowrap"
            style={{ borderLeft: `2px solid ${{ critical: '#ff2a6d', caution: '#ffb000', info: '#8a93b8', ok: '#7dff5a' }[levelOf(c)]}` }}>
            {c.shuts_down ? `${c.name} would shut down` : <>{c.name} junction {c.tj.toFixed(0)} °C{c.margin != null && <span className="text-muted"> {roomText(c)}</span>}</>}
          </div>
        </Html>
      ))}
      {probes.map((p, i) => (
        <group key={i} position={p.pos}>
          <mesh><sphereGeometry args={[0.6, 8, 8]} /><meshBasicMaterial color="#00f0ff" /></mesh>
          <Html zIndexRange={[25, 0]}><div className="num bg-bg border-cyan text-dense pointer-events-none translate-x-2 border px-1 whitespace-nowrap">P{i + 1} {values?.[p.vertex]?.toFixed(1)} °C</div></Html>
        </group>
      ))}
    </group>
  )
}

export function lifeRange(joints: any[]): [number, number] {
  const v = joints.map((j) => Math.log10(Math.min(j.cycles, 1e9)))
  const lo = Math.min(...v)
  return [lo, Math.max(Math.max(...v), lo + 1)]
}

function SolderScene() {
  const project = useStore((s) => s.project)!
  const joints: any[] = useStore((s) => s.results?.joints) ?? []
  useGeometries(project.bodies.map((b) => b.id))
  const matrices = bodyMatrices(project)
  const [lo, hi] = joints.length ? lifeRange(joints) : [0, 1]
  return (
    <group>
      <MergedBodies bodies={project.bodies.filter((b) => b.role === 'pcb')} matrices={matrices} />
      <MergedBodies outline bodies={project.bodies.filter((b) => b.role !== 'pcb')} matrices={matrices} />
      {joints.map((j, i) => (
        <mesh key={i} position={j.pos_mm}>
          <sphereGeometry args={[i < 3 ? 0.9 : 0.55, 12, 10]} />
          <meshBasicMaterial color={sample('cividis', (Math.log10(Math.min(j.cycles, 1e9)) - lo) / (hi - lo))} toneMapped={false} />
          {i === 0 && <Html zIndexRange={[20, 0]}><div className="num bg-bg/90 border-line text-cap pointer-events-none translate-x-2 border px-1 whitespace-nowrap">weakest: {j.component} joint {j.joint}, {cycles(j.cycles)} cycles</div></Html>}
        </mesh>
      ))}
    </group>
  )
}

/** Heat flow through one copper layer, as solved: the copper in brown, the arrows on it. The parts are outlines. */
function FlowScene() {
  const project = useStore((s) => s.project)!
  const where = useStore((s) => s.results?.board_view)
  const layer = Math.max(useStore((s) => s.layer), 0)
  const invalidate = useThree((s) => s.invalidate)
  useGeometries(project.bodies.map((b) => b.id))
  const matrices = bodyMatrices(project)
  const map = useLayerTexture(layer, 'copper', 0, 1)
  useEffect(() => invalidate(), [map, layer])
  return (
    <group>
      <MergedBodies outline bodies={project.bodies.filter((b) => b.role !== 'pcb')} matrices={matrices} />
      {where && map && <BoardPicture where={where} at={layer} lift={0} map={map} over />}
      {where && <FlowArrows where={where} layer={layer} />}
    </group>
  )
}

/** Times every render and reads which GPU the browser gave us. */
function PerfProbe() {
  const gl = useThree((s) => s.gl)
  const [, bump] = useState(0)
  useEffect(() => {
    startPerf()
    setGpu(gl.getContext())
    bump(1)
    const render = gl.render.bind(gl)
    gl.render = (scene, camera) => {
      const t = performance.now()
      render(scene, camera)
      recordRender(performance.now() - t, gl.info)
    }
    return () => { gl.render = render }
  }, [gl])
  return null
}

/** Keeps the 3D view alive across minimise and restore: a lost WebGL context is restored (three re-uploads from the
 *  geometries already held in memory) and the first frame after the window shows again is drawn at once. Nothing is reloaded. */
function ContextGuard() {
  const { gl, invalidate } = useThree()
  useEffect(() => {
    const canvas = gl.domElement
    const lost = (e: Event) => e.preventDefault()
    const shown = () => { if (!document.hidden) invalidate() }
    canvas.addEventListener('webglcontextlost', lost)
    canvas.addEventListener('webglcontextrestored', shown)
    document.addEventListener('visibilitychange', shown)
    return () => { canvas.removeEventListener('webglcontextlost', lost); canvas.removeEventListener('webglcontextrestored', shown); document.removeEventListener('visibilitychange', shown) }
  }, [gl, invalidate])
  return null
}

/** Frames everything when the set of bodies changes or on request, and exposes a screenshot for the report. */
function CameraRig({ fit }: { fit: number }) {
  const bodies = useStore((s) => s.project?.bodies)
  const { camera, gl, scene, invalidate } = useThree()
  const controls = useThree((s) => s.controls) as any
  useEffect(() => {
    if (!bodies?.length || !controls) return
    // Frame the board assembly and its surroundings; a long airframe should not shrink the board to a dot.
    const box = new THREE.Box3()
    bodies.forEach((b) => b.bbox.forEach((p) => box.expandByPoint(new THREE.Vector3(...(p as [number, number, number])))))
    const sphere = box.getBoundingSphere(new THREE.Sphere())
    const dist = sphere.radius / Math.sin(THREE.MathUtils.degToRad((camera as THREE.PerspectiveCamera).fov / 2))
    camera.position.copy(sphere.center).add(new THREE.Vector3(0.45, 0.8, 0.6).normalize().multiplyScalar(dist * 0.92))
    camera.near = dist / 100
    camera.far = dist * 20
    camera.updateProjectionMatrix()
    controls.target.copy(sphere.center)
    controls.update()
    invalidate()
  }, [bodies?.map((b) => b.id).join(), controls, fit])
  useEffect(() => {
    ;(window as any).pcbsimSnapshot = () => { gl.render(scene, camera); return gl.domElement.toDataURL('image/png') }
  }, [gl, scene, camera])
  return null
}

function ColorBar() {
  const series = useStore((s) => s.series)
  const view = useStore((s) => s.view)
  const results = useStore((s) => s.results)
  const [lo, hi] = useRange()
  const layer = useStore((s) => s.layer)
  const still = useStore((s) => s.series === 'steady' || s.series === 'peak')
  const fields = useStore((s) => s.fields)
  const most = useMemo(() => arrowScale(fields, Math.max(layer, 0)) / 1000, [fields, layer])
  if (view === 'thermal' && results) {
    return (
      <div className="bg-panel/90 border-line absolute bottom-3 left-8 w-64 border p-2">
        <div className="cap mb-1">Temperature [°C]{results.board_view && layer >= 0 && still ? `, ${results.board_view.names[layer]}` : ''}</div>
        <div className="text-cap mb-1 normal-case">{results.loads ? caseShort(results) : series === 'peak' ? 'highest of all cases' : series === 'steady' ? 'steady state' : series}{results.components.some((c: any) => c.shuts_down) && <span className="text-magenta"> · with every part kept running</span>}</div>
        <div className="h-3" style={{ background: gradient('inferno') }} />
        <div className="num text-dense flex justify-between">{[0, 0.25, 0.5, 0.75, 1].map((f) => <span key={f}>{(lo + (hi - lo) * f).toFixed(0)}</span>)}</div>
      </div>
    )
  }
  if (view === 'solder' && results?.joints.length) {
    const [a, b] = lifeRange(results.joints)
    return (
      <div className="bg-panel/90 border-line absolute bottom-3 left-8 w-64 border p-2">
        <div className="cap mb-1">Mean cycles to failure (log)</div>
        <div className="h-3" style={{ background: gradient('cividis') }} />
        <div className="num text-dense flex justify-between"><span>{cycles(10 ** a)} weakest</span><span>{cycles(10 ** b)}</span></div>
      </div>
    )
  }
  if (view === 'flow' && results) {
    return (
      <div className="bg-panel/90 border-line text-dense absolute bottom-3 left-8 w-80 border p-2">
        <div className="cap mb-1">Heat flow in {results.board_view?.names[Math.max(layer, 0)] ?? 'the copper'}, steady state</div>
        <p className="mt-0 mb-1">Arrows: solved heat flux through the Gerber copper. The longest stand for {most.toPrecision(2)} W per mm of width or more.</p>
        <div className="cap mb-1">Largest heat flows between parts</div>
        {results.flows.slice(0, 7).map((f: any, i: number) => (
          <div key={i} className="flex justify-between gap-2"><span className="text-muted truncate">{f.from_} → {f.to}</span><span className="num">{f.watts.toFixed(2)} W</span></div>
        ))}
      </div>
    )
  }
  return null
}

/** A visible warning when the 3D view is not on a hardware discrete GPU. */
function GpuWarning() {
  const nvidia = useStore((s) => s.boot?.gpu?.available)
  const [name, setName] = useState('')
  useEffect(() => { const id = setInterval(() => setName(perf.gpu), 500); return () => clearInterval(id) }, [])
  if (!name) return null
  const soft = SOFTWARE.test(name)
  const slow = soft || (nvidia && INTEGRATED.test(name) && !/nvidia|geforce|rtx|gtx/i.test(name))
  if (!slow) return null
  return (
    <div className="border-amber bg-panel/95 text-dense absolute right-8 bottom-3 max-w-sm border p-2" role="alert" data-testid="gpu-warning">
      <b className="text-amber">3D view is on {soft ? 'software rendering' : 'the integrated GPU'}:</b> {name}.
      {nvidia ? ' Your NVIDIA GPU is not being used for the 3D view, so orbiting will be slow. ' : ' Orbiting will be slow. '}
      Windows Settings → System → Display → Graphics → add this app → Options → High performance. See the user guide.
    </div>
  )
}

const MODES: [ViewMode, string][] = [['model', 'Model'], ['thermal', 'Temperature'], ['solder', 'Solder'], ['flow', 'Heat flow']]

export default function Viewport() {
  const project = useStore((s) => s.project)
  const view = useStore((s) => s.view)
  const step = useStore((s) => s.step)
  const results = useStore((s) => s.results)
  const clip = useStore((s) => s.clip)
  const probes = useStore((s) => s.probes)
  const busy = useStore((s) => !!s.job)
  const alone = useStore((s) => s.project?.mode === 'board')
  const set = useStore((s) => s.set)
  const structure = useStore((s) => s.structure)
  const layer = useStore((s) => s.layer)
  const [fit, setFit] = useState(0)
  const mode: ViewMode = !results || step === 0 || step === 4 || (step === 6 && !busy) ? 'model' : view
  return (
    <div className="viewport-grid bg-bg relative h-full min-h-0 min-w-0 overflow-hidden" data-testid="viewport">
      <Canvas camera={{ fov: 35, position: [200, 160, 220] }} dpr={[1, 1.5]} gl={{ antialias: true, alpha: true, localClippingEnabled: true, powerPreference: 'high-performance' }}
        frameloop="demand" onPointerMissed={() => set({ selected: null })}>
        <ambientLight intensity={1.1} />
        <directionalLight position={[1, 2, 1.5]} intensity={1.8} />
        <directionalLight position={[-2, -1, -1]} intensity={0.5} color="#7aa7ff" />
        {project && (mode === 'thermal' ? <ThermalScene /> : mode === 'solder' ? <SolderScene /> : mode === 'flow' ? <FlowScene /> : <ModelScene />)}
        <OrbitControls makeDefault regress />
        <CameraRig fit={fit} />
        <PerfProbe />
        <ContextGuard />
        <AdaptiveDpr pixelated />
      </Canvas>
      <GpuWarning />
      <span className="bracket top-2 left-2 border-t border-l" />
      <span className="bracket top-2 right-2 border-t border-r" />
      <span className="bracket right-2 bottom-2 border-r border-b" />
      <span className="bracket bottom-2 left-2 border-b border-l" />
      {results && <div key={results.performance.total_seconds} className="scanline" />}
      <div className="pointer-events-none absolute top-3 right-8 left-8 flex flex-wrap gap-1 *:pointer-events-auto">
      <div className="flex gap-1">
        {results && MODES.filter(([id]) => !alone || id !== 'solder').map(([id, label]) => (
          <button key={id} className={`btn ${mode === id ? 'btn-on' : ''}`} aria-pressed={mode === id}
            onClick={() => set({ view: id, step: step === 0 || step === 4 || step === 6 ? 7 : step })}>{label}</button>
        ))}
      </div>
      <div className="ml-auto flex items-center gap-1">
        {clip.on && <>
          <select aria-label="Clip axis" className="!w-14" value={clip.axis} onChange={(e) => set({ clip: { ...clip, axis: Number(e.target.value) as 0 | 1 | 2 } })}>
            <option value={0}>X</option><option value={1}>Y</option><option value={2}>Z</option>
          </select>
          <input type="range" aria-label="Clip position" min={0} max={1} step={0.01} value={clip.pos} className="!w-32" onChange={(e) => set({ clip: { ...clip, pos: Number(e.target.value) } })} />
        </>}
        <button className={`btn ${clip.on ? 'btn-on' : ''}`} onClick={() => set({ clip: { ...clip, on: !clip.on } })} title="Cross-section clipping plane"><Scissors size={13} />Section</button>
        {(mode === 'thermal' || mode === 'flow') && results?.board_view && (
          <select aria-label="Copper layer" title="Which copper layer is shown" className="!w-40" value={mode === 'flow' ? Math.max(layer, 0) : layer} onChange={(e) => set({ layer: Number(e.target.value) })}>
            {mode === 'thermal' && <option value={-1}>Board surface</option>}
            {results.board_view.names.map((n: string, i: number) => <option key={i} value={i}>{n}</option>)}
          </select>
        )}
        {mode === 'thermal' && !alone && (
          <select aria-label="Structure display" title="How the airframe is drawn" className="!w-36" value={structure} onChange={(e) => set({ structure: e.target.value as 'ghost' | 'solid' | 'hidden' })}>
            <option value="ghost">Structure: faded</option><option value="solid">Structure: solid</option><option value="hidden">Structure: hidden</option>
          </select>
        )}
        {probes.length > 0 && <button className="btn" onClick={() => set({ probes: [] })}><Crosshair size={13} />Clear probes</button>}
        <button className="btn" onClick={() => setFit((f) => f + 1)} aria-label="Fit view"><Focus size={13} />Fit</button>
      </div>
      </div>
      <ColorBar />
      {!project?.bodies.length && (
        <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
          <div className="text-muted text-center"><div className="font-display text-title text-text">No geometry loaded</div>Drop STEP files anywhere.</div>
        </div>
      )}
      {busy && <div className="bg-cyan absolute top-0 right-0 left-0 h-px" />}
    </div>
  )
}
