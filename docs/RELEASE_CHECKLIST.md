# GA4GH-RegBot 0.1.0 release checklist

Status as of 2026-09-20. This checklist separates completed contributor verification from
independent review that must not be self-certified.

## Complete

- [x] Scope-complete 85-document corpus; fetch validation passes for all 83 reproducible targets.
- [x] PDF running headers, recognized front matter, and audited extraction splits cleaned.
- [x] Exact dense retrieval, scope-local BM25, deterministic fusion, and provision diversity.
- [x] Gold v0.9 resolves all 56 anchors across 41 queries against the 8,019-chunk,
      85-document v0.6 store; any unresolved or partially unresolved query now fails the CLI.
- [x] Full-corpus contributor-labelled engineering benchmark recorded in
      `docs/eval_results.md`: provision recall@8 0.9053, chunk recall@8 0.7346, MRR@8 0.5951.
- [x] Current clean-store rebuild completed without errors; two independent benchmark
      processes returned identical JSON, and the stricter 0.906 negative control failed.
      The earlier four-run record is retained with the historical poster snapshot.
- [x] Scheduled benchmark enforces the internal regression floor
      `provision_recall@8 >= 0.90` and uploads its report.
- [x] LLM and offline paths enforce chunk allow-lists and token-overlap checks.
- [x] Any unsupported offline recommendation is dropped and escalated for human review.
- [x] Local Ollama `llama3` end-to-end path validated, including proxy-safe localhost access.
- [x] FastAPI, Next.js, CLI, tests, lint, type checks, and production build verified.
- [x] Web/API login issues signed sessions; optional public-user access is read/review-only,
      with ingest, reset, and custom-store access enforced as administrator-only.
- [x] Client-selected chat evidence is resolved against the active store; manifests and API
      responses contain no server filesystem paths.
- [x] Frontend dependency graph updated to Next.js 16.3.0 and patched transitive versions;
      `npm audit` reports zero vulnerabilities on 2026-08-10.
- [x] Updated pypdf to 6.16.1 and re-ran the CI dependency audit command locally on 2026-09-20;
      no unexcepted advisories remain. Chroma server-only exceptions are reviewed below.
- [x] Updated pypdf to 6.19.0 on 2026-10-16 (PYSEC-2026-4153 to -4160); made the PDF
      extraction mode a property of the extracted text rather than of the pypdf release,
      rebuilt the store (8,053 chunks) and re-ran the benchmark with identical gate figures.
- [x] Re-audited dependencies on 2026-10-28: Pillow 13.0.0 (37 advisories against 12.3.0),
      which needs Streamlit 1.66.1 and therefore Python >= 3.11; Next.js 16.4.3 and
      `npm audit fix` for the frontend, leaving three low-severity `deepmerge` findings inside
      the shadcn CLI. pypdf was held at 6.19.0 under eleven temporary advisory exceptions.
- [x] Updated pypdf to 6.21.4 on 2026-10-29 and removed its eleven CI audit exceptions; layout
      extraction now corrects the space width of fonts without a space glyph, which pypdf
      6.20+ otherwise collapses in the Singapore statutes. Compared the loader's output for all
      38 corpus PDFs under both releases, rebuilt the store (8,053 chunks, chunk ids unchanged)
      and re-ran the benchmark with identical gate figures.
- [x] Re-audited dependencies on 2026-12-22: transformers 5.25.1 (CVE-2026-145808), which needs
      huggingface_hub 2.x; orjson and Pillow advisories without a fixed release are excepted
      below. Token ids and embeddings of 1,500 sampled chunks matched the previous releases; a
      clean rebuild (8,053 chunks, ids and text unchanged) gave identical benchmark figures for
      all 41 queries.
- [x] Updated pypdf to 7.2.0 on 2027-01-01 (CVE-2026-150312). The version bump alone lowers
      provision recall@8 to 0.8992, below the gate, which pull-request CI does not measure, so
      the loader now also drops spaces at line ends. Compared the loader's output for all 38
      corpus PDFs, rebuilt the store (8,019 chunks) and re-ran the benchmark: provision
      recall@8 0.9053, down from 0.9102 because one query's gold phrase matches two more pages.
- [x] Version and user/developer/demo documentation updated for `0.1.0`.

## Intentionally pending

- [ ] Independent mentor review of `examples/eval/gold_ga4gh.yaml`.
- [ ] After review, revise labels if required and reconfirm or renegotiate the `0.90`
      engineering floor before treating any metric as independently validated.

## Deployment handoff

