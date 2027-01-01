# CLI evidence after #42

The [lab overlay](lab-matrix-v1.json) and [public inventory](matrix.json)
each cover 79 routes. Both include 22 partial reads, two catalog entries
and four functional help paths. Public simulation/help-only counts are
2/49. The overlay counts 8/43.

| Additional lab simulations | Evidence |
|---|---|
| reserve | Synthetic, isolated reservation store |
| diagnose list, status, show | 18 pinned classic comparisons with in-memory and SQLite projections |
| diagnose receipt | Mocked Collector receipt, separate from local evidence |
| rfid version | Synthetic list version replies only |

## Blood local diagnostics v1

A lab-only producer creates a complete typed SQLite image for lab/SIM/s1.
It starts unavailable. An explicit empty generation means no requests.
Only creation times and requested, acknowledged or response_unconfirmed
states enter the requests table. Equal timestamps are ambiguous and rejected.
A higher sequence can resolve pending rows. It cannot drop live rows or
rewrite resolved states. Retrying identical ordered rows preserves expiry.

Each read checks the pinned image digest and opens a fresh query-only
in-memory database. It validates schema version, scope, coverage, sequence,
capture time, expiry and count. Up to 100 requests and 64 KiB per image.
The next authorized access after 60 logical seconds drops the image and
retains the sequence watermark. The harness owns the object capabilities
and digest. This detects accidental image drift within the harness.
No external authentication, durability, secure erasure or restart protection
is claimed. No file import, production writer or public command is enabled.

Run cli/test.py via Offline CLI. The pinned classic CLI uses temporary
request files and redirected empty archive roots. Blood reads its own
fixture image. No tokens, filenames, uploads, notifications or Collector
records enter the projection. Acknowledgment alone cannot establish receipt.
