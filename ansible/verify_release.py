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


def verify(head, number, expected, candidate, fetch=api, *, node="gway-002"):
    require(node in ("gway-002", "ocpp-abb-1"))
    abb = node == "ocpp-abb-1"
    name = "replay-x86_64" if abb else "replay-arm64"
    started = time.monotonic_ns()
    require(re.fullmatch("[0-9a-f]{40}", head) and number > 0)
    require(fetch("commits/main")["sha"] == head)
    run = fetch(f"actions/runs/{number}")
    require(run["repository"]["full_name"] == REPO and run["id"] == number
            and run["workflow_id"] == 468341348 and run["event"] == "workflow_dispatch"
            and run["head_branch"] == "main" and run["head_sha"] == head
            and run["status"] == "completed" and run["conclusion"] == "success")
    entries = fetch(f"actions/runs/{number}/artifacts?per_page=100")
    require(entries["total_count"] == len(entries["artifacts"]))
    artifact, = [a for a in entries["artifacts"] if a["name"] == name]
    require(not artifact["expired"] and 0 < artifact["size_in_bytes"] <= 32*1024*1024)
    data = fetch(f"actions/artifacts/{int(artifact['id'])}/zip", True)
    require(len(data) == artifact["size_in_bytes"] and artifact["digest"] == "sha256:" + digest(data))
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        def member(name, maximum):
            require(z.namelist().count(name) == 1 and 0 < z.getinfo(name).file_size <= maximum)
            return z.read(name)
        lines = member("provenance.txt", 65536).decode().splitlines()
        classic = "" if abb else " classic=" + "b913b9cef637a2c5f6974f560b7b65c8542c6a29"
        require(lines[0] == f"source={head} checkout={head}{classic} run={number} attempt={run['run_attempt']}")
        if abb:
            require(lines[1] == "Blood generic C++ x86-64 baseline=49c01da7e0f05bd3e017e7e1f6d726861a0e2905 "
                    "observer=ed1097bdc1dfbba423096bb77f7d4f5ab9fc0507 classic=b913b9cef637a2c5f6974f560b7b65c8542c6a29")
            require("BLOOD_CPU=generic -march=x86-64 -mtune=generic -DOCPP_ABSENT_V1" in lines)
        def check(name, value):
            require([s for s in lines if s.endswith("  " + name)] == [value + "  " + name])
        check("shadow.cms", digest(member("shadow.cms", 32*1024*1024)))
        check("ocpp-shadow" if abb else "ocpp-shadow-bookworm", expected)
    require(candidate.is_absolute() and candidate.is_file() and not candidate.is_symlink())
    require(0 < candidate.stat().st_size <= 64*1024*1024 and digest(candidate.read_bytes()) == expected)
    return dict(sha=head, node=node, profile=name, archive=artifact["digest"],
                attempt=run["run_attempt"], workflow=run["workflow_id"], binary_sha256=expected, run=number, artifact=artifact["id"], binary_bytes=candidate.stat().st_size,
                download_verify_us=(time.monotonic_ns()-started)//1000)


def payload(result, machine, previous):
    require(all(re.fullmatch("[0-9a-f]{64}", s) for s in (machine, previous)))
    require(previous != result["binary_sha256"])
    record = dict(result, repository=REPO, machine=machine, previous=previous,
                  scope="dormant-upgrade-v1")
    del record["download_verify_us"]
    return (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode()


def check_signature(message, signature, key):
    require(signature.is_absolute() and signature.is_file() and not signature.is_symlink())
    subprocess.run(["openssl", "dgst", "-sha256", "-verify", str(key),
                    "-signature", str(signature)], input=message, stdout=subprocess.DEVNULL,
                   check=True, timeout=10)


if __name__ == "__main__":
    head, number, expected, path, node, machine, previous, *approval = sys.argv[1:]
    root = Path(__file__).resolve().parents[1]
    def git(*args):
        return subprocess.check_output(["git", "-C", str(root), *args]).decode().strip()
    require(git("rev-parse", "HEAD") == head and not git("status", "--porcelain"))
    result = verify(head, int(number), expected, Path(path), node=node)
    message = payload(result, machine, previous)
    if not approval:
        # Offline signing request only. The Ansible entry always supplies argument eight.
        sys.stdout.buffer.write(message)
    else:
        signature, = approval
        key = Path("/etc/ocpp-blood/reviewer.pem")
        require(key.is_file() and key.resolve() == key)
        for item in (key, *key.parents):
            require(item.stat().st_uid == 0 and not item.stat().st_mode & 0o022)
        check_signature(message, Path(signature), key)
        print(json.dumps(result))
