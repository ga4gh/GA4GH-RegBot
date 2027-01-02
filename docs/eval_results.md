# Retrieval Evaluation Results — GSoC 2026 Phase 2

Metric definitions and procedure: [`DESIGN.md` §4.2](DESIGN.md). Harness:
[`src/regbot/evaluation.py`](../src/regbot/evaluation.py). Gold set:
[`examples/eval/gold_ga4gh.yaml`](../examples/eval/gold_ga4gh.yaml).

Reproduce:

```bash
python -m src.main ingest-manifest --reset
python -m src.main benchmark --gold examples/eval/gold_ga4gh.yaml \
  --label corpus-v0.6 --min-provision-recall 0.90
```

> **Status:** the gold set was drafted by the contributor and is **not yet mentor-reviewed**.
> The current 85-document / 8,019-chunk run is an engineering regression baseline, not an
> independently validated benchmark or a legal-quality claim. Independent review remains pending.

---

## 0. Current deployment-aligned engineering baseline (2027-01-01)

pypdf **7.2.0** fixes CVE-2026-150312 (memory use of crafted character maps), which affects
every earlier release and stopped the CI dependency audit. It also changes plain extraction. A
text move that no text follows no longer breaks the line (py-pdf/pypdf#4432; undoing only that
change brings the old output back), so four GA4GH policies that 6.21.4 extracted one word per
line (COVID-19 responsible sharing, diversity in datasets, genetic discrimination, genomic
newborn screening) now read normally and are no longer re-extracted in layout mode. Word gaps
are also measured better, so fewer words are split.

The loader now drops spaces at line ends. Layout cleanup already did; plain mode kept them, and
they count towards the 900-character chunk window although they are invisible: 37% of non-empty
lines ended in one under 6.21.4 and 44% under 7.2.0. The upgrade needs this step:

| Loader | Chunks | Provision recall@8 | Chunk recall@8 | MRR@8 | Hit rate@8 |
|---|---:|---:|---:|---:|---:|
| 6.21.4 (previous baseline) | 8,053 | 0.9102 | 0.7110 | 0.5992 | 0.8537 |
| 7.2.0 alone | 8,051 | **0.8992**, below the floor | 0.7082 | 0.5878 | 0.8537 |
| 7.2.0, line ends trimmed (current) | 8,019 | 0.9053 | 0.7346 | 0.5951 | 0.8780 |
| 6.21.4, line ends trimmed (control) | 8,022 | 0.9102 | 0.7395 | 0.6030 | 0.8780 |

With 7.2.0 alone, the line-end spaces leave a short tail chunk on page 23 of the
newborn-screening tool that pushes a GDPR provision out of the top 8 for q09. Trimming restores
it, and the control shows that trimming also helps without the upgrade, so it is not fitted to
that query.

The loader's output for all 38 corpus PDFs was compared between the two baselines. Ignoring
whitespace, 1,285 of 1,342 pages hold the same characters in the same order. On those pages 2,255
spaces are gone (`incarcerati on` → `incarceration`, `subjects , etc.` → `subjects, etc.`) and
710 are new, 96% of them between words that ran together in the diversity policy and the
large-scale consent clauses. The other pages differ in the reading order of tables and footnote markers, in
bullets, zero-width characters and one header line that were missing before, and in one repeated
footer that is now stripped from every page. Run-on tokens of 20+ letters fall from 39 to 30.

A clean rebuild ingested **85 documents / 8,019 chunks** (6,475 primary, 1,534 translation,
10 summary) with no missing files or errors. Chunks of text sources are unchanged; ids of PDF
chunks shift with the new boundaries (7,288 of 8,053 ids are kept). Gold v0.9 resolved **56/56
anchors**; all **41 queries** scored. Per-query results, input hashes and installed versions:
[`benchmarks/2027-01-01.json`](benchmarks/2027-01-01.json), recorded on Python 3.11.14, CPU.

| k | Provision recall | Chunk recall | Precision@returned | MRR | Hit rate |
|---:|---:|---:|---:|---:|---:|
| 1 | 0.5240 | 0.2970 | 0.4146 | 0.4146 | 0.4146 |
| 3 | 0.7850 | 0.6375 | 0.3008 | 0.5772 | 0.7805 |
| 5 | 0.8528 | 0.6708 | 0.2049 | 0.5870 | 0.8293 |
| 8 | 0.9053 | 0.7346 | 0.1494 | 0.5951 | 0.8780 |

Provision recall@8 is 0.0049 lower, all of it from q29. 6.21.4 put a space before a comma on two
pages of the Japanese guidelines; without it the unchanged gold phrase also matches pages 24 and
29. The three pages found before (22, 26, 27) are still in the top 8 and page 24 joins them, but
page 29 does not, so the query scores 4/5 instead of 3/3. Two queries improve: the gold passage
of q06 moves from rank 6 to 3, and that of q19, missed before, is at rank 6. The gold passage of
q41 drops from rank 1 to 2, which lowers hit rate and MRR at k = 1.

Two independent benchmark processes returned identical JSON; the `0.90` floor passed and
the negative control `0.906` failed as expected. The gold set is unchanged. This remains a
contributor-labelled engineering baseline, not independent relevance validation.

### Previous rebuild (2026-10-29, pypdf 6.21.4)