- [ ] Synchronize the repository's `render.yaml` Blueprint.
- [ ] Set `regbot-web.REGBOT_API_URL` to the deployed FastAPI public URL.
- [ ] Confirm `regbot-api /health` returns JSON rather than Streamlit HTML.
- [ ] Confirm `/api/meta/store` reports `retrieval_ready: true` and 8,019 manifest chunks.
- [ ] Confirm the Next.js public-user flow can run a consent check with at least one cited chunk.
- [ ] Decide whether administrator uploads must persist. If yes, attach a persistent disk and
      initialize `REGBOT_STORE` from the runtime start command because Render disks are not
      available during build or pre-deploy steps.

No commit, tag, push, merge, or release publication is performed by this checklist.

## Dependency advisory applicability (2027-01-01)

`pypdf==7.2.0` fixes CVE-2026-150312 (memory use of crafted character maps), on top of the
eleven advisories published against 6.19.0 (fixed between 6.20.0 and 6.21.2), PYSEC-2026-4153
to PYSEC-2026-4160 (6.19.0) and the 6.16.1 fixes (PYSEC-2026-3910, PYSEC-2026-3911,
PYSEC-2026-3913). CI excepts no pypdf advisory.
The [XForm text-extraction advisory](https://github.com/py-pdf/pypdf/security/advisories/GHSA-763m-79hh-57f2)
is relevant to uploaded PDF processing, so it is fixed rather than excepted.

As of 2027-01-01 upstream lists seven more advisories that affect 7.2.0 and that the audit
databases do not carry yet. 7.4.2 fixes six of them;
[GHSA-rvrg-hgq3-7xhv](https://github.com/py-pdf/pypdf/security/advisories/GHSA-rvrg-hgq3-7xhv)
needs 7.5.0, which is not released. 7.4.2 also removes `_layout_mode_fonts`, which the
space-width correction in `src/regbot/ingestion.py` overrides, so 7 of the 38 corpus PDFs fail
to load. Adapt the loader before that upgrade, then rebuild the store and run the benchmark:
pull-request CI does neither.

Chroma 1.5.9 remains affected by the following HTTP-server advisories. These are
applicability exceptions, not claims that the dependency is patched:

| Advisory | Vulnerable surface | Why it is not exposed here |
| --- | --- | --- |
| PYSEC-2026-311 | Separately exposed Chroma FastAPI server | Render starts `src.api.app`, not Chroma's server. |
| PYSEC-2026-3813 | Server tenant/database authorization | RegBot uses only an in-process `PersistentClient`; no tenant-management API is exposed. |
| PYSEC-2026-3814 | Server collection-update model configuration | RegBot computes and supplies embeddings; its API accepts no embedding-function/model configuration. |
| PYSEC-2026-3815 | Server cross-tenant collection authorization | No Chroma HTTP endpoint or remote tenant API is started or proxied. |

Sources: [upstream report](https://github.com/chroma-core/chroma/issues/7588),
[upstream fix PR](https://github.com/chroma-core/chroma/pull/7602), and
[model-configuration advisory](https://www.hiddenlayer.com/sai-security-advisory/2026-06-chromadb-5).
Reassess these exceptions before enabling Chroma's HTTP server, accepting caller-supplied
collection configuration, or changing the embedded-store architecture. The exact audit
command and exception IDs are maintained in `.github/workflows/ci.yml`.

orjson 3.13.0 and Pillow 13.0.0 are the latest releases and have no fixed version for the
following advisories. RegBot imports neither package, and a traced ingest, retrieval and
unit-test run made no orjson call. These are also applicability exceptions, to be removed
when a patched release is available:

| Advisory | Vulnerable surface | Why it is not exposed here |
| --- | --- | --- |
| PYSEC-2026-4403 | `orjson.loads()` key-cache collisions | orjson is installed for Chroma, which imports it only in its HTTP client and server modules; RegBot uses neither. API requests are parsed by FastAPI with the standard `json` module. |
| PYSEC-2026-4404 | `orjson.dumps()` buffer overflow for lists | Same: no RegBot response or store write is serialized with orjson. |
| PYSEC-2026-4405 | `orjson.loads()` of a released `memoryview` | Same: no RegBot code path passes a buffer to orjson. |
| PYSEC-2026-4406 | `orjson.dumps()` out-of-bounds write for nested arrays | Same as PYSEC-2026-4404. |
| CVE-2026-137940 | Pillow `ImageMath` integer divide/modulo crash | Pillow is installed for Streamlit; RegBot performs no `ImageMath` operation and accepts only PDF and text uploads. |
