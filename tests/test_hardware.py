"""Mounting holes from drill data and bolts placed through them."""
import pytest

from core import hardware
from core.selftest import synthetic_board


def project(tmp_path, holes):
    from core import fabrication

    folder = synthetic_board(tmp_path)
    rec, _, _ = fabrication.analyse(folder)
    rec["holes"] = holes
    # PCB body 20 x 10 x 1.6 mm with its corner at the CAD origin: the Gerber outline is also 0..20 x 0..10
    return dict(fab=rec, bodies=[dict(role="pcb", bbox=[[0, 0, 0], [20, 10, 1.6]])], connections=[])


def test_detect_sizes():
    hs = [dict(x=1, y=1, d=3.4, plated=False), dict(x=2, y=2, d=0.3, plated=True), dict(x=3, y=3, d=2.4, plated=None), dict(x=4, y=4, d=7.0, plated=False)]
    got = hardware.detect(hs)
    assert [(h["index"], h["size"]) for h in got] == [(0, "M3"), (2, "M2"), (3, None)]


def test_bolt_lands_on_the_hole(tmp_path):
    p = project(tmp_path, [dict(x=3.0, y=2.0, d=3.4, plated=False)])
    (b,) = hardware.bolts(p, tmp_path)
    assert b["size"] == "M3" and b["washer_od_mm"] == 7.0
    # board axes: x is the long axis (20 mm), y the short one, z the thickness; centre-matched so Gerber == CAD here
    assert b["pos"] == pytest.approx([3.0, 2.0, 0.0], abs=0.01)


def test_mirrored_copper_moves_the_bolt(tmp_path):
    p = project(tmp_path, [dict(x=3.0, y=2.0, d=3.4, plated=False)])
    p["fab"]["align"] = dict(flip_u=True)
    assert hardware.bolts(p, tmp_path)[0]["pos"][0] == pytest.approx(17.0, abs=0.01)
