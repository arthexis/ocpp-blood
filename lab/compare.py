import hashlib, json, os, statistics, subprocess, time
from pathlib import Path

os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})
print("affinity", os.sched_getaffinity(0))
frames = Path("frames.jsonl").read_bytes()
for name, data, expected in [
    ("hello", b"", b"ok\n"),
    ("json", frames*4000, None),
]:
    ref = expected
    def run(mode):
        global ref
        start = time.perf_counter_ns()
        out = subprocess.run(["./"+name+"-"+mode], input=data, stdout=subprocess.PIPE,
                             check=True, timeout=10).stdout
        elapsed = (time.perf_counter_ns()-start)/1e6
        if ref is None:
            assert list(map(json.loads,out.splitlines())) == list(map(json.loads,data.splitlines()))
            ref = out
        assert out == ref
        return elapsed

    for _ in range(3):
        run("default")
        run("generic")
    print(name, len(data), hashlib.sha256(ref).hexdigest())
    samples = {"default":[], "generic":[]}
    ratios = []
    for i in range(20):
        order = ["default","generic","generic","default"]
        if i%2: order.reverse()
        for mode in order:
            samples[mode].append(run(mode))
        ratios.append(sum(samples["generic"][-2:])/sum(samples["default"][-2:]))
    print("RAW",name,json.dumps(samples))
    for mode, values in samples.items():
        print(name, mode, statistics.median(values), statistics.quantiles(values,n=4))
    print("block ratio",statistics.median(ratios),statistics.quantiles(ratios,n=4))
