// Sanity check of datasheet values. Mirrors core/datasheet.py check(): a wrong label shows up as numbers that cannot all be true.
const RANGE: Record<string, [number, number]> = { theta_ja: [0.5, 1000], theta_jb: [0.1, 500], theta_jc: [0.05, 500], theta_jc_bot: [0.05, 500], psi_jt: [0.01, 100], tj_max: [85, 225], rds_on_mOhm: [0.05, 100000], iout_max: [0.01, 200] }
const NAME: Record<string, string> = { theta_jc: 'θJC', theta_jc_bot: 'θJC (bottom)', theta_jb: 'θJB' }

export function checkValues(v: Record<string, number | null | undefined>): string[] {
  const w: string[] = []
  const ja = v.theta_ja
  for (const f of ['theta_jc', 'theta_jc_bot', 'theta_jb'])
    if (ja && v[f] != null && v[f]! >= ja) w.push(`${NAME[f]} (${v[f]}) must be smaller than θJA (${ja}): one of them is probably the wrong number.`)
  if (ja && v.psi_jt != null && v.psi_jt > ja) w.push(`ψJT (${v.psi_jt}) is larger than θJA (${ja}).`)
  for (const [f, [lo, hi]] of Object.entries(RANGE))
    if (v[f] != null && (v[f]! < lo || v[f]! > hi)) w.push(`${f} = ${v[f]} is outside the plausible range ${lo} to ${hi}.`)
  return w
}
