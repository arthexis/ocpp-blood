"""Allow argparse layout differences between Python releases, not option drift."""
import json
from pathlib import Path


def contract(path):
    matrix = json.loads(Path(path).read_text())
    return {k: (v["fields"], v["exclusive"], v["support"]) for k, v in matrix.items()}


assert contract("committed.json") == contract("matrix.json")

reference = json.loads(Path("matrix.json").read_text())
pinned = json.loads(Path("committed.json").read_text())
for key in reference:
    for field in ("usage", "help"):
        assert reference[key][field].split() == pinned[key][field].split(), (key, field)
