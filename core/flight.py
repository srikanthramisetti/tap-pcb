"""Flight events from an OpenRocket simulation export (CSV with a header row of 'Name (unit)' columns)."""
import csv
import io
import re

import numpy as np

G0 = 9.80665
WANT = {
    "t": ("time",), "alt": ("altitude",), "vz": ("verticalvelocity",), "a_tot": ("totalacceleration", "accelerationtotal"),
    "a_vert": ("verticalacceleration", "accelerationvertical"),
}


def _col(headers, names):
    for i, h in enumerate(headers):
        base = re.sub(r"[^a-z]", "", re.sub(r"\(.*?\)", "", h.lower()))
        if base in names:
            return i
    return None


def parse(text):
    """-> dict(rows [{t_s, alt_m, accel_g}], apogee_m, apogee_t_s, max_g, descent_mps, landing_mps, notes)."""
    lines = [l for l in text.splitlines() if l.strip()]
    # OpenRocket comments the header with '#'; the data follows.
    head = next((i for i, l in enumerate(lines) if re.search(r"(?i)time", l) and re.search(r"(?i)altitude", l)), None)
    if head is None:
        raise ValueError("No header with Time and Altitude columns was found. Export the simulation as CSV with those columns.")
    headers = [h.strip() for h in re.sub(r"^#\s*", "", lines[head]).split(",")]
    idx = {k: _col(headers, v) for k, v in WANT.items()}
    if idx["t"] is None or idx["alt"] is None:
        raise ValueError("Time and Altitude columns are required.")
    data = []
    for r in csv.reader(io.StringIO("\n".join(lines[head + 1:]))):
        if not r or r[0].lstrip().startswith("#"):
            continue
        try:
            data.append([float(x) if x.strip() else np.nan for x in r[: len(headers)]])
        except ValueError:
            continue
    a = np.array(data, float)
    if len(a) < 5:
        raise ValueError("The file has too few data rows.")
    t, alt = a[:, idx["t"]], a[:, idx["alt"]]
    vz = a[:, idx["vz"]] if idx["vz"] is not None else np.gradient(alt, t)
    notes = []
    acc_col = idx["a_tot"] if idx["a_tot"] is not None else idx["a_vert"]
    if acc_col is None:
        acc = np.gradient(vz, t)
        notes.append("No acceleration column: acceleration was differentiated from the vertical velocity.")
    else:
        acc = a[:, acc_col]
    k = int(np.nanargmax(alt))
    after = vz[k:]
    descent = float(-np.nanmedian(after[after < -1])) if (after < -1).any() else None
    keep = np.linspace(0, len(t) - 1, min(len(t), 300)).astype(int)
    return dict(rows=[dict(t_s=float(t[i]), alt_m=float(alt[i]), accel_g=float(abs(acc[i]) / G0 + 1)) for i in keep],
                apogee_m=float(alt[k]), apogee_t_s=float(t[k]), max_g=float(np.nanmax(np.abs(acc)) / G0), descent_mps=descent,
                landing_mps=float(abs(vz[-1])), notes=notes)
