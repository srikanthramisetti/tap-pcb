"""Structure BOM import: reading xlsx and csv, units, names, instances, duplicates, and never a silent guess."""
import io
import time

import openpyxl
import pytest

from core import bom, components, structbom as sb

HEAD = ["Part name", "Material", "Conductivity (W/mK)", "Specific heat (J/kgK)", "Density (kg/m3)", "Young's modulus (GPa)", "Poisson ratio", "CTE (ppm/K)", "Emissivity", "Strength (MPa)"]
FULL = [120, 900, 2680, 70, 0.33, 24, 0.1, 215]


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(components, "user_dir", lambda: tmp_path)


def project(*names):
    return dict(bodies=[dict(id=f"b{i}", name=n, role="structure", group="structure", material=None) for i, n in enumerate(names)], custom_materials={}, structure_bom=None)


def write(tmp_path, rows, kind="csv", head=HEAD, above=()):
    f = tmp_path / f"parts.{kind}"
    if kind == "xlsx":
        book = openpyxl.Workbook()
        for r in [*above, head, *rows]:
            book.active.append(list(r))
        book.save(f)
    else:
        f.write_text("\n".join(",".join(f'"{c}"' for c in r) for r in [*above, head, *rows]), encoding="utf-8")
    return f


def load(p, f):
    p["structure_bom"] = sb.read(f)
    sb.assign(p)
    return {b["name"]: b for b in sb.review(p)["bodies"]}


@pytest.mark.parametrize("kind", ["xlsx", "csv"])
def test_values_from_the_file_win_over_the_library_and_every_source_is_named(tmp_path, kind):
    p = project("Tube", "Nose", "Ring")
    got = load(p, write(tmp_path, [["Tube", "6061-T6", 140] + [""] * 7, ["Nose", "My alloy", *FULL], ["Ring", "Aluminum 6061-T6"] + [""] * 8], kind))
    tube, nose, ring = (next(b for b in p["bodies"] if b["name"] == n) for n in ("Tube", "Nose", "Ring"))
    m = p["custom_materials"][tube["material"]]
    assert m["k"] == 140 and m["density"] == 2700 and m["k"] != 152
    assert m["sources"]["k"] == f"parts.{kind} row 2" and m["sources"]["density"] == "library: Aluminium 6061-T6"
    m = p["custom_materials"][nose["material"]]
    assert (m["k"], m["cp"], m["density"], m["E"], m["nu"], m["cte"], m["emissivity"], m["strength"]) == pytest.approx((120, 900, 2680, 70e9, 0.33, 24e-6, 0.1, 215e6))
    assert ring["material"] == "al6061" and {e["status"] for e in got.values()} == {"matched"}


def test_one_row_serves_every_instance_and_an_exact_name_comes_first(tmp_path):
    p = project("Rod:1", "Rod:2", "rod_3", "Fore Ring", "Plate", "Plate_2", "Lug-1")
    got = load(p, write(tmp_path, [["Rod", "PEEK"] + [""] * 8, ["FORE  RING", "FR4"] + [""] * 8, ["Plate", "Copper"] + [""] * 8, ["Plate_2", "SS304"] + [""] * 8, ["Lug", "PEEK"] + [""] * 8]))
    mats = {b["name"]: b["material"] for b in p["bodies"]}
    assert [mats[n] for n in ("Rod:1", "Rod:2", "rod_3", "Fore Ring")] == ["peek", "peek", "peek", "fr4"]
    assert mats["Plate"] == "copper" and mats["Plate_2"] == "ss304"
    assert got["Lug-1"]["status"] == "confirm" and mats["Lug-1"] is None        # "-1" may be a part number


def test_similar_names_are_only_suggestions(tmp_path):
    p = project("Avionics sled", "Zebra")
    got = load(p, write(tmp_path, [["Avionic sled plate", "PEEK"] + [""] * 8, ["Coupler", "PEEK"] + [""] * 8]))
    assert got["Avionics sled"]["status"] == "confirm" and got["Avionics sled"]["options"][0]["row"] == 2
    assert got["Zebra"]["status"] == "unmatched" and all(b["material"] is None for b in p["bodies"])
    assert [r["row"] for r in sb.review(p)["unused"]] == [2, 3]
    p["structure_bom"]["rows"]["Avionics sled"] = 2
    sb.assign(p)
    assert p["bodies"][0]["material"] == "peek" and [r["row"] for r in sb.review(p)["unused"]] == [3]


def test_an_unknown_material_or_a_missing_property_is_never_filled_in(tmp_path):
    p = project("Tube", "Cone", "Fin")
    got = load(p, write(tmp_path, [["Tube", "Aluminium 6061"] + [""] * 8, ["Cone", "Unobtainium", 5] + [""] * 7, ["Fin", ""] + [""] * 8]))
    assert all(b["material"] is None for b in p["bodies"])
    assert got["Tube"]["status"] == "confirm" and got["Tube"]["like"][0]["id"] == "al6061"          # the temper is not stated
    assert got["Cone"]["status"] == "missing" and "Density" in got["Cone"]["missing"] and "Conductivity" not in got["Cone"]["missing"]
    p["structure_bom"]["materials"].update({"Aluminium 6061": "al6061", "Unobtainium": "peek"})
    sb.assign(p)
    assert p["bodies"][0]["material"] == "al6061"
    cone = p["custom_materials"][p["bodies"][1]["material"]]
    assert cone["k"] == 5 and cone["density"] == 1300 and "PEEK" in cone["sources"]["density"]


