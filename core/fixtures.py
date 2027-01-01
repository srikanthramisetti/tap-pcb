"""Small synthetic inputs for the self-test and the tests: a STEP assembly with named instances, a BOM and a datasheet PDF."""


def box(x, y, w=2.0, h=1.0, z=1.6, t=0.5):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt
    return BRepPrimAPI_MakeBox(gp_Pnt(x, y, z), w, h, t).Shape()


def make_step(path, spec):
    """spec: [(instance name, product name, [solids])]. Instances named like the ones KiCad writes."""
    from OCP.IFSelect import IFSelect_RetDone  # noqa: F401
    from OCP.STEPCAFControl import STEPCAFControl_Writer
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDataStd import TDataStd_Name
    from OCP.TDocStd import TDocStd_Document
    from OCP.TopLoc import TopLoc_Location
    from OCP.XCAFDoc import XCAFDoc_DocumentTool

    doc = TDocStd_Document(TCollection_ExtendedString("t"))
    tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    root = tool.NewShape()
    TDataStd_Name.Set_s(root, TCollection_ExtendedString("Board 1"))
    for inst, product, solids in spec:
        sub = tool.NewShape()
        TDataStd_Name.Set_s(sub, TCollection_ExtendedString(product))
        for k, s in enumerate(solids):
            leaf = tool.AddShape(s, False)
            TDataStd_Name.Set_s(leaf, TCollection_ExtendedString(f"{product}_s{k}"))
            tool.AddComponent(sub, leaf, TopLoc_Location())
        comp = tool.AddComponent(root, sub, TopLoc_Location())
        TDataStd_Name.Set_s(comp, TCollection_ExtendedString(inst))
    tool.UpdateAssemblies()
    w = STEPCAFControl_Writer()
    w.SetNameMode(True)
    w.Transfer(doc)
    assert w.Write(str(path))


def step_with_parts(path, n=72):
    """A board with n small parts named R1..Rn, a U-prefixed IC among them, and the PCB body."""
    spec = [(f"{'U' if i % 9 == 0 else 'R'}{i + 1}", f"P{i}", [box((i % 12) * 4, (i // 12) * 4)]) for i in range(n)]
    make_step(path, spec + [("Board_PCB", "Board_PCB", [box(-5, -5, 60, 40, 0, 1.6)])])
    return n


def bom_xlsx(path, designators=70, lines=30, stretched=True):
    """A BOM of `lines` rows that together name `designators` parts. Excel and Altium often leave formatting far outside the data,
    which stretches the sheet's used range to the last cell (stretched=True); a reader that trusts the range scans a million rows."""
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Designator", "Value", "Footprint", "MPN", "Manufacturer", "Quantity"])
    refs = [f"{'U' if i % 9 == 0 else 'R'}{i + 1}" for i in range(designators)]
    sizes = [designators // lines + (k < designators % lines) for k in range(lines)]
    at = 0
    for k, n in enumerate(sizes):
        group = refs[at:at + n]
        at += n
        ws.append([", ".join(group), f"{k}k", "R_0402_1005Metric", "", "", len(group)])
    if stretched:
        ws["XFD1048576"].font = openpyxl.styles.Font(bold=True)
    wb.save(path)


def datasheet_pdf(path, pages=40):
    """A datasheet-sized PDF: lots of text, and one thermal-resistance line the extractor should find on page 3."""
    from reportlab.pdfgen import canvas

    c = canvas.Canvas(str(path))
    for p in range(pages):
        for line in range(50):
            c.drawString(40, 800 - line * 15, f"Page {p} line {line}: operating conditions, ordering information, pin description {line * p}")
        if p == 2:
            c.drawString(40, 40, "Junction-to-ambient thermal resistance 52 C/W")
        c.showPage()
    c.save()
