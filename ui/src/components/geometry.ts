import * as THREE from 'three'
import type { Body, Project } from '../store'

// Must match core/geometry.py.
export const BOARD_GROUP = ['pcb', 'component', 'standoff', 'thermal_pad', 'bolt']

export function boardPivot(bodies: Body[]) {
  let sel = bodies.filter((b) => b.role === 'pcb')
  if (!sel.length) sel = bodies.filter((b) => BOARD_GROUP.includes(b.role ?? ''))
  const box = new THREE.Box3()
  sel.forEach((b) => b.bbox.forEach((p) => box.expandByPoint(new THREE.Vector3(...(p as [number, number, number])))))
  return sel.length ? box.getCenter(new THREE.Vector3()) : new THREE.Vector3()
}

function transform(t: number[], r: number[], pivot: THREE.Vector3) {
  const R = new THREE.Matrix4().makeRotationFromEuler(new THREE.Euler(...(r.map(THREE.MathUtils.degToRad) as [number, number, number]), 'ZYX'))
  return new THREE.Matrix4().makeTranslation(t[0] + pivot.x, t[1] + pivot.y, t[2] + pivot.z)
    .multiply(R).multiply(new THREE.Matrix4().makeTranslation(-pivot.x, -pivot.y, -pivot.z))
}

export const bodyCentre = (b: Body) => new THREE.Vector3(...(b.bbox[0].map((v, i) => (v + b.bbox[1][i]) / 2) as [number, number, number]))

export function bodyMatrices(p: Project): Record<string, THREE.Matrix4> {
  const board = p.placement.board
  const G = transform(board.t, board.r, boardPivot(p.bodies))
  return Object.fromEntries(p.bodies.map((b) => {
    let M = BOARD_GROUP.includes(b.role ?? '') ? G.clone() : new THREE.Matrix4()
    const own = p.placement.bodies?.[b.id]
    if (own) M = transform(own.t, own.r, bodyCentre(b).applyMatrix4(M)).multiply(M)
    return [b.id, M]
  }))
}
