"""The offline detection command should not pay the model training startup cost."""

import subprocess
import sys


def test_detect_help_does_not_load_training_stack():
    check = """
import sys
from aegislake.cli import main
sys.argv = ["aegislake", "detect", "--help"]
try:
    main()
except SystemExit as exc:
    assert exc.code == 0
else:
    raise AssertionError("help did not exit")
assert "aegislake.pipeline" not in sys.modules
assert "sklearn" not in sys.modules
"""
    subprocess.run([sys.executable, "-c", check], check=True, timeout=30)
