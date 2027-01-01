"""Export fabrication files from KiCad boards into samples/user/<name>/ using kicad-cli (KiCad 9).

Usage: python tools/make_fixtures.py name=path/to/board.kicad_pcb ...
Altium .PcbDoc files are first converted with KiCad's importer, so those fixtures are Altium boards seen through KiCad,
not native Altium exports.
"""
import shutil
import subprocess
import sys
from pathlib import Path

VERSIONS = [Path("C:/Program Files/KiCad/9.0"), Path("C:/Program Files/KiCad/10.0")]   # newest board format last
KICAD = VERSIONS[0]
CLI = KICAD / "bin" / "kicad-cli.exe"
OUT = Path(__file__).resolve().parent.parent / "samples" / "user"


def run(cli, *args):
    r = subprocess.run([str(cli), *map(str, args)], capture_output=True, text=True)
    return r.returncode == 0, (r.stdout + r.stderr).strip()[-300:]


def convert_altium(src, dst):
    err = ""
    for v in reversed(VERSIONS):
        r = subprocess.run([str(v / "bin" / "kicad-cli.exe"), "pcb", "import", "--format", "altium", "-o", str(dst), str(src)],
                           capture_output=True, text=True, timeout=300)
        err = (r.stdout + r.stderr)[-300:]
        if dst.exists():
            return True, ""
    return False, err


def export(name, board):
    d = OUT / name
    d.mkdir(parents=True, exist_ok=True)
    board = Path(board)
    if board.suffix.lower() == ".pcbdoc":
        ok, err = convert_altium(board, d / f"{name}.kicad_pcb")
        if not ok:
            print(f"{name}: Altium conversion failed: {err}")
            return
        board = d / f"{name}.kicad_pcb"
    else:
        shutil.copy(board, d / f"{name}.kicad_pcb")
        board = d / f"{name}.kicad_pcb"
    (d / "gerber").mkdir(exist_ok=True)
    steps = {
        "gerbers": ("pcb", "export", "gerbers", "-o", d / "gerber/", board),
        "drill": ("pcb", "export", "drill", "-o", d / "gerber/", board),
        "pos": ("pcb", "export", "pos", "--format", "csv", "--units", "mm", "--side", "both", "-o", d / "pos.csv", board),
        "ipcd356": ("pcb", "export", "ipcd356", "-o", d / "netlist.d356", board),
        "ipc2581": ("pcb", "export", "ipc2581", "-o", d / "board.xml", board),
        "step": ("pcb", "export", "step", "--subst-models", "-f", "-o", d / "board.step", board),
    }
    for label, args in steps.items():
        for v in VERSIONS:
            ok, err = run(v / "bin" / "kicad-cli.exe", *args)
            if ok:
                break
        print(f"{name}: {label} {'ok' if ok else 'FAILED ' + err}")


if __name__ == "__main__":
    for item in sys.argv[1:]:
        n, p = item.split("=", 1)
        export(n, p)
