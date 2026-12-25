import os
import subprocess
import sys
from pathlib import Path


def test_a_refusal_is_a_sentence(tmp_path):
    here = Path(__file__).resolve().parents[1]
    paths = [str(here), str(here.parent / "local-tape-transcriber"), os.environ.get("PYTHONPATH", "")]
    (tmp_path / "taken.md").write_text("mine", encoding="utf-8")
    done = subprocess.run([sys.executable, "-m", "drift_checker", *["scan", "--roots", str(tmp_path), "--out", str(tmp_path / "taken.md")]], capture_output=True, text=True,
                          env={**os.environ, "PYTHONPATH": os.pathsep.join(paths)})
    assert done.returncode == 2
    assert done.stderr.startswith("STOPPED: ") and "Traceback" not in done.stderr
    assert (tmp_path / "taken.md").read_text(encoding="utf-8") == "mine"
