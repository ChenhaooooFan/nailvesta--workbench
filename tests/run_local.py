"""Run each suite separately to avoid duplicate module names in legacy sources."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

root=Path(__file__).resolve().parents[1]
os.chdir(root)
os.environ["NV_OFFLINE_PREVIEW"]="1"
for t in sorted(Path("tests").glob("test_*.py")):
 with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)/"src"
    shutil.copytree(".",root,ignore=shutil.ignore_patterns(".git",".nv_data","__pycache__","secrets.toml"))
    cmd=["-m","unittest","discover","-s","tests","-p",t.name] if "unittest" in t.read_text() else ["-c","import runpy; d=runpy.run_path('tests/test_returns_outbound.py'); [fn() for k,fn in d.items() if k.startswith('test_')]"] if "returns_outbound" in t.name else [str(t)]
    with tempfile.TemporaryFile(mode="w+") as f:
        r=subprocess.run([sys.executable,*cmd],cwd=root,stdout=f,stderr=f)
        print(t.name,r.returncode,flush=True)
        if r.returncode:
            f.seek(0)
            print(f.read()[-3000:])
            sys.exit(1)
