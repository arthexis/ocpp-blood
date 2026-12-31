"""No credentials, network or installation."""
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import zipfile
from verify_release import REPO, digest, verify

head = "a" * 40
run = dict(repository=dict(full_name=REPO), id=8, workflow_id=468341348,
           event="workflow_dispatch", head_branch="main", head_sha=head, status="completed",
           conclusion="success", run_attempt=1)
data = io.BytesIO()
with zipfile.ZipFile(data, "w") as z:
    z.writestr("shadow.cms", b"example")
    z.writestr("provenance.txt", f"source={head} checkout={head} classic=b913b9cef637a2c5f6974f560b7b65c8542c6a29 run=8 attempt=1\n"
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
    for obj, key, value in [(run, "event", "pull_request"), (run, "event", "push"),
                            (run, "head_branch", "other"), (run, "head_sha", "b"*40),
                            (run, "workflow_id", 470168649), (run, "id", 7),
                            (run["repository"], "full_name", "other/repo"),
                            (run, "status", "in_progress"), (run, "conclusion", "failure"),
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
    # A valid archive digest cannot make a synthetic PR checkout eligible.
    with zipfile.ZipFile(io.BytesIO(blob)) as original:
        provenance = original.read("provenance.txt")
    for field in ("source", "checkout"):
        altered = io.BytesIO()
        with zipfile.ZipFile(altered, "w") as archive:
            archive.writestr("shadow.cms", b"example")
            archive.writestr("provenance.txt", provenance.replace(
                f"{field}={head}".encode(), f"{field}={'b'*40}".encode()))
        other = altered.getvalue()
        responses["actions/artifacts/9/zip"] = other
        artifact.update(size_in_bytes=len(other), digest="sha256:" + digest(other))
        try:
            check()
            raise AssertionError(field)
        except ValueError:
            pass
    responses["actions/artifacts/9/zip"] = blob
    artifact.update(size_in_bytes=len(blob), digest="sha256:" + digest(blob))
    assert check()["binary_bytes"] == 3
    path.write_bytes(b"substitution")
    try:
        check()
        raise AssertionError("unbound binary")
    except ValueError:
        pass

    import subprocess
    from verify_release import payload, check_signature
    path.write_bytes(b"new")
    arm = check()
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        z.writestr("shadow.cms", b"example")
        z.writestr("provenance.txt", f"source={head} checkout={head} run=8 attempt=1\n"
                   "Blood generic C++ x86-64 baseline=49c01da7e0f05bd3e017e7e1f6d726861a0e2905 "
                   "observer=ed1097bdc1dfbba423096bb77f7d4f5ab9fc0507 classic=b913b9cef637a2c5f6974f560b7b65c8542c6a29\n"
                   "BLOOD_CPU=generic -march=x86-64 -mtune=generic -DOCPP_ABSENT_V1\n"
                   + digest(b"example") + "  shadow.cms\n" + digest(b"new") + "  ocpp-shadow\n")
    blob = data.getvalue()
    responses["actions/artifacts/9/zip"] = blob
    artifact.update(name="replay-x86_64", size_in_bytes=len(blob), digest="sha256:" + digest(blob))
    try:
        check()
        raise AssertionError("wrong architecture")
    except ValueError:
        pass
    abb = verify(head, 8, digest(b"new"), path, lambda url, *_: responses[url], node="ocpp-abb-1")
    private, public, signature = (Path(tmp) / s for s in ("key", "public", "signature"))
    subprocess.run(["openssl", "genpkey", "-algorithm", "EC", "-pkeyopt",
                    "ec_paramgen_curve:P-256", "-out", private], check=True)
    subprocess.run(["openssl", "pkey", "-in", private, "-pubout", "-out", public], check=True)
    old = digest(b"old")
    machine = digest(b"machine")
    signed = payload(abb, machine, old)
    subprocess.run(["openssl", "dgst", "-sha256", "-sign", private, "-out", signature],
                   input=signed, check=True)
    check_signature(signed, signature, public)
    for changed in (payload(arm, machine, old), payload(abb, old, machine),
                    payload(dict(abb, artifact=10), machine, old)):
        try:
            check_signature(changed, signature, public)
            raise AssertionError("replayed approval")
        except subprocess.CalledProcessError:
            pass
