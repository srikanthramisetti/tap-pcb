# Thermal Analysis for PCBs

Windows desktop program: Python 3.12 physics and service, React interface. Experimental.

## Install

Windows 11, from the repository root. Needs `node` 22+ and `uv` on the PATH; if one is missing, say so and ask before installing it. Tell the user first that the packages take about 4 GB.

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
cd ui; npm ci; npm run build; cd ..
.venv\Scripts\python.exe shell\main.py --selftest
```

The physics checks must all pass (the GPU comparison is skipped without an NVIDIA card). A FAIL on a "responsiveness" line is a timing limit: run the test again once, then report it.

`run.bat` opens the program. `install.bat` does the steps above for people; it ends with a pause unless `CI` is set.

## Work on the code

- Quick tests: `.venv\Scripts\python.exe -m pytest tests/test_core.py tests/test_copper.py`. Browser tests need Microsoft Edge and a built `ui/dist`.
- `core/` holds the physics and must not import `server/` or `ui/`. Constants live in `data/*.json`, each with its source.
- A physics change needs a source, a test and an entry in `docs/PHYSICS_AUDIT.md`. Do not tune a constant to fit a result.

## Rules

- Never present the program's numbers as measured or verified.
- Copper thickness, layer distances and hole plating come from the user's board fabricator. Never fill them in for the user.
- There is no command line for simulations. Say so if asked to automate one.
