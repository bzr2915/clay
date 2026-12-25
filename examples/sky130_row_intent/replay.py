from pathlib import Path
import os, subprocess, sys
if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
    raise RuntimeError("Assertions must be enabled")
os.environ["CLAY_DISABLE_CPP_PNR"]="1"
for script in ("solve.py","experiment.py","check.py"):
    subprocess.run([sys.executable,"-B",script],cwd=Path(__file__).resolve().parent,check=True)
