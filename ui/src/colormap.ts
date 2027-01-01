import * as THREE from 'three'

// Perceptually uniform, colour-blind safe (matplotlib stops). Neon UI colours never enter a scale.
export const MAPS = {
  inferno: ['#000004', '#1b0c41', '#4a0c6b', '#781c6d', '#a52c60', '#cf4446', '#ed6925', '#fb9b06', '#f7d13d', '#fcffa4'],
  cividis: ['#00204d', '#00336f', '#39486b', '#575c6d', '#707173', '#8a8779', '#a69d75', '#c4b56c', '#e4cf5b', '#ffea46'],
} as const

export type MapName = keyof typeof MAPS

export const gradient = (m: MapName) => `linear-gradient(90deg, ${MAPS[m].join(', ')})`

const cache: Partial<Record<MapName, THREE.DataTexture>> = {}

/** 1D lookup texture: the scalar goes in uv.x and the GPU does the colouring. */
export function texture(m: MapName) {
  if (cache[m]) return cache[m]!
  const n = 256
  const data = new Uint8Array(n * 4)
  const stops = MAPS[m].map((c) => [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16)))
  for (let i = 0; i < n; i++) {
    const x = (i / (n - 1)) * (stops.length - 1)
    const k = Math.min(Math.floor(x), stops.length - 2)
    for (let c = 0; c < 3; c++) data[4 * i + c] = stops[k][c] + (stops[k + 1][c] - stops[k][c]) * (x - k)
    data[4 * i + 3] = 255
  }
  const t = new THREE.DataTexture(data, n, 1)
  t.colorSpace = THREE.SRGBColorSpace
  t.magFilter = t.minFilter = THREE.LinearFilter
  t.needsUpdate = true
  return (cache[m] = t)
}

export function sample(m: MapName, x: number) {
  const stops = MAPS[m]
  const v = Math.min(Math.max(x, 0), 1) * (stops.length - 1)
  const k = Math.min(Math.floor(v), stops.length - 2)
  return new THREE.Color(stops[k]).lerp(new THREE.Color(stops[k + 1]), v - k)
}

/** RGBA pixels of a colormap, 256 steps, for colouring an image on the CPU. */
export function lookup(m: MapName) {
  return (texture(m).image as { data: Uint8Array }).data
}
