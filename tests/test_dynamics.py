"""Flight-file parsing and the dynamic cases on the sample project."""
import numpy as np
import pytest

from core import dynamics, flight

CSV = """# Event LAUNCH at t=0
# Time (s),Altitude (m),Vertical velocity (m/s),Total acceleration (m/s²)
0,0,0,50
1,100,150,80
2,300,100,-20
3,350,0,-9.8
4,300,-30,0
5,150,-25,0
6,0,-6,-200
"""


def test_openrocket_events():
    f = flight.parse(CSV)
    assert f["apogee_m"] == 350 and f["apogee_t_s"] == 3 and f["landing_mps"] == 6
    assert f["descent_mps"] == pytest.approx(25, abs=5) and f["max_g"] == pytest.approx(200 / 9.80665, rel=1e-6)
    with pytest.raises(ValueError):
        flight.parse("a,b\n1,2\n")


def test_landing_pulse_needs_a_distance_or_a_duration():
    peak, T = dynamics.landing_pulse(6.0, stop_mm=50)
    assert peak * dynamics.G0 * 2 * T / np.pi == pytest.approx(6.0)      # the pulse removes exactly the descent speed
    assert dynamics.landing_pulse(6.0, pulse_ms=20)[1] == pytest.approx(0.02)
    with pytest.raises(ValueError):
        dynamics.landing_pulse(6.0)


def test_psd_interpolation_and_limits():
    t = [[20, 0.01], [2000, 0.01]]
    assert dynamics.psd_at(t, 100) == pytest.approx(0.01) and dynamics.psd_at(t, 5) == 0 and dynamics.psd_at(t, 3000) == 0


def test_sample_dynamic_cases(tmp_path):
    from core import sample
    from core.simulate import Prepared, dynamic_analysis

    p = sample.project(tmp_path)
    p["dynamics"] = dict(quasi_static=dict(g=10, axis=1), vibration=dict(psd=[[20, 0.01], [2000, 0.01]], axis=1),
                         shock=[dict(kind="landing", descent_mps=6, stop_mm=50, axis=1), dict(kind="landing", descent_mps=6)])
    out = dynamic_analysis(Prepared(p, tmp_path))
    assert "error" not in out, out
    f = out["modes_Hz"]
    assert f == sorted(f) and f[0] > 5
    kinds = [c["kind"] for c in out["cases"]]
    assert kinds == ["quasi_static", "vibration", "shock", "shock"]
    assert all(c["max_mm"] > 0 for c in out["cases"][:3]) and "error" in out["cases"][3]
    assert any("Q was not given" in n for n in out["notes"])
    # twice the g, twice the deflection: the model is linear
    p["dynamics"]["quasi_static"]["g"] = 20
    again = dynamic_analysis(Prepared(p, tmp_path))
    assert again["cases"][0]["max_mm"] == pytest.approx(2 * out["cases"][0]["max_mm"], rel=1e-6)