pypdf **6.21.4** closes the eleven advisories published against 6.19.0 (fixed between 6.20.0
and 6.21.2). From 6.20.0, layout mode measures the gap between two text runs against a space
width scaled into page space (py-pdf/pypdf#4128). The Singapore statutes set their text in
composite Identity-H fonts that have no space glyph, and pypdf takes such a font's space width
from whatever glyph has code 0x20 (a 722-unit "V" in the Human Biomedical Research Act), so
ordinary word gaps rounded to no space: the Act fell from 23,061 to 10,993 words and the PDPA
from 31,059 to 13,671. Under 6.19.0 the same wrong width was compared with an unscaled gap and
over-spaced, which the layout cleanup collapsed back to single spaces; reverting #4128's one
line in 6.21.4 restores 6.19.0's output for all five statutes. The loader now gives these fonts
pypdf's 250-unit default space width in layout mode, so a gap of 0.125 em or more becomes a
space. Across the five statutes, gaps between glyphs of one word stay below 0.09 em and gaps
between words start at 0.18 em.

The loader's output for all 38 corpus PDFs was hashed under both releases: 29 are
byte-identical, and the corpus holds 39 run-on tokens of 20+ letters under each. The four
statutes that differ (the Health Information Act, the Human Biomedical Research Act, the PDPA
and the tissue-banking regulations) differ only where 6.19.0 was wrong: possessives after a
final "r" are rejoined (`donor ’s` → `donor’s`), page numbers split as `10 0` come out whole,
and the Health Information Act loses 85 margin line numbers that 6.19.0's widened layout
columns had hidden from the line-number cleanup. The restricted-research regulations are
byte-identical. The other five differences come from pypdf: the Japanese research-ethics
guidance, also extracted in layout mode, gains a space between kanji and half-width numerals
(`第 18`; reverting #4128 alone restores the 6.19.0 text), and four plain-mode files pick up
pypdf's own fixes (`Implementat ion` and `3– 5` rejoined, glyph names such as `/uni2713`
decoded to ✓, some wrapped lines joined with a space). The Human Biomedical Research
Regulations 2017 keep 24 run-on section headings (`Declarationofcompliance`) under both
releases, because their plain extraction stays below the 5-per-mille trigger.

That rebuild ingested **85 documents / 8,053 chunks** (6,503 primary, 1,540 translation,
10 summary) with no missing files or errors. Every chunk id matches the 2026-10-16 store; 156
chunk texts changed, all in the eight ingested documents above (the corpus ingests the privacy
policy's text export, not its PDF). Gold v0.9 resolved **56/56 anchors**; all **41 queries**
scored. Every metric at every k is identical to 2026-10-16, and only q11 and q19 reorder
ranks 6–8 among the same chunks. Per-query results, input hashes and installed versions:
[`benchmarks/2026-10-29.json`](benchmarks/2026-10-29.json), recorded on Python 3.11.14, the
CI version (the 2026-10-16 run used 3.12.15).

| k | Provision recall | Chunk recall | Precision@returned | MRR | Hit rate |
|---:|---:|---:|---:|---:|---:|
| 1 | 0.5028 | 0.3246 | 0.4390 | 0.4390 | 0.4390 |
| 3 | 0.7671 | 0.6318 | 0.2927 | 0.5813 | 0.7561 |
| 5 | 0.8301 | 0.6602 | 0.1951 | 0.5911 | 0.8049 |
| 8 | 0.9102 | 0.7110 | 0.1433 | 0.5992 | 0.8537 |

Two independent benchmark processes returned identical JSON; the `0.90` floor passed and
the negative control `0.911` failed as expected.

### Previous rebuild (2026-10-16, pypdf 6.19.0)

pypdf **6.19.0** (eight advisories against 6.16.1, PYSEC-2026-4153 to -4160) changed plain
text extraction for eleven corpus PDFs. Three GA4GH policies (COVID-19 responsible sharing,
genomic newborn screening, diversity in datasets) came out one word per line, after which
the running-header stripper would have deleted every common word recurring on most pages;
the Singapore statutes came out with collapsed word spacing (`Anorganisationmustnottransfer…`),
the failure previously seen only in the Health Information Act under 6.16.1, which made two
gold anchors unresolvable. The loader now decides the extraction mode from the text itself —
a document whose plain extraction is at least 60% single-token lines, or at least 5 per
thousand alphabetic tokens of 24+ letters, is re-extracted in layout mode — so the decision
no longer depends on the installed pypdf release. Layout-mode output for the affected files
is identical between 6.16.1 and 6.19.0. The running-header stripper also no longer treats a
lone lower- or title-case word as furniture.

That rebuild ingested the same **85 documents / 8,053 chunks**; 7,349 chunk ids were
unchanged from the 8,078-chunk store, the differences being the eleven re-extracted PDFs (the
diversity policy, whose 6.16.1 plain text had collapsed spacing in 16% of its tokens, became
clean). Gold v0.9 resolved 56/56 anchors, and every metric at every k matched the 2026-09-20
run except chunk recall@3 (0.6440 → 0.6318) and the k = 1/3 provision-recall figures, which
returned to the poster baseline's values; the table above is unchanged from that run. Per-query
results, input hashes and installed versions:
[`benchmarks/2026-10-16.json`](benchmarks/2026-10-16.json).

---

## 0a. Previous 8,078-chunk baseline (2026-09-20, pypdf 6.16.1)

A clean rebuild with pypdf **6.16.1** and the current application requirements ingested
**85 documents / 8,078 chunks** (6,528 primary, 1,540 translation, 10 summary), with no
missing files or ingestion errors. The unchanged gold v0.9 resolved **56/56 anchors**;
all **41 queries** were scored and none skipped. Machine-readable per-query results,
input SHA-256 hashes and actual installed versions are in
[`benchmarks/2026-09-20.json`](benchmarks/2026-09-20.json).

| k | Provision recall | Chunk recall | Precision@returned | MRR | Hit rate |
|---:|---:|---:|---:|---:|---:|
| 1 | 0.5272 | 0.3246 | 0.4390 | 0.4390 | 0.4390 |
| 3 | 0.7915 | 0.6440 | 0.3008 | 0.5813 | 0.7561 |
| 5 | 0.8301 | 0.6602 | 0.1951 | 0.5911 | 0.8049 |
| 8 | 0.9102 | 0.7110 | 0.1433 | 0.5992 | 0.8537 |

Two independent benchmark processes returned identical JSON results. The production
engineering floor `--min-provision-recall 0.90` passed; the negative control `0.911`
failed as expected. Empty or skipped query sets and any unresolved anchor also fail;
threshold arguments must be finite values in [0, 1].

### Why the snapshot changed

The deployed 8,112-chunk snapshot and the historical 8,081-chunk poster snapshot used
different PDF extraction behavior. With the current pypdf plain extractor, the Singapore
HIA opening became `AnActtoprovide...`, preventing front-matter detection and collapsing
words inside a gold-labelled provision. The corrected loader recognizes that specific
statutory extraction failure and uses layout-derived spacing for the affected PDF.
It removes only confirmed margin line-number runs, then applies the existing front-matter
and running-header cleanup. The original PDF and gold labels are unchanged. This is an
extraction repair, not a label adjustment to improve scores.

The current snapshot is **8,078 chunks**, and MRR@8 is **0.5992**. The poster's 8,081 chunks
and MRR@8 0.5945 remain the historical result below; provision recall@8 (0.9102) and chunk
recall@8 (0.7110) are unchanged. Do not mix counts or metrics between these snapshots.
This remains a contributor-labelled engineering baseline, not independent relevance or
legal-quality validation. Linux CI and the deployed service must use the same source
revision and requirements; the recorded local run used Python 3.12.12 on macOS, CPU.

---

## 0b. Historical 8,081-chunk poster baseline

Run on 2026-08-10 against manifest v0.6 and gold v0.9:

| | |
|---|---|
| Corpus | **85 documents / 8,081 chunks** — 6,531 primary / 1,540 reference translations / 10 summary chunks |
| Gold set | **41 queries / 56 anchors**; 41 scored, 0 skipped, **0 unresolved anchors** |
| Embeddings | `sentence-transformers/all-MiniLM-L6-v2`, exact cosine |
| Fusion | Scope-local BM25 + dense reciprocal-rank fusion (`max`) |
| Environment | Python 3.12.12; historical local environment. The requirements hash below identifies the file, not the installed environment. The September poster rerun used pypdf 6.10.2, Chroma 0.5.23, sentence-transformers 2.2.2, transformers 4.36.2 and NumPy 1.26.4. |

Snapshot fingerprints (SHA-256) make the run inputs independently identifiable:

- code baseline: `24a0dadd8a3c91ce99853d8fc42e6059dae0310b`;
- checked-in store manifest: `edcf0880ff22316cca787857c4c4e01e12cfb89373f3bf1bacfabaf5ae1fedc3`;
- corpus inventory: `626372f080bf606525f2f94957185a8d601312d8b89a207e39b90d8c4571b297`;
- gold v0.9: `d6e46bb0cb9681cf8299a2f0ae93a53af0bd8c8eaf9580bc773fa0248e12f5be`;
- application requirements: `39a41ac200d99cfb4ac5e73021b24696cad9d3cf18111d1821350680f9da65d5`.

| k | Provision recall | Chunk recall | Precision@returned | MRR | Hit rate |
|---:|---:|---:|---:|---:|---:|
| 1 | 0.5028 | 0.3246 | 0.4390 | 0.4390 | 0.4390 |
| 3 | 0.7671 | 0.6196 | 0.2927 | 0.5732 | 0.7317 |
| 5 | 0.8057 | 0.6358 | 0.1902 | 0.5829 | 0.7805 |
| 8 | **0.9102** | **0.7110** | **0.1433** | **0.5945** | **0.8537** |

### Reproducibility evidence

Three independent benchmark processes against the checked-in store returned identical
aggregate metrics, per-query rankings, and scores. A fourth run after a clean 85-document
`ingest-manifest --reset` into a new store was also bit-for-bit identical and resolved all
56 anchors. The clean rebuild reported 85 ingested documents, zero missing files, and zero
ingestion errors. This verifies repeatability of the engineering baseline; it does not
replace independent relevance assessment.

### CI threshold decision

The scheduled workflow gates **macro provision recall@8 at 0.90**. This metric is preferred
to chunk recall because a provision remains the same when an equivalent source is split into
a different number of overlapping chunks. The observed margin is 0.0102. Given this gold
set's denominators, losing the sole provision for any one single-provision query lowers the
macro score by about 0.0244 and therefore fails the gate, while a small boundary movement in
one multi-provision query can remain within tolerance. A negative-control run at threshold
`0.911` exited non-zero as expected.

Any unresolved anchor now fails `benchmark` independently of the metric threshold. This
prevents a stale or partially stale gold set from appearing to pass after silently dropping
labels. The `0.90` value is an **engineering regression floor**, not a release-quality
performance assertion; it should be revisited after mentor review changes labels.

For comparison, the earlier 51-document run scored provision recall@8 0.909, chunk
recall@8 0.724, and MRR@8 0.650. Expanding the candidate corpus preserved provision-level
coverage while reducing fragment recall and first-hit rank, which is expected when more
topically similar sources compete for eight result positions.

---

## 1. Historical 51-document setup

| | |
|---|---|
| Corpus | 4,416 chunks / 51 documents — 3,211 primary / 1,190 reference translations / 15 summary chunks (see §4k) |
| Gold set | v0.8 — 41 contributor-labelled queries, 0 skipped |
| Embeddings | `all-MiniLM-L6-v2`, cosine |
| Fusion | Reciprocal rank fusion over dense + BM25 |
| Date | 2026-08-09 |

**Headline: provision-level recall@8 = 0.909, chunk-level recall@8 = 0.724, MRR@8 = 0.650, over a 51-document corpus in which six regional jurisdictions carry full text (§4k).** Sections 2, 3 and 3b
report the earlier paraphrase corpus, which scored higher for reasons §4b explains; they are
kept because the tuning conclusions drawn there still hold. §4 and §4b document what changed
and why the number fell.

**Why anchors instead of chunk ids.** Chunk ids include a SHA-256 content fingerprint and
still change when a source is revised or chunking changes. Gold labels are therefore
`(document_id, contains)` anchors resolved against the live manifest at benchmark time.
Anchors that match nothing are reported as
`unresolved_anchors`, and a query whose anchors all fail is **skipped, not scored** — a
stale gold set fails loudly instead of silently inflating recall.

**Precision denominators.** `precision@k` divides by the number of results actually
returned, not by `k`. With a jurisdiction filter active, retrieval legitimately returns
fewer than `k` candidates (e.g. 3 for `TW`), and dividing by `k` would score that as a
precision failure. Each row records `returned` so the denominator is auditable. This choice
has a downside of its own, so `precision_fixed@k` is also reported with `k` as the
denominator. On the current run, both precision@8 variants are 0.140 because all queries
returned eight results.

---

## 2. Candidate-pool sweep

Both pools feed RRF; the sweep varies how many candidates each retriever contributes.

Re-run on the deterministic retriever (§5), 22-document corpus, gold v0.2. Every figure
below is reproducible.

| Config | R@1 | R@3 | R@5 | **R@8** | MRR@8 | P@8 |
|--------|-----|-----|-----|---------|-------|-----|
| `sem=24 bm25=24` (original default) | 0.366 | 0.689 | 0.702 | 0.806 | 0.872 | 0.448 |
| `sem=48 bm25=48` | 0.366 | 0.647 | 0.723 | 0.806 | 0.882 | 0.448 |
| `sem=128 bm25=128` (full corpus) | 0.366 | 0.647 | 0.723 | 0.806 | 0.882 | 0.420 |
| `sem=48 bm25=12` (dense-weighted) | 0.366 | 0.709 | 0.723 | 0.786 | **0.889** | 0.438 |
| `sem=24 bm25=64` | 0.366 | 0.647 | 0.702 | 0.820 | 0.872 | 0.445 |
| `sem=8 bm25=64` | 0.324 | 0.689 | **0.737** | 0.855 | 0.840 | 0.465 |
| `sem=12 bm25=96` | 0.324 | 0.689 | 0.723 | 0.834 | 0.840 | 0.441 |
| **`sem=12 bm25=48` (adopted)** | 0.324 | 0.689 | 0.723 | **0.876** | 0.840 | **0.490** |

**Adopted: `sem=12, bm25=48`** — best recall@8 (by 2.1 points over the next config) and
best precision@8. It beats the original 24/24 default by **7 points of recall@8**. This
matches the DESIGN §2.3 rationale for keeping BM25 in the loop: statutory text turns on
rare exact terms ("pseudonymisation", "Recital 33", "Section 33"), which lexical matching
handles better than a 384-dim general-purpose embedding.

**There is a real trade-off, which measurement noise had previously hidden.** Every
lexical-weighted config scores *lower* on R@1 (0.324 vs 0.366) and MRR@8 (0.840 vs
0.872–0.889) than the dense-weighted ones. Dense retrieval is better at putting *one* good
chunk first; lexical weighting is better at finding *more* of them. `sem=48 bm25=12` has
the best MRR in the table and the worst recall@8.

The choice follows from what the output is for: RegBot's report feeds a DPO/IRB/DAC
checklist, where a reviewer reads the whole top-k list and a missed clause is the costly
error. Recall is the primary metric per DESIGN §4.2. A product optimised for a
single-answer chat response would reasonably choose the opposite.

Defaults live in [`config.py`](../src/regbot/config.py), overridable via
`REGBOT_SEMANTIC_CANDIDATES` / `REGBOT_BM25_CANDIDATES`.

### Depth sweep

| k | Recall@k | Precision@k | MRR@k |
|---|----------|-------------|-------|
| 8 | 0.876 | 0.490 | 0.840 |
| 12 | 0.886 | 0.361 | 0.840 |
| 16 | 0.886 | 0.332 | 0.840 |
| 20 | 0.886 | 0.314 | 0.840 |

Recall saturates at k=12 while precision decays monotonically. **`top_k=8` stays the
default**: going deeper buys ~1 point of recall at a 13-point precision cost, and every
extra chunk is more text a DPO/IRB reviewer has to read.

---

## 3. Adopted configuration

`sem=12, bm25=48, top_k=8`, exact dense ranking, on the full 22-document corpus, gold v0.2.

**recall@8 = 0.876, precision@8 = 0.490, MRR@8 = 0.840, recall@5 = 0.723.**

Reproducible bit-for-bit: three consecutive runs of `python -m src.main benchmark` return
identical figures. That was not true before §5.

### Reading the results

**Jurisdiction-filtered queries score 1.00 across the board.** The filter cuts the
candidate space to 3–4 chunks, so retrieval is nearly trivial once scoping works. This
validates the Phase 1 jurisdiction metadata, but these six queries should **not** be read
as evidence of retrieval quality — they mostly measure that the filter works. The
unfiltered queries are the real test.

**Remaining weaknesses**, both unfiltered and sharing one root cause:

- **q11-reidentification (R@8 = 0.50, MRR = 0.25)** — the worst result. The query
  ("attempt re-identification of anonymized data") is semantically close to a large block
  of generic privacy/security prose, which crowds out the specific FRS prohibition
  ("Forego any attempt to re-identify anonymized data") down to rank 6.
- **q10-broad-consent-validity (R@8 = 0.43)** — gold spans 7 chunks across the broad-consent
  brief and its legal-basis counterpart; the top-8 saturates on the first document.

Both are **multi-chunk topic coverage** failures: gold spread across several overlapping
chunks, where the top-8 locks onto one facet. MRR stays high (0.840) because the *first*
hit is usually correct — the system is good at finding *a* relevant clause and weaker at
finding *all* of them. For output that feeds a DPO/IRB checklist, complete topic coverage
matters more than the top hit, so this is the priority for further work.

---

## 3b. Two ranking heuristics, measured and rejected

An earlier draft of this document recommended **per-document diversification** (cap chunks
per document in the fused list) as the targeted fix for the multi-chunk gap. Inspecting the
actual rankings **refuted that recommendation before it was implemented**, and the
correction is worth recording.

For q10, the top three results are already all from the correct gold document, and the
fourth gold chunk *of that same document* sits at rank 13. Capping per document would push
it further down. The retriever was not under-diversifying — if anything the opposite.

Both the rejected idea and its inverse were then measured against the deterministic
baseline:

| Config | R@3 | R@5 | R@8 | MRR@8 | P@8 |
|--------|-----|-----|-----|-------|-----|
| **exact RRF (adopted)** | 0.689 | 0.723 | **0.876** | 0.840 | 0.490 |
| sibling boost α=0.05 | 0.716 | 0.779 | 0.848 | 0.861 | 0.479 |
| sibling boost α=0.10 | 0.689 | **0.834** | 0.848 | **0.861** | 0.479 |
| sibling boost α=0.25 | 0.702 | 0.779 | 0.820 | 0.850 | 0.458 |
| diversify cap=2/doc | 0.510 | 0.531 | 0.683 | 0.840 | 0.490 |
| diversify cap=3/doc | 0.689 | 0.723 | 0.876 | 0.840 | 0.524 |

"Sibling boost" adds `α ×` the summed RRF score of a chunk's parent document, on the theory
that if several chunks of a document rank highly, its other chunks are likely relevant too.

**Neither was adopted:**

- **Diversification is harmful.** `cap=2` costs 19 points of recall@8 (0.876 → 0.683).
  `cap=3` and `cap=4` are recall-neutral. The original recommendation was wrong.
- **`cap=3`'s precision gain (0.490 → 0.524) is largely an artefact of our own metric.**
  Capping can return fewer than 8 results, and precision@k divides by results returned
  (§1). Finding the same gold in a shorter list mechanically raises precision. That is not
  a real quality improvement.
- **Sibling boost is a trade, not a win.** α=0.10 buys 11 points of recall@5 and 2 points of
  MRR, and pays 2.8 points of recall@8. Defensible if you optimise for what a reviewer sees
  first — but it is a genuine trade-off, not a free gain.

With 12 self-labelled queries, a 2–3 point difference is roughly one chunk moving in one
query. Tuning a ranking heuristic against that would be fitting noise. The measured gain
this phase came from **fixing non-determinism** (§5) — a principled correctness fix — not
from a ranking heuristic. Sibling boost is worth revisiting once the gold set is
mentor-reviewed and larger; the experiment script is reproducible from this table.

---

## 4. What corpus growth did to the numbers

Mid-phase the corpus went from 13 to 22 documents (the nine entries that were listed in
`corpus_manifest.yaml` but had never been ingested). Re-running the same harness produced
the single most useful result of this phase:

| Run | Corpus | Gold | R@8 | MRR@8 | P@8 |
|-----|--------|------|-----|-------|-----|
| A | 13 docs / 91 chunks | v0.1 | 0.886 | 0.938 | 0.434 |
| B | 22 docs / 128 chunks | v0.1 (stale) | 0.828 | 0.778 | 0.417 |
| C | 22 docs / 128 chunks | v0.2 (relabelled) | 0.855 | 0.840 | 0.479 |

**A → B: recall appeared to drop 6 points.** Inspecting the actual rankings showed most of
that was *not* a retrieval regression. The newly ingested documents include briefs written
specifically on existing query topics — `gdpr-international-transfers` for q03,
`gdpr-withdrawal-consent` for q01 — which retrieval correctly ranked first and the stale
gold set scored as misses. Two of the three apparent regressions were labelling artefacts.

**B → C: relabelling recovered recall to 0.855 and raised precision to 0.479** (its best
value in any run — correct retrievals stopped being counted as noise).

**C is still below A, and that gap is real.** More documents on overlapping topics means
more genuine competitors per query. The 0.886 from run A was partly an artefact of a corpus
too small to contain distractors. Run C is the honest number.

The operational lesson, which matters more than any single score: **a gold set is only
valid against the corpus it was written for.** Growing the corpus silently invalidated it,
and the failure mode was a metric that looked like a code regression. `benchmark` should be
re-run and the gold set re-reviewed on every corpus change — worth encoding as a checklist
item before the CI gate is switched on.

---

## 4b. Moving to primary sources — the honest baseline

§6.3 listed "20 of 22 documents are contributor summaries" as the largest threat to
validity, and §7 predicted that replacing them would make recall **drop**. Both have now
been done and measured.

**What changed.** P0/P1 moved from contributor paraphrases to primary sources:

| | Before | After |
|---|--------|-------|
| Documents | 22 (2 primary / 20 summary) | 22 (14 primary / 8 summary) |
| Chunks | 128 | **689** |
| Primary-source chunks | ~48 (37%) | **658 (96%)** |
| Chunks with `section` | 42% | **78%** |

Sources: the consolidated GDPR text from the EU Publications Office (CELEX 32016R0679 —
all 99 Articles and the recitals, ~54,900 words), the GA4GH Privacy and Security Policy as
published (18pp), and the GA4GH Regulatory & Ethics Toolkit, DUO, MRCG and GDPR Brief pages
as published. `gdpr-legal-basis-without-consent` was dropped: the full GDPR text supersedes
that paraphrase (Articles 6, 9(2)(j), 89). P2 regional law remains contributor summaries by
design and is marked `content_type: summary`, surfaced as a red badge in both UIs.

**The gold set broke, loudly.** Every P0/P1 anchor pointed at paraphrase wording that no
longer exists. The harness skipped 2 queries outright and silently shrank the gold set of
several others — exactly the failure mode §4 was written about, and exactly why an
unresolvable anchor is reported rather than scored as a miss. Gold v0.3 re-anchors those
queries onto **operative provisions in the law itself** — Art. 7(3) for withdrawal, Art. 35
for DPIA, Art. 44/46 for transfers, Recital 33 for broad consent — so a relevance judgment
is now a judgment about the regulation rather than about the contributor's own wording.

**Result:**

| Corpus | Gold | R@1 | R@3 | R@5 | **R@8** | MRR@8 | P@8 |
|--------|------|-----|-----|-----|---------|-------|-----|
| paraphrases, 128 chunks | v0.2 | 0.324 | 0.689 | 0.723 | **0.876** | 0.840 | 0.490 |
| **primary, 689 chunks** | **v0.3** | 0.299 | 0.622 | 0.643 | **0.684** | 0.778 | 0.375 |

**Recall@8 fell 19 points.** That is the headline result of this phase, and it is the
number to trust. Three things drove it, and only one is a retrieval weakness:

1. **The vocabulary-overlap bias is gone.** Queries and paraphrases previously shared an
   author, so BM25 had an unearned edge — the effect §6.3 warned about. Real statutory
   language does not phrase things the way a query does: GDPR Art. 7(3) says "withdraw his
   or her consent at any time", never "withdrawal of consent in genomic data sharing".
2. **The corpus grew 5.4×**, so every query now has far more genuine competitors.
3. **GDPR is 68% of the corpus** (470 of 689 chunks) and floods unfiltered queries.
   q11-reidentification fell to 0.00: the GA4GH re-identification clauses are still there,
   but they no longer surface above 470 chunks of EU regulation.

The earlier 0.876 was substantially an artefact of a small corpus written in the same voice
as the queries. **0.684 over real law is the number the project should be judged on**, and
the one to improve against.

The most promising lever is now clear from cause 3: unfiltered queries over a
GDPR-dominated corpus. `framework` and `jurisdiction` metadata already exist on every
chunk — scoping a GA4GH-framework query away from 470 GDPR chunks is a filter change, not a
ranking change. That is the next experiment.

---

## 4c. Three targeted improvements, measured in sequence

§4b named unfiltered queries over a GDPR-dominated corpus as the next lever. Three changes
followed, each measured on its own so the attribution is clean.

| Step | R@1 | R@3 | R@5 | R@8 | MRR@8 | P@8 |
|------|-----|-----|-----|-----|-------|-----|
| primary corpus, sliding window, additive RRF | 0.299 | 0.622 | 0.643 | 0.684 | 0.778 | 0.375 |
| ① pre-filtering + max fusion | 0.299 | 0.601 | **0.684** | **0.726** | 0.785 | 0.368 |
| ② + section-aligned chunking | **0.533** | 0.635 | **0.709** | **0.733** | 0.785 | 0.231 |
| ③ + Taiwan official law | 0.449 | 0.552 | 0.626 | 0.638 | 0.701 | 0.200 |

### ① Filters now scope retrieval instead of truncating results

A latent bug: filters were applied *after* the top-N candidate cut, so a scoped query did
not search a smaller corpus — it searched the whole corpus and then deleted the results that
did not match. `_allowed_ids` now restricts the candidate universe first.

**The hypothesis this was meant to test was wrong.** §4b predicted q11-reidentification
failed because 470 GDPR chunks drowned it. Scoping to `framework=GA4GH` changed nothing —
still 0 of 4. Inspection showed the real cause: within GA4GH, six of the top eight came from
the 63-chunk Privacy and Security Policy, general privacy prose out-competing the FRS's one
specific prohibition. Enlarging the dense pool did not help either (the sweep is flat from
12/48 to 128/128).

The actual cause was **additive RRF**. The FRS prohibition ranked BM25 **#2** and dense
**#50**; chunks that were merely respectable in *both* channels out-scored it, because
summing rewards corroboration. Switching to `max` fusion — take the best single channel —
gained 4 points of recall@8 and 4 of recall@5. It costs rank-1 accuracy and MRR, the same
trade direction as the lexical-weighted pools and for the same reason. `REGBOT_FUSION=sum`
restores classic RRF.

### ② Section-aligned chunking

Chunks now break at heading boundaries, splitting only inside sections that exceed the size
cap. Straddling chunks fell from 146 of 689 to **15 of 763**, so a citation points at one
article instead of two unrelated obligations.

**Recall@1 jumped 0.299 → 0.533**, but read the precision column with care: P@8 fell to
0.231 largely as an artefact. The gold set is defined by *which chunks contain an anchor
phrase*, so re-chunking changes the gold set itself — several queries went from 2 gold
chunks to 1, which mechanically caps precision@8 at 1/8. **Recall figures are not strictly
comparable across chunking schemes.** The durable justification for this change is the
citation quality, not the metric.

### ③ Taiwan on official law — and why the other five are still summaries

Only Taiwan could be migrated. Of the six P2 jurisdictions:

| | Result |
|---|---|
| **TW** | ✅ MOJ official English text, both Acts, 198 articles, 207 chunks |
| SG, JP | ❌ the sites return a **table of contents only** — the Singapore file had zero occurrences of "shall not", the Japanese one had 109 collapsed-section markers. Ingesting a table of contents would pollute retrieval with structural headings that match query vocabulary and contain no rules, so both were discarded |
| HK, KR | ❌ single-page apps; the served HTML is a 7.5 KB shell |
| CN | ❌ no canonical official English text |

**q02 fell from 1.00 to 0.00**, and that is the most informative number in the table. §3
warned that the P2 queries scoring 1.00 were measuring the jurisdiction filter rather than
retrieval quality. With Taiwan on 3 summary chunks, any retrieval found the answer. With 207
chunks of real statute, the operative withdrawal provision (Human Biobank Management Act
Art. 8) sits at **rank 14** — just outside the top-8, behind genuine but less relevant
biobank provisions. The aggregate drop in step ③ is almost entirely this one query, and it
is a real measurement replacing a hollow one.

---

## 4d. Provision-level recall

§4c showed chunk-level recall is unstable under re-chunking: the gold set is defined by
*which chunks contain an anchor phrase*, so changing the chunker changes the gold set and
the numbers stop being comparable. It also asks the wrong question. A reviewer does not care
whether fragment 3 of Article 35 was retrieved; they care whether **Article 35 was found**.

`provision_keys` identifies a chunk by `document_id § section`, falling back to page and
then to the document. `provision_recall@k` is the fraction of gold *provisions* covered by
the top-k, regardless of which fragment surfaced. Pinned by `tests/test_evaluation.py`,
including the defining property: splitting one provision across more chunks must not change
the score.

| Metric | @1 | @3 | @5 | @8 |
|--------|----|----|----|----|
| chunk-level recall | 0.468 | 0.565 | 0.607 | 0.628 |
| **provision-level recall** | 0.569 | 0.639 | 0.660 | **0.729** |

Provision recall is 8 points higher because retrieval often surfaces *a* fragment of the
right rule while missing its siblings — which is a success, not a failure. Two queries show
the divergence clearly:

- **q09-dpia-trigger**: chunk 0.75 → provision **1.00**. Every relevant rule was found.
- **q12-duo-consent-codes**: chunk 0.33 → provision **1.00**. Same story.
- **q10-broad-consent-validity** moves the other way (0.57 → 0.33): its gold spans three
  distinct sections and only one was reached. Chunk recall was flattering it.

**A data-quality problem this exposed, and fixed.** The first run put
`gdpr-dpia-genomic-research § Further Reading` and `§ News — 2 Sep 2019` in q09's gold
provisions. Those are page furniture from the scraped GA4GH brief, not provisions — the
heading detector was treating the page's navigation `<h2>`s as sections, inflating the
provision count for every fetched HTML document (the GDPR and Taiwan statutes were clean).

`_is_page_furniture` now rejects a small set of navigation labels and anything date-shaped,
including the `News — 2 Sep 2019` pattern of a furniture label joined to a date. Provision
recall@8 rose from 0.715 to **0.729** once the phantom provisions stopped counting against
it. The filter is deliberately a short explicit list rather than a general classifier: it
must never reject a real heading, so `Article 35` and `Timing and structure` are pinned by
tests alongside the rejections.

**Both metrics stay reported.** Chunk recall still measures how much supporting text a
reviewer receives; provision recall measures whether the rule was found at all. The second
is the one to optimise, and the one that survives a change of chunker.

---

## 4e. q02 solved — a tokenizer problem, not a ranking problem

§4c left q02 as the clearest ceiling: the Taiwan withdrawal provision ranked 14th of 207
even with the jurisdiction filter on. Neither fusion nor chunking moved it. Comparing the
query's vocabulary against the provision's explained why in one line:

```
query   : Can participants withdraw ... what happens to retained samples?
Art. 8  : A Participant may ... withdraw ... the Operator shall destroy the
          biological specimens ...
shared content words: {withdraw}
```

**Statutes are written in the singular; questions are asked in the plural.** `tokenize`
did no normalisation, so `participants` and `participant` were unrelated terms, as were
`samples` and `sample`. BM25 had almost nothing to match on.

`fold_plural` folds regular plurals only, protecting `-ss`, `-us` and `-is` endings so
`process`, `status` and `analysis` survive. No verb or comparative stemming: an aggressive
stemmer collides distinct legal terms, and since the same function normalises both query
and corpus, a wrong fold corrupts both sides at once.

| Metric | @1 | @3 | @5 | @8 |
|--------|----|----|----|----|
| chunk-level recall | 0.468 → **0.496** | 0.565 → **0.649** | 0.607 → **0.690** | 0.628 → **0.739** |
| provision-level recall | 0.569 | 0.639 → **0.722** | 0.660 → **0.743** | 0.729 → **0.812** |

**q02 goes from 0.00 to 1.00**, and provision recall@8 gains 8 points overall — the largest
single improvement measured in this phase, from a dozen lines of tokenizer code. Eight of
twelve queries now reach 1.00 provision recall.

The lesson generalises beyond this corpus: for statutory retrieval, matching the register
of the source text matters more than the ranking function. Two ranking heuristics were
measured and rejected (§3b) and a fusion change bought 4 points (§4c); normalising number
agreement bought 8.

---

## 4f. The corpus is now reproducible

At that stage, `tools/fetch_corpus.py` rebuilt every then-indexed source from its publisher —
`--list`, `--only KEY`, `--check`, `--dry-run`. Previously the corpus was a set of opaque
files nobody could regenerate or audit.

**Every fetch is validated before it is written**, which encodes the §4c failure directly:
a target declares `must_contain` phrases and a `min_words` floor, and content that fails is
reported and *not written*. Given the Singapore table of contents that started this, the
check reports a missing operative phrase instead of silently adding navigation to the
corpus. `--check` re-validates what is already on disk; this initial pass covered 13
targets. The current 48-target result is reported in §4k.

---

## 4g. Multi-provision recall — a slot-allocation problem

After §4e, the four remaining weak queries all shared a shape: gold spanning several
provisions, with top-8 reaching one or two. Locating every missing provision in the full
ranking settled what kind of problem it was:

| Query | Missing provisions, by rank |
|-------|-----------------------------|
| q03 | Art. 44 at **34**, Art. 46 at **49**, recitals at **11** |
| q01 | FRS at **9**, GDPR Art. 7 at **14** |
| q10 | recitals at **29** |
| q11 | Consent Policy at **20** |

**Nothing was un-retrieved.** Every missing provision was in the ranking, just past the
cut. So this is not a matching failure, and not a ranking failure either — the ordering is
broadly right. It is a *slot allocation* problem: eight slots, and some were spent on a
second or third fragment of a provision already represented.

Two responses were measured:

| | provision@5 | provision@8 | chunk@8 | P@8 |
|---|---|---|---|---|
| baseline | 0.743 | 0.812 | 0.739 | 0.200 |
| deeper `top_k=12` | — | 0.854 | 0.801 | 0.186 |
| deeper `top_k=20` | — | 0.917 | 0.915 | 0.167 |
| **cap 2 fragments per provision** | 0.743 | **0.854** | 0.725 | 0.200 |
| cap 1 fragment per provision | **0.812** | 0.854 | 0.662 | 0.177 |

**Adopted: at most two chunks per provision.** It reaches the same provision recall as
showing 50% more results, at unchanged precision and with chunk recall essentially flat.
The justification is the product one: a reviewer working through a checklist wants the list
of distinct applicable rules, and a second fragment of an article already on the list costs
a slot a different rule could have used.

Note this is *not* the per-document diversification measured and rejected in §3b. That
capped by document and pushed away same-document gold; this caps by **provision**, which
only exists as a concept since §4d. Same instinct, different granularity, opposite result —
worth stating plainly, because the earlier rejection would otherwise look inconsistent.

`cap=1` is better still at k=5 (0.812) and is available via
`REGBOT_MAX_CHUNKS_PER_PROVISION=1`; it was not made default because dropping chunk recall
to 0.662 leaves a reviewer with less of each rule's text.

All four weak queries improved or held: q01 0.50 → 0.75, q03 0.25 → 0.50, q10 and q11
unchanged at 0.50. **Eight of twelve queries now reach 1.00 provision recall.**

---

## 4h. Corpus audit — reading the chunks one by one

Reviewing actual chunk text rather than aggregate metrics surfaced four defects, one of
them introduced by me. None had shown up in any score.

**1. PDF running headers were being ingested as body text.** Every page of the GA4GH
Consent Policy carries "CONSENT POLICY" as a header, which `pypdf` extracts inline. It
opened most chunks of that document, and one chunk consisted of *nothing but* the header:

```
'\u200b\nC\nONSENT\n P\nOLICY'      ← a 19-character chunk in the index
```

It polluted embeddings, inflated BM25 on a meaningless term, and could be selected as a
chunk's verbatim quote. `_running_lines` now detects short lines repeating on at least half
a document's pages and strips them; long repeated lines are kept, since body text may
legitimately repeat. 48 affected chunks, now 0.

**2. My own Taiwan extractor was corrupting the statute.** Splitting the page text on
`/Article \d+/` also fired on **cross-references inside a provision**:

```
"...referred to in Article 5, Paragraph 3 hereof shall apply..."
        ↓
Article 5                          ← fabricated heading
, Paragraph 3 hereof shall apply…  ← sentence fragment as its "body"
```

Articles 13 and 19 each appeared four times, real provisions were shattered, and the
`section` metadata attributed text to the wrong article. The MOJ page has proper structure —
`div.row` containing `div.col-no` and `div.col-data`, one row per article — so the extractor
now reads that and never guesses. This was a self-inflicted correctness bug that no metric
caught: q02 scored 1.00 while its corpus was corrupt.

**3. Taiwan's two Acts shared an article numbering space.** Both the Human Biobank
Management Act and the Personal Data Protection Act number from Article 1, so a provision
key of `tw-law § Article 8` was ambiguous. They are now separate documents
(`tw-biobank-act`, 31 articles; `tw-pdpa`, 66), which makes every provision key unique.

**4. 44 chunks were bare structural headings.** "Section 2 Information and access to
personal data" as a standalone chunk cites nothing a reviewer can use. A heading with no
body of its own now carries forward to lead the following block.

Plus web navigation ("Latest News", "Our products") and EUR-Lex file metadata
(`L_2016119EN.01000101.xml`) that the fetcher's boilerplate filter had missed.

| | before | after |
|---|--------|-------|
| chunks | 963 | **864** |
| chunks under 200 characters | 110 | **21** |
| bare-heading chunks | 44 | **0** |
| chunks carrying a PDF running header | 48 | **0** |
| Taiwan chunks | 207 (one document) | 135 (two Acts) |

The `after` column includes a second pass over the 26 short chunks the first one left. Two
were not content — a bare `9 Appendix 2` page label and the fetcher's own provenance line,
now written as a footer so it stops leading the document's first chunk — which took the
corpus to 864. The 21 that remain were each read and kept deliberately: real provision text,
footnotes, and bibliography entries from the FRS appendix.

Retrieval barely moved — provision recall@5 rose 0.743 → 0.787, @8 held at 0.846 — which is
the point worth recording: **none of these defects were visible in the metrics.** A cleaner
corpus mostly buys correct citations, and the Taiwan bug would have produced a confidently
mislabelled article reference in a report meant for regulatory review.

**Corpus balance is still uneven and that is expected**, not a defect: GDPR contributes 504
chunks and Taiwan 135 because those are the two jurisdictions on real statute, while
Singapore, Japan, Hong Kong, Korea and China are still ~5-chunk contributor summaries. The
imbalance is a direct measure of how much of the corpus has been migrated, and it will even
out only when the remaining five are replaced.

---

## 4i. The corpus tripled, and the regional scores collapsed

§4h closed with five of six P2 jurisdictions still on ~350-word contributor summaries. All
five now carry full text, and the GA4GH set gained four publications its own Toolkit page
names but the corpus never had.

| | before | after |
|---|--------|-------|
| documents | 23 | **40** |
| chunks | 864 | **3,287** |
| summary chunks | 38 | **15** |
| jurisdictions on full text | TW | **TW, SG, HK, KR, CN, JP (partly)** |

**What was added.** GA4GH: the Ethics Review Recognition Policy, the DACReS policy, the
Data Security Infrastructure Policy, and five of the six Consent Toolkit clause sets.
Singapore: PDPA, HBRA and the Health Information Act 2026, from AGC. Hong Kong: the PDPO
and both PCPD cross-border guidance notes. Korea: the Bioethics and Safety Act and PIPA.
China: the HGR Regulation, its Implementation Rules, PIPL and the Data Security Law.
Japan: the current Ethical Guidelines.

Three of these were previously recorded as impossible. Hong Kong e-Legislation and Korea
KLRI were both listed in §4c as JavaScript shells. e-Legislation genuinely is one — but the
Privacy Commissioner publishes the Ordinance itself, and KLRI's `lawView.do` is only a
frameset wrapper whose iframe target is server-rendered. Singapore and Japan were recorded
as serving tables of contents; Singapore does, unless you ask for `ViewType=Pdf`.

**The gold set broke, loudly, again.** Three queries anchored on summary documents that no
longer exist, and were skipped rather than scored — §4b's mechanism doing its job a second
time. Gold v0.5 re-anchors them onto the statutes: HGR Implementation Rules Art. 9 for
q04, PDPO s.33's own "not yet in operation" remark for q05, PDPA s.26 for q08.

**Result, all 12 queries scored:**

| Corpus | Gold | R@8 | MRR@8 | P@8 | **provision R@8** |
|--------|------|-----|-------|-----|-------------------|
| 864 chunks | v0.4 | 0.713 | 0.667 | — | **0.846** |
| **3,287 chunks** | **v0.5** | 0.475 | 0.542 | 0.156 | **0.621** |

**Provision recall fell 22 points, and this is the §4c result repeating at scale.** There
q02 went 1.00 → 0.00 when Taiwan moved from 3 summary chunks to 207 of real statute, and
§3 had already warned that P2 queries scoring 1.00 were measuring the jurisdiction filter
rather than retrieval. Five more jurisdictions have now made that same transition at once.
Six of twelve queries still reach 1.00, including all four that the new statutes answer
directly (q04 China, q06 Japan, q07 Korea, q08 Singapore).

**One result is not a corpus-size effect, and it is the most interesting thing here.**
q02 fell from 1.00 to 0.00 although Taiwan's own documents did not change and the query is
filtered to `TW` — 134 chunks, exactly as before. Its gold provision now ranks **13**. The
cause is that **BM25 statistics are global while filtering is local**: the index is built
over the whole corpus, so adding Singapore, Hong Kong and Korean statutes changed the
document frequency of "withdraw", "participant" and "biobank", and that reordered results
inside a jurisdiction those documents can never be returned from.

That is a design question this benchmark has not had to face before. Scoped retrieval
arguably should score against the scoped subset, and the fix — computing BM25 over the
filtered candidate set — is contained. It is the next experiment, and it should be run
before reading anything else into the regional numbers.

**Known corpus-quality issue.** The Singapore PDFs carry their own tables of contents,
which are now indexed: `strip_before` only applies to the text extractors, not to PDFs.
Chunks like "PART 4 COLLECTION, USE AND DISCLOSURE ... Division 1 — Consent Section 13"
are exactly the pollution §4f was built to prevent, arriving by a route that check does not
cover. Also, pypdf renders Singapore's typography as "guilty of an of fence" and
"THE ST A TUTES", which costs BM25 some of those terms.

---

## 4j. Previous 40-document contributor-labelled baseline

The §4i issues are resolved in code and the rebuilt store. PDF ingestion removes recognized
statutory and dotted-leader front matter before chunking, repairs a deliberately narrow set
of audited `pypdf` word splits, and still strips running headers. The rebuild reduced the
store from 3,287 to **3,221** chunks; no indexed chunk contains `ARRANGEMENT OF SECTIONS`,
`of fence`, `re view`, `Resear ch`, or `ST A TUTES`.

Scoped BM25 now rebuilds document-frequency statistics inside the allowed jurisdiction or
framework rather than computing global scores and filtering afterwards. This restores the
Taiwan withdrawal provision from outside top-8 to rank 1. The gold set was expanded from
12 to **30** contributor-labelled queries, with zero unresolved anchors and coverage of
security controls, DAC process, ethics recognition, consent patterns, and all six regional
jurisdictions.

| k | Recall@k | Precision@returned | MRR@k | Hit@k | Provision recall@k |
|---|----------|--------------------|-------|-------|--------------------|
| 1 | 0.377 | 0.567 | 0.567 | 0.567 | 0.518 |
| 3 | 0.607 | 0.300 | 0.656 | 0.767 | 0.751 |
| 5 | 0.640 | 0.207 | 0.664 | 0.800 | 0.798 |
| 8 | **0.721** | **0.150** | **0.674** | **0.867** | **0.893** |

Candidate-pool checks at `(semantic, BM25) = (12,48), (24,48), (48,48), (12,96),
(24,96)` produced the same final metrics. Disabling the per-provision cap increased only
chunk-fragment recall (0.675 → 0.697 on the pre-final labels) and did not improve provision
recall, so the review-oriented cap remains. A cross-encoder is not adopted: the final set
has no query with zero provision recall, and adding a model and latency is not justified by
the measured failure mode.

The gold set remains **not mentor-reviewed**. The numbers above are an internal,
reproducible baseline, not an externally validated performance claim.

---

## 4k. Targeted regional and GA4GH expansion

The next source audit added six reproducible full texts: EHDS (EU 2025/327), Japan APPI,
Taiwan's Human Subjects Research Act, Singapore's Tissue Banking Regulations, China's 2024
cross-border data-flow provisions, and China's Network Data Security Management Regulations
(effective 2025). All 43 fetch targets now pass full-text length and operative-phrase
validation. A second pass replaced the superseded GA4GH Privacy and Security Policy v1.0
with v2.0 and added five approved GA4GH products: the Clinically Actionable Results Policy,
Engagement Framework, Data Sharing Lexicon, Model DAA Clauses, and Genetic Discrimination
Position Statement. That benchmarked manifest contained 51 documents and its rebuilt store
contained 4,416 chunks; all 48 fetch targets in that snapshot passed validation. The later
scope-completion pass is recorded in [`CORPUS_SCOPE.md`](CORPUS_SCOPE.md) and is deliberately
not mixed into these historical benchmark measurements.

The first rebuild exposed an English-only assumption: `has_citable_content` counted only
Latin words, so one complete Chinese regulation produced zero chunks. CJK provisions now
pass a conservative character floor, and BM25 tokenises CJK runs as overlapping bigrams.
The two Chinese additions consequently produce 17 citable chunks, and both new Chinese gold
queries retrieve the expected provision at rank 1.

Gold v0.8 contains 41 contributor-labelled queries: six for the regional additions and five
for the new/current GA4GH products. All anchors resolve; none is skipped.

| k | Recall@k | Precision@returned | MRR@k | Hit@k | Provision recall@k |
|---|----------|--------------------|-------|-------|--------------------|
| 1 | 0.373 | 0.537 | 0.537 | 0.537 | 0.582 |
| 3 | 0.647 | 0.309 | 0.642 | 0.781 | 0.814 |
| 5 | 0.666 | 0.200 | 0.642 | 0.781 | 0.840 |
| 8 | **0.724** | **0.140** | **0.650** | **0.829** | **0.909** |

These remain contributor labels. The expansion improves source coverage and provision-level
recall, but does not remove the independent-review requirement.

---

## 5. The benchmark was not reproducible (and the fix)

Running `python -m src.main benchmark` three times with no changes produced **three
different scores**:

```
R@5=0.7024  R@8=0.8552  MRR@8=0.8333
R@5=0.7093  R@8=0.8413  MRR@8=0.8361
R@5=0.7024  R@8=0.8552  MRR@8=0.8333
```

At the time, a ±1.4-point swing in recall@8 made the candidate-pool sweep hard to trust:
the winning configuration beat the baseline by 4.2 points, only about three times the
noise. It also made `--min-recall` unusable as a CI gate, since a gate that fails at random
is worse than none. (§2 has since been re-run on the fixed retriever; the figures published
there are the deterministic ones.)

**Diagnosis.** Narrowed by elimination:

| Suspect | Result |
|---------|--------|
| Embedding model output | Stable — identical SHA across processes |
| BM25 scoring | Stable |
| Chroma dense query *within* one process | Stable across 5 repeats |
| Chroma dense query *across* processes | **Unstable** |

Only one of twelve queries (q09) was affected, and only at rank 8 — ranks 1–7 were
identical. The culprit was pool membership, not ordering: Chroma's **HNSW index is
approximate**, and the same query embedding returned different *tail* neighbours across
process starts. One chunk drifting in or out at position 12 of the dense pool changed the
fused top-8.

**Fix.** Two changes:

1. **Exact cosine ranking.** `HybridRetriever` loads all stored embeddings once and ranks
   by exact dot product instead of querying the ANN index. This costs nothing
   architecturally — the retriever already holds every chunk's full text in memory for
   BM25, so memory was already proportional to corpus size. At 128 chunks × 384 dims it is
   a few hundred kilobytes. Chroma remains the persistence layer. If embeddings cannot be
   loaded, the code falls back to the ANN query rather than failing.
2. **Deterministic tie-breaks.** Both dense ranking and RRF now sort by `(-score, chunk_id)`.
   Without it, equal scores order by dict insertion, so the ranking depended on upstream
   pool order rather than on relevance.

**Result — determinism and a genuine quality gain:**

| | R@5 | R@8 | MRR@8 | P@8 | Reproducible |
|---|-----|-----|-------|-----|--------------|
| ANN (before) | 0.702–0.709 | 0.841–0.855 | 0.833–0.836 | 0.479 | ❌ |
| Exact (after) | 0.723 | **0.876** | 0.840 | **0.490** | ✅ |

Recall@8 improved by ~2–3.5 points *because the approximate index had been silently
dropping true nearest neighbours*. The accuracy gain was a side effect; reproducibility was
the goal.

Pinned by `tests/test_retrieval.py`, which stubs the embedding matrix so CI needs no model
download.

§2 has been re-run on the fixed retriever and its numbers supersede the earlier noisy ones.
The original conclusion held and strengthened: the lexical-weighted config's advantage over
the old default grew from 4.2 to 7 points of recall@8 once the noise was removed.

---

## 6. Threats to validity

Stated plainly, because the numbers look better than the evidence supports:

1. **The gold set is self-labelled.** Written by the same contributor who tuned the
   retriever. Needs mentor review before it means anything externally.
2. **41 queries are still a small set.** The expansion covers all implemented scopes, but
   uncommon legal questions remain underrepresented. The adopted config is a reasonable
   default, not a settled universal result.
3. ~~**20 of 22 documents are contributor-authored summaries.**~~ **Addressed.** The final
   corpus has 3,211 primary chunks, 1,190 reference translations, and 15 contributor-summary
   chunks. Translation status still matters legally and is surfaced in both UIs.
4. **Anchors resolve more broadly than intended.** With 150-char chunk overlap, a phrase
   like `Recital 33` matches adjacent chunks, so some queries have larger gold sets than
   hand-specified (q10: 7 chunks from 3 anchors). This deflates recall slightly — a
   conservative bias, but not a deliberate one.
5. **No independent relevance assessor has checked the newly added labels.** Mechanical
   anchor resolution proves portability, not that the chosen provisions are exhaustive.

## 7. Next steps

- [ ] Mentor review of the gold set — the blocking item.
- [x] ~~Expand beyond 30 queries~~ — v0.9 has 41 queries and 56 anchors, all resolving
      against the rebuilt corpus.
- [x] ~~Revisit sibling boost / candidate pools~~ — larger pools did not change final
      metrics; provision diversity remains beneficial.
- [x] ~~Replace contributor summaries with primary statutory text~~ — done, §4b.
      Recall fell 0.876 → 0.684 as predicted.
- [x] ~~Filter scoping~~ and ~~heading-aware chunking~~ — done, §4c. The scoping hypothesis
      was wrong; max fusion was the actual fix.
- [x] ~~Provision-level recall~~ — done, §4d.
- [x] ~~q02 ceiling~~ — solved in §4e; it was a tokenizer problem (0.00 → 1.00).
- [x] ~~Filter page furniture out of headings~~ — done, §4d.
- [x] ~~Move the corpus fetchers into the repo~~ — done, §4f (`tools/fetch_corpus.py`).
- [x] ~~Multi-provision recall~~ — partly addressed in §4g (0.812 → 0.854).
- [x] ~~Scoped BM25 / PDF contents cleanup~~ — implemented and regression-tested (§4j).
- [x] ~~HK, KR, SG, JP full text~~ — publisher-issued sources are in the reproducible
      51-document corpus; translation status remains explicit.
- [x] ~~Re-run `benchmark` on the expanded corpus~~ — v0.9 against 85 documents:
      41/41 scored, 56/56 anchors resolved, provision R@8 0.9102.
- [x] ~~Wire the deterministic full benchmark into CI~~ — scheduled and manual runs enforce
      `--min-provision-recall 0.90`; stale anchors independently fail the command.
- [ ] After independent review, update labels as needed and reconfirm the engineering floor
      before making an externally validated performance claim.
- [x] ~~Report both precision denominators~~ — `precision@k` uses returned results and
      `precision_fixed@k` uses the requested k.
