import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
# Never touch the user's real library, autosave or log from tests.
os.environ.setdefault("PCBSIM_HOME", tempfile.mkdtemp(prefix="pcbsim-test-"))
