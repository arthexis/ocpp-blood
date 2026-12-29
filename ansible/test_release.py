"""No credentials, network or installation."""
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import zipfile
from verify_release import REPO, digest, verify

head = "a" * 40
run = dict(repository=dict(full_name=REPO), id=8, workflow_id=468341348,
           event="push", head_branch="main", head_sha=head, status="completed",
           conclusion="success", run_attempt=1)
data = io.BytesIO()
with zipfile.ZipFile(data, "w") as z:
    z.writestr("shadow.cms", b"example")
    z.writestr("provenance.txt", f"source={head} checkout={head} classic={head} run=8 attempt=1\n"
               + digest(b"example") + "  shadow.cms\n" + digest(b"new") + "  ocpp-shadow-bookworm\n")
blob = data.getvalue()
artifact = dict(name="replay-arm64", expired=False, size_in_bytes=len(blob),
                digest="sha256:" + digest(blob), id=9)
responses = {"commits/main": dict(sha=head), "actions/runs/8": run,
             "actions/runs/8/artifacts?per_page=100": dict(total_count=1, artifacts=[artifact]),
             "actions/artifacts/9/zip": blob}

with TemporaryDirectory() as tmp:
    path = Path(tmp) / "reader"
    path.write_bytes(b"new")
    def check():
        return verify(head, 8, digest(path.read_bytes()), path, lambda url, *_: responses[url])
    assert check()["binary_bytes"] == 3
    for obj, key, value in [(run, "event", "pull_request"), (run, "head_sha", "b"*40),
                            (artifact, "digest", "sha256:" + "c"*64), (run, "run_attempt", 2),
                            (responses["commits/main"], "sha", "b"*40), (artifact, "expired", True)]:
        original = obj[key]
        obj[key] = value
        try:
            check()
            raise AssertionError(key)
        except ValueError:
            pass
        obj[key] = original
    path.write_bytes(b"substitution")
    try:
        check()
        raise AssertionError("unbound binary")
    except ValueError:
        pass
