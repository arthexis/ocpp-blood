# CLI evidence after #32

The [79-route lab matrix](lab-matrix-v1.json) overlays the [public inventory](matrix.json).
Both have 24 partial read/catalog routes and four help routes.
Public simulation/help-only counts are 2/49. Lab counts are 7/44.

| Simulation only in the overlay | Differential evidence |
|---|---|
| reserve | Four classic JSON comparisons, including private store reopen in #32 |
| diagnose list, status, show | Empty and two pending local records, text and JSON, latest selection and order |
| diagnose receipt | Classic receipt function with mocked Collector |

Local input explicitly asserts pending status, no suggested filename, no
files and no notifications. Reject incomplete or ambiguous manifests.
No token selector, archive access, upload inspection or Collector fallback.
Tests call the pinned classic main with redirected archive roots. Blood
uses the injected lab reader. No public command registration changes.
