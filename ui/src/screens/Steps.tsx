// The seven guided steps. Each one says what is missing and which file to provide.
import { useState } from 'react'
import { api } from '../api'
import { Section, HowTo, Select } from '../components/ui'
import { groupOf, useStore } from '../store'
import { Components } from './Components'
import { Connectors, CopperCurrents } from './Currents'
import { DynamicsInputs } from './Dynamics'
import { BomStep } from './BomStep'
import { FabData } from './Fab'
import { Assign, Import } from './ImportAssign'
import { Parts } from './Parts'
import { Connections, Environment, Placement, Power } from './Setup'
import { Simulate } from './Run'
import { StructBom } from './StructBom'

const EXPORTS: Record<string, [string, string, string][]> = {
  fab: [
    ['Gerber and drill', 'File > Fabrication Outputs > Gerbers, Drill Files', 'File > Fabrication Outputs > Gerber X2, NC Drill'],
    ['Pick and place', 'Fabrication Outputs > Component Placement', 'Assembly Outputs > Generates pick and place files'],
    ['Netlist', 'Fabrication Outputs > IPC-D-356 Netlist File', 'Fabrication Outputs > Test Point Report (IPC-D-356A)'],
    ['One file instead', 'Fabrication Outputs > IPC-2581', 'File > Fabrication Outputs > IPC-2581'],
  ],
  pcb: [['3D model', 'File > Export > STEP (tick "substitute models")', 'File > Export > STEP 3D']],
  structure: [['Airframe, bays', 'Export from your CAD tool as STEP (AP214 or AP242)', 'Same file']],
  bom: [['Bill of materials', 'Tools > Generate Bill of Materials (CSV)', 'Reports > Bill of Materials (CSV or XLSX)']],
}

export const PcbData = () => <><FabData /><HowTo rows={EXPORTS.fab} /></>

export function PcbModel() {
  return (
    <>
      <HowTo rows={EXPORTS.pcb} />
      <Import group="board" />
      <Parts />
    </>
  )
}

export function Structure() {
  const hasStructure = useStore((s) => s.project!.bodies.some((b) => groupOf(b) === 'structure'))
  return (
    <>
      <HowTo rows={EXPORTS.structure} />
      <Import group="structure" />
      {hasStructure && <StructBom />}
      <Assign group="structure" />
    </>
  )
}

export function Bom() {
  return (
    <>
      <HowTo rows={EXPORTS.bom} />
      <BomStep />
      <Components />
    </>
  )
}

function MountingHoles() {
  const fab = useStore((s) => s.project)!.fab
  const [info, setInfo] = useState<any>(null)
  const [size, setSize] = useState('')
  if (!fab?.holes?.length) return <Section title="Mounting holes"><p className="text-muted m-0">Load the drill files in Fab data and the holes are found here.</p></Section>
  const load = async () => setInfo(await api('hardware/holes'))
  const place = async () => { try { await useStore.getState().flush(); await useStore.getState().adopt(await api('hardware/bolts', { json: { size: size || undefined } })); useStore.getState().note('Bolts placed in the detected holes') } catch (e) { useStore.getState().fail(e) } }
  return (
    <Section title="Mounting holes" actions={<button className="btn" onClick={load}>Detect holes</button>}>
      {!info ? <p className="text-muted m-0">Holes of 2.2 mm or more are candidates. Press Detect holes.</p> : (
        <>
          <p className="mt-0">{info.holes.length} candidate holes: {Object.entries(info.holes.reduce((a: any, h: any) => ({ ...a, [h.size ?? 'no ISO size']: (a[h.size ?? 'no ISO size'] ?? 0) + 1 }), {})).map(([k, v]) => `${v} × ${k}`).join(', ') || 'none'}.</p>
          <div className="flex items-end gap-2">
            <Select label="Bolt size" tip="Size for every hole; automatic uses the size that fits each hole" value={size} options={[['', 'matching the hole'], ...Object.keys(info.catalog).map((k) => [k, k] as [string, string])]} onChange={setSize} />
            <button className="btn btn-primary" disabled={!info.holes.length} onClick={place}>Place matching bolts in all holes</button>
          </div>
          <p className="text-muted text-dense mb-0">Dimensions (ISO 273, 7089, 4032, 4762) are transcribed and not yet checked against the standards. Torque starts at 0, so enter it per bolt.</p>
        </>
      )}
    </Section>
  )
}

export function PlacementHardware() {
  return (
    <>
      <MountingHoles />
      <Placement />
      <Connections />
    </>
  )
}

export function SimulateStep() {
  const board = useStore((s) => s.project!.mode === 'board')
  if (board) return <Simulate />
  return (
    <>
      <Simulate />
      <Environment />
      <DynamicsInputs />
    </>
  )
}
export function PowerStep() {
  return (
    <>
      <Power />
      <Connectors />
      <CopperCurrents />
    </>
  )
}