def test_duplicates_with_the_same_data_are_one_and_a_conflict_is_asked(tmp_path):
    p = project("Tube", "Ring")
    got = load(p, write(tmp_path, [["Tube", "PEEK"] + [""] * 8, ["tube", "peek"] + [""] * 8, ["Ring", "PEEK"] + [""] * 8, ["Ring", "SS304"] + [""] * 8]))
    assert p["bodies"][0]["material"] == "peek" and got["Ring"]["status"] == "confirm" and p["bodies"][1]["material"] is None
    assert [o["row"] for o in got["Ring"]["options"]] == [4, 5] and "Rows 4, 5" in got["Ring"]["notes"][0]


def test_wrong_units_are_reported_with_the_row_number(tmp_path):
    p = project("A", "B", "C", "D")
    row = lambda n, **kw: [n, "X"] + [kw.get(k, v) for k, v in zip(("k", "cp", "rho", "E", "nu", "cte", "eps", "s"), FULL)]
    got = load(p, write(tmp_path, [row("A", rho=2.7), row("B", E=68900), row("C", k="fast"), row("D", rho="2.7 g/cm3")]))
    errors = {e["row"]: e["text"] for e in sb.review(p)["errors"]}
    assert set(errors) == {2, 3, 4}
    assert "g/cm3" in errors[2] and "MPa" in errors[3] and "not a number" in errors[4]
    assert [got[n]["status"] for n in "ABCD"] == ["error"] * 3 + ["matched"] and [bool(b["material"]) for b in p["bodies"]] == [False] * 3 + [True]
    assert p["custom_materials"][p["bodies"][3]["material"]]["density"] == 2700


def test_cad_export_headings_are_mapped_once_and_remembered(tmp_path):
    head = ["ITEM NO.", "Stock code", "QTY", "Werkstoff", "Dichte"]
    f = write(tmp_path, [["1", "Tube", "2", "PEEK", ""]], "xlsx", head, above=[["Rocket assembly", "", "", "", ""]])
    p = project("Tube")
    p["structure_bom"] = sb.read(f)
    assert p["structure_bom"]["header_row"] == 2 and "part" not in p["structure_bom"]["mapping"]
    with pytest.raises(ValueError, match="part names"):
        sb.clean_mapping({}, head)
    m = sb.clean_mapping({"part": {"col": 1}, "material": {"col": 3}, "density": {"col": 4}}, head)
    bom.remember(["structure", *head], m)
    got = load(p, f)
    assert p["structure_bom"]["remembered"] and got["Tube"]["row"] == 3 and got["Tube"]["material"] == "peek"
    assert sb.review(p)["no_unit"] == ["Density"]              # a column without a unit is not read until one is chosen
    assert sb.suggest(["PART NUMBER", "Material", "Density [g/cm^3]", "Elastic modulus, MPa", "CTE (µm/m·°C)", "Thermal conductivity (W/(m·K))"]) == dict(
        part=dict(col=0), material=dict(col=1), density=dict(col=2, unit="g/cm3"), E=dict(col=3, unit="mpa"), cte=dict(col=4, unit="um/mc"), k=dict(col=5, unit="w/mk"))


def test_a_material_set_by_hand_stays_and_the_template_reads_back(tmp_path):
    p = project("Rod:1", "Rod:2", "Tube_2", "=SUM")
    p["bodies"][0]["material"] = "copper"
    f = tmp_path / "t.xlsx"
    f.write_bytes(sb.template(p))
    book = openpyxl.load_workbook(io.BytesIO(f.read_bytes()))
    assert [c.value for c in book["Structure"]["A"]] == ["Part name", "Rod", "Tube_2", "=SUM"] and [c.value for c in book["Structure"][1]] == HEAD
    for r in range(2, 5):
        book["Structure"].cell(r, 2).value = "PEEK"
    book.save(f)
    got = load(p, f)
    assert [b["material"] for b in p["bodies"]] == ["copper", "peek", "peek", "peek"]
    assert got["Rod:1"]["status"] == "matched"
    sb.assign(p, {"b0"})
    assert p["bodies"][0]["material"] == "peek"


def test_a_long_sheet_with_foreign_names_is_matched_quickly(tmp_path):
    p = project(*(f"Bulkhead ring segment {i * 13 + 5}" for i in range(400)))
    f = write(tmp_path, [[f"Bracket plate assembly {i * 7} left", "Alu 60"] for i in range(1000)], head=HEAD[:2])
    start = time.perf_counter()
    got = load(p, f)
    assert all(b["status"] == "unmatched" for b in got.values()) and time.perf_counter() - start < 10
    start = time.perf_counter()
    sb.review(p)        # every state request does this
    assert time.perf_counter() - start < 1
