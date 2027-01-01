"""Designator classification and the rule that a user's choice is never overwritten."""
import pytest

from core import data, parts


@pytest.mark.parametrize("name,ref,cls", [
    ("C12", "C12", "capacitor"), ("R7", "R7", "resistor"), ("L1", "L1", "inductor"), ("FB3", "FB3", "ferrite"),
    ("D2 #1", "D2", "diode"), ("LED4", "LED4", "led"), ("Q1", "Q1", "transistor"), ("U6", "U6", "ic"), ("J2", "J2", "connector"),
    ("P1", "P1", "connector"), ("Y1", "Y1", "crystal"), ("F1", "F1", "fuse"), ("SW1", "SW1", "switch"), ("TP9", "TP9", "testpoint"),
    ("U3_body", "U3", "ic"), ("ZZ1", "ZZ1", "review"), ("MH1", "MH1", "nothermal"), ("FID2", "FID2", "nothermal"), ("Body 14", None, "review"), ("pcb", None, "review")])
def test_prefixes(name, ref, cls):
    assert parts.ref_of(name) == ref
    assert parts.classify(parts.ref_of(name))[0] == cls


def test_led_from_value():
    assert parts.classify("D5", value="LED green")[0] == "led" and parts.classify("D5", value="1N4148")[0] == "diode"


def test_every_default_material_exists_and_is_labelled():
    mats = data("materials")["materials"]
    for cls, d in data("part_defaults")["classes"].items():
        assert d["material"] in mats and d["source"] and isinstance(d["unverified"], list), cls


def bodies():
    return [dict(id="a", name="C1", group="board", role="component"), dict(id="b", name="R1", group="board", role="component"),
            dict(id="c", name="ZZ1", group="board", role="component"), dict(id="d", name="pcb", group="board", role="pcb")]


def test_user_choice_survives_reclassify():
    bs = bodies()
    parts.apply(bs)
    assert bs[0]["part"] == "capacitor" and bs[0]["material"] == "alumina" and bs[0]["src"]["material"] == "default"
    assert bs[2]["part"] == "review" and bs[2].get("material") is None
    bs[0].update(material="emc", part="ic")
    bs[0]["src"].update(material="user", part="user")
    parts.apply(bs)
    assert (bs[0]["material"], bs[0]["part"]) == ("emc", "ic") and "part" not in bs[3]


def test_matching_report_lists_both_sides():
    bs = bodies()
    parts.apply(bs)
    r = parts.report(bs, [dict(ref="C1", value="", package=""), dict(ref="U9", value="", package="")])
    assert r["matched"] == 1 and r["unmatched_parts"] == ["U9"] and sorted(r["unmatched_bodies"]) == ["R1", "ZZ1"] and r["review"] == 1


def test_large_boards_leave_out_unpowered_passives():
    from core.simulate import thin_out

    bs = [dict(id=f"b{i}", name=f"C{i}", role="component", part="capacitor") for i in range(160)]
    bs += [dict(id="u1", name="U1", role="component", part="ic"), dict(id="pcb", name="pcb", role="pcb")]
    bs[0]["mesh"] = True                              # the user asked for this one
    bs[1]["id"] = "powered"
    p = {"bodies": bs, "components": [{"body": "powered"}]}
    out, names = thin_out(p)
    kept = {b["id"] for b in out["bodies"]}
    assert {"u1", "pcb", "powered", "b0"} <= kept and len(names) == 158 and len(kept) == 4
    small, none = thin_out({"bodies": bs[:20], "components": []})
    assert none == [] and len(small["bodies"]) == 20          # small boards are meshed whole
