"""Ensure both repository root and mac/ are importable from any working directory."""
from pathlib import Path
import sys

_ROOT = Path(__file__).resolve().parents[1]
for _entry in (str(_ROOT / "mac"), str(_ROOT)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)
