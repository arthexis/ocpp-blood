"""Controller-only verification. No install, key handling or target access."""
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import time
import zipfile

REPO = "arthexis/ocpp-blood"


def require(ok):
    if not ok:
        raise ValueError("unverified release")


def api(path, binary=False):
    data = subprocess.check_output(["gh", "api", "--hostname", "github.com",
                                    f"repos/{REPO}/{path}"], timeout=90)
    return data if binary else json.loads(data)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def verify(head, number, expected, candidate, fetch=api):
    started = time.monotonic_ns()
    require(re.fullmatch("[0-9a-f]{40}", head) and number > 0)
    require(fetch("commits/main")["sha"] == head)
    run = fetch(f"actions/runs/{number}")
    require(run["repository"]["full_name"] == REPO and run["id"] == number
            and run["workflow_id"] == 468341348 and run["event"] == "push"
            and run["head_branch"] == "main" and run["head_sha"] == head
            and run["status"] == "completed" and run["conclusion"] == "success")
    entries = fetch(f"actions/runs/{number}/artifacts?per_page=100")
    require(entries["total_count"] == len(entries["artifacts"]))
    artifact, = [a for a in entries["artifacts"] if a["name"] == "replay-arm64"]
    require(not artifact["expired"] and 0 < artifact["size_in_bytes"] <= 32*1024*1024)
    data = fetch(f"actions/artifacts/{int(artifact['id'])}/zip", True)
    require(len(data) == artifact["size_in_bytes"] and artifact["digest"] == "sha256:" + digest(data))
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        def member(name, maximum):
            require(z.namelist().count(name) == 1 and 0 < z.getinfo(name).file_size <= maximum)
            return z.read(name)
        lines = member("provenance.txt", 65536).decode().splitlines()
        require(re.fullmatch(f"source={head} checkout={head} classic=[0-9a-f]{{40}} run={number} attempt={run['run_attempt']}", lines[0]))
        def check(name, value):
            require([s for s in lines if s.endswith("  " + name)] == [value + "  " + name])
        check("shadow.cms", digest(member("shadow.cms", 32*1024*1024)))
        check("ocpp-shadow-bookworm", expected)
    require(candidate.is_absolute() and candidate.is_file() and not candidate.is_symlink())
    require(0 < candidate.stat().st_size <= 64*1024*1024 and digest(candidate.read_bytes()) == expected)
    return dict(sha=head, run=number, artifact=artifact["id"], binary_bytes=candidate.stat().st_size,
                download_verify_us=(time.monotonic_ns()-started)//1000)


if __name__ == "__main__":
    head, number, expected, path = sys.argv[1:]
    root = Path(__file__).resolve().parents[1]
    def git(*args):
        return subprocess.check_output(["git", "-C", str(root), *args]).decode().strip()
    require(git("rev-parse", "HEAD") == head and not git("status", "--porcelain"))
    print(json.dumps(verify(head, int(number), expected, Path(path))))
