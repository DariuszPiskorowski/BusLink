"""Shared paths for the CI helper tests."""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[3]
TOOLS = ROOT / "tools" / "ci"
WORKFLOWS = ROOT / ".github" / "workflows"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))
