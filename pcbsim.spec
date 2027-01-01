# PyInstaller build description. Run through build_exe.bat.
import shutil
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules, copy_metadata

site = Path(".venv/Lib/site-packages")
datas = [("ui/dist", "ui/dist"), ("data", "data")]
# gmsh.py looks for its DLL next to itself.
binaries = [(str(next(Path(".venv/Lib").glob("gmsh-*.dll"))), ".")]
hidden = collect_submodules("uvicorn") + collect_submodules("websockets") + ["multipart", "python_multipart"]
# Imported from CuPy's compiled code, so PyInstaller cannot see it.
hidden += ["graphlib"]

packages = ["openpyxl", "pypdfium2", "pypdfium2_raw", "reportlab", "gerbonara", "rtree", "cadquery", "OCP", "casadi", "pyamg", "cupy", "cupy_backends", "cupyx", "cuda_pathfinder", "fastrlock"]
# Only the CUDA libraries the sparse solver needs. cuFFT, cuRAND and cuSOLVER would add about 1 GB.
packages += [f"nvidia.{n}" for n in ("cuda_runtime", "cuda_nvrtc", "cublas", "cusparse", "nvjitlink")
             if (site / "nvidia" / n).exists()]
for name in packages:
    d, b, h = collect_all(name)
    datas += d
    binaries += b
    hidden += h
for dist in site.glob("nvidia_*.dist-info"):
    datas += copy_metadata(dist.name.split("-")[0])

a = Analysis(["shell/main.py"], pathex=["."], binaries=binaries, datas=datas, hiddenimports=hidden,
             excludes=["tkinter", "PyQt5", "PyQt6", "PySide6", "IPython", "pytest", "playwright"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="pcbsim", console=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="pcbsim", upx=False)
for doc in ("PHYSICS_AUDIT.md", "USER_GUIDE.md"):  # next to pcbsim.exe, where About points
    shutil.copy(f"docs/{doc}", Path(DISTPATH) / "pcbsim")
