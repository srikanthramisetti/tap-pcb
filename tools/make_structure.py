"""A synthetic airframe for performance work: body tube with a ring of holes, bulkheads, fins, a nose cone.

Not a real structure. It exists to give the 3D view a heavy, curved, see-through model (hundreds of thousands of
triangles) when the user's own airframe STEP is not at hand.  python tools/make_structure.py out.step [holes]
"""
import math
import sys


def build(path, holes=240):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCone, BRepPrimAPI_MakeCylinder
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
    from OCP.TopoDS import TopoDS_Compound
    from OCP.BRep import BRep_Builder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec

    z = gp_Dir(0, 0, 1)
    R, r, L = 48.0, 46.0, 600.0
    tube = BRepAlgoAPI_Cut(BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, 0), z), R, L).Shape(),
                           BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, -1), z), r, L + 2).Shape()).Shape()
    for k in range(holes):          # vent and wiring holes
        a, h = 2 * math.pi * (k % 24) / 24, 40 + (k // 24) * 50
        ax = gp_Ax2(gp_Pnt(0, 0, h), gp_Dir(math.cos(a), math.sin(a), 0))
        tube = BRepAlgoAPI_Cut(tube, BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, h), gp_Dir(math.cos(a), math.sin(a), 0)), 3.0, 60).Shape()).Shape()
    solids = [tube]
    for h in (20, 150, 300, 450, 580):                      # bulkheads
        solids.append(BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, h), z), r - 0.1, 4.0).Shape())
    solids.append(BRepPrimAPI_MakeCone(gp_Ax2(gp_Pnt(0, 0, L), z), R, 4.0, 180.0).Shape())
    for k in range(4):                                       # fins
        fin = BRepPrimAPI_MakeBox(gp_Pnt(R - 1, -1.5, 0), 70, 3, 120).Shape()
        t = gp_Trsf()
        t.SetRotation(gp_Ax2(gp_Pnt(0, 0, 0), z).Axis(), k * math.pi / 2)
        solids.append(BRepBuilderAPI_Transform(fin, t).Shape())
    comp, bb = TopoDS_Compound(), BRep_Builder()
    bb.MakeCompound(comp)
    for s in solids:
        bb.Add(comp, s)
    w = STEPControl_Writer()
    w.Transfer(comp, STEPControl_AsIs)
    assert w.Write(path) == IFSelect_RetDone
    return path


if __name__ == "__main__":
    build(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 240)
