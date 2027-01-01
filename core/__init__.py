"""Headless physics core. Nothing in here imports the server or the UI."""
import json
import sys
from functools import lru_cache
from pathlib import Path

__version__ = "3.1.0"

# PyInstaller unpacks data next to the frozen modules in sys._MEIPASS.
ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))


def _cuda_dll_path():
    """NVRTC, which CuPy uses to compile GPU kernels, loads nvrtc-builtins*.dll by the plain Windows search path, which does
    not include the folder of the NVIDIA wheels: every kernel not yet in CuPy's disk cache failed to compile and the solve
    fell back to the CPU (structural solve 95 s instead of 25 s on a fresh machine). Their bin folders go on PATH once."""
    import os

    for base in sys.path:
        root = Path(base) / "nvidia"
        if root.is_dir():
            bins = [str(d) for d in root.glob("*/bin") if d.is_dir()]
            os.environ["PATH"] = os.pathsep.join(bins + [os.environ.get("PATH", "")])
            return


if sys.platform == "win32":
    _cuda_dll_path()


@lru_cache
def data(name):
    return json.loads((ROOT / "data" / f"{name}.json").read_text(encoding="utf-8"))
