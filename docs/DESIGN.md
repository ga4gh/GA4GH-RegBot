# Google Summer of Code — Design Document

## 1. Overview

**Problem.** Cross-border genomic research depends on fragmented, jurisdiction-specific frameworks. Researchers spend significant time locating the right clauses, institutional contacts, and accountability pathways across GA4GH guidance, REWS materials, GDPR-related briefs, and regional data-protection law.

**Product.** GA4GH-RegBot is an open-source, **AI-assisted regulatory navigation** tool. Researchers provide study materials—protocol excerpts, consent / data-use language, data-flow descriptions. RegBot retrieves applicable provisions from a **curated regulatory corpus** and returns a **structured navigation document** (clause-linked recommendations, citations, and—where metadata supports it—governance touchpoints).

**Boundary.** RegBot **does not** issue compliance decisions or approvals. It surfaces evidence for **human governance review** (DPOs, IRBs, Data Access Committees). It processes only regulatory texts and researcher-supplied documents—**no patient-level data**.

**Design principles**

| Principle | Implementation |
|-----------|----------------|
| Citation-grounded | Chunk-ID allow-list + token-overlap filter (see §3) |
| Fail safe | Low-confidence / weak retrieval → flag for human review, not forced answers |
| GA4GH fit | Complements REWS / Regulatory & Ethics Toolkit; does not replace committees |

**GSoC 2026 focus:** real corpus + `jurisdiction` metadata (§3), measured hybrid retrieval (§4), richer evidence in JSON reports, Streamlit polish. **Out of scope:** legal verdicts, hosted multi-tenant service, FHIR integration, public benchmark dataset, `pip` API (post-GSoC).

---

## 2. System Architecture

### 2.1 End-to-end flow

RegBot follows three layers aligned with the GSoC proposal—each targets a known failure mode of naive RAG on legal text.

```
  RESEARCHER INPUTS                    REGULATORY CORPUS
  (consent, DUL, protocol excerpts)    (GA4GH, REWS, GDPR briefs, regional law)
              │                                    │
              └──────────────┬─────────────────────┘
                             ▼
┌────────────────────────────────────────────────────────────────────────────┐
│ LAYER 1 — INGEST & INDEX                                                   │
│  PDF / TXT → parse → metadata-aware chunks → embed → persist               │
│  Chroma (vectors) + manifest.json (full text + metadata for BM25 / audit) │
└────────────────────────────────────────────────────────────────────────────┘
                             ▼
┌────────────────────────────────────────────────────────────────────────────┐
│ LAYER 2 — HYBRID RETRIEVAL                                                 │
│  Query (+ optional jurisdiction / category filter)                         │
│  Dense (SentenceTransformers) ∥ BM25 → RRF → top-k                         │
│  Scope-local IDF for filtered BM25; provision-aware result diversity      │
└────────────────────────────────────────────────────────────────────────────┘
                             ▼
┌────────────────────────────────────────────────────────────────────────────┐
│ LAYER 3 — GROUNDED GENERATION                                              │
│  LLM (Ollama default / OpenAI optional) → structured JSON                  │
│  [1] chunk_id allow-list → retry if hallucinated                             │
│  [2] token-overlap filter → drop / retry low-support rows                  │
│  [3] insufficient-evidence path → needs_human_review (Phase 3)             │
│  Fallback: keyword heuristic when LLM unavailable                          │
└────────────────────────────────────────────────────────────────────────────┘
                             ▼
              STRUCTURED NAVIGATION DOCUMENT (JSON + UI export)
              → human review by DPO / IRB / DAC
```

Low-confidence cases **escalate upward** in the diagram: weak retrieval or failed grounding should prefer `Unknown` / `needs_human_review` over speculative citations.

### 2.2 Module map

| Path | Role |
|------|------|
| `src/regbot/ingestion.py` | Parse PDF/txt, chunk, embed, write Chroma + `manifest.json` |
| `src/regbot/retrieval.py` | `HybridRetriever`: dense + BM25 + RRF; metadata filters |
| `src/regbot/fusion.py` | Reciprocal rank fusion |
| `src/regbot/compliance.py` | LLM JSON report, retries, offline fallback, follow-up Q&A |
| `src/regbot/grounding.py` | Allow-list audit, token overlap, normalization |
| `src/regbot/evidence.py` | Phase 3: `evidence[]` enrichment, quote selection, human-review escalation |
| `src/regbot/evaluation.py` | Phase 2: gold-set anchors, Recall@k / Precision@k / MRR |
| `src/regbot/study_type.py` | Lightweight routing hints (trial, biobank, cohort, genomic) |
| `src/main.py` | `RegBot` façade; CLI (`ingest`, `ingest-manifest`, `check`, `status`, `eval`, `benchmark`) |
| `src/api/app.py` | Role-protected FastAPI layer for the Next.js UI |
| `src/api/auth.py` | HMAC-signed HttpOnly sessions; `admin` / `viewer` enforcement |
| `src/streamlit_app.py` | Upload, analyse, export, exploratory chat on last retrieval |

### 2.3 Technology stack

| Layer | Choice | Notes |
|-------|--------|--------|
| Runtime | Python 3.11–3.13 (CI: 3.11) | See README for venv / deps |
| Embeddings | `all-MiniLM-L6-v2` (configurable) | HF download on first ingest |
| Vector store | Chroma (local persistent) | Persistence only — see below |
| Dense search | Exact cosine over in-memory embeddings | Chroma's HNSW is approximate and was not reproducible across processes |
| Lexical | BM25 over manifest | Rare legal terms (“pseudonymisation”, etc.) |
| Fusion | RRF, **max** across channels, tie-broken on chunk id | `REGBOT_FUSION=sum` for classic additive RRF |
| LLM | Ollama (default) / OpenAI | OpenAI-compatible client for both |
| UI | Next.js + FastAPI (primary), Streamlit (legacy) | Both render the Phase 3 evidence layer and require login |
| Web access control | Signed HttpOnly API cookie / Streamlit server session; environment-configured accounts | Anonymous denied; only `admin` may ingest/reset or select custom stores |

**Why exact dense search.** Chroma's HNSW index returned different tail neighbours across
process starts for the same query embedding, jittering the candidate pool and moving
benchmark scores between identical runs. `HybridRetriever` therefore loads all embeddings
once and ranks by exact dot product. This does not change the scaling story: the retriever
already holds every chunk's full text in memory for BM25, so memory was already
proportional to corpus size. Chroma remains the persistence layer, and the ANN query
remains as a fallback if embeddings cannot be loaded. See
[`eval_results.md` §5](eval_results.md).

The embedding loader also falls back to the local Hugging Face cache when the Hub is
unreachable — RegBot is local-first by design, and a cached model must keep working
offline.

Core path does **not** depend on LangChain/LlamaIndex adapters.

### 2.4 Retrieval parameters (tuning surface)

| Parameter | Location | Phase 2 outcome |
|-----------|----------|-----------------|
| `top_k` | CLI / UI | **8** — recall saturates at 12 while precision decays monotonically |
| Semantic / BM25 pool | `config.py` | **12 / 48** — lexical weighting won on both recall and precision |
| Chunking | `text_utils.chunk_by_sections` | **Heading-aligned**; sliding window only inside long sections |
| `category` / `jurisdiction` / `framework` filter | ingest metadata | Applied **before** candidate selection; BM25 also recomputes IDF inside the scope |
| Re-ranker | — | **Not adopted** — failure mode is missing candidates, not mis-ranking |
| Per-document diversification | — | **Measured and rejected** — costs up to 19 points of recall@8 |
| Document sibling boost | — | **Not adopted** — trades recall@8 for recall@5; the expanded 41-query benchmark still prioritizes recall@8 |

**Why max fusion.** Additive RRF rewards agreement between channels, which is wrong for
statutes: the operative clause is often a precise lexical hit that a general-purpose
embedding ranks poorly. The GA4GH re-identification prohibition sat at BM25 #2 and dense
#50, and additive fusion let six chunks of general privacy prose beat it out of the top-8.
`max` gains recall and precision and gives up rank-1 accuracy — the same trade direction as
the lexical-weighted pools. See [`eval_results.md` §4c](eval_results.md).

Measured results and the reasoning behind each choice: [`eval_results.md`](eval_results.md).
Pool sizes are overridable via `REGBOT_SEMANTIC_CANDIDATES` / `REGBOT_BM25_CANDIDATES`.

---

## 3. Data Model

### 3.1 Chunk record (`manifest.json`)

Each ingested unit is addressable for retrieval, BM25, and citation verification.

**Implemented today** (8,078 chunks; `section` where the source is line-structured):

```json
{
  "id": "<source_hash>_p<page>_c<index>",
  "text": "<chunk body>",
  "metadata": {
    "source": "<filename>",
    "page": 0,
    "category": "<stem or ingest label>",
    "document_id": "ga4gh-frs",
    "jurisdiction": "GA4GH",
    "framework": "GA4GH",
    "content_type": "primary"
  }
}
```

**Phase 1 schema status:**

| Field | Status | Description |
|-------|--------|-------------|
| `document_id` | ✅ implemented | Stable corpus id, e.g. `ga4gh-frs`, `gdpr-dpia-genomic-research` |
| `jurisdiction` | ✅ implemented | Governance scope for filtering (`GA4GH` / `EU` for framework docs) |
| `framework` | ✅ implemented | e.g. `GA4GH`, `REWS`, `GDPR`, `national` |
| `content_type` | ✅ implemented | `primary`, non-authoritative/reference `translation`, or contributor `summary` |
| `source`, `page`, `category` | ✅ implemented | Portable provenance; server filesystem paths are not stored or returned |
| `section` | ⚠️ partial (47% of chunks) | Every heading the chunk spans, joined by `; `; populated for line-structured sources, omitted for layout-flattened PDFs (see below) |
| `ingested_at` | ⚠️ manifest only | Recorded per document in `corpus_manifest.yaml`, not copied onto chunks |

**`content_type` and why it exists.** A citation to a paraphrase is **not** a citation to
the underlying clause, so the distinction is machine-readable rather than left to a
disclaimer inside the text, and both UIs badge a `summary` citation in red.

Manifest v0.6 contains 85 documents and the rebuilt store contains 8,078 chunks: 6,528
primary-source, 1,540 reference-translation, and 10 contributor-summary chunks. Gold v0.9
resolves all 56 anchors and the formal contributor-labelled engineering run scores
provision recall@8 0.9102; the independent mentor review needed for an externally validated
claim is still pending. Its bounded source scope is complete under
[`CORPUS_SCOPE.md`](CORPUS_SCOPE.md). Regional full text is present
for SG, CN, TW, KR, JP and HK;
`content_type` keeps translations and the small residual summary set visibly distinct from
authentic-language primary law. Chinese primary texts use character-bigram BM25 tokens,
because whitespace-delimited English tokenisation otherwise drops complete provisions.

**`section` and why coverage is partial.** `text_utils.detect_headings` finds headings as
short standalone lines between blank lines, rejecting `Key: value` front matter, list
items, multi-sentence prose, unbalanced parentheses, and lines ending on a continuation
word. Chunks inherit the nearest heading at or before their start offset.

Coverage is 3,764/8,078 chunks (47%) — line-structured statutes expose reliable headings,
while the larger PDF corpus lowers the percentage. The official GDPR text is line-structured, so all 99
Articles are detected and a heading is merged with its title (`Article 9 — Processing of
special categories of personal data`). **Nearly all PDF chunks have no `section`**
(8 of 3,829 currently have one). `pypdf` emits one line per *visual* line, so heading, subheading
and body text land on a single line while ordinary wrapped prose sits between blank lines —
the exact shape a standalone-line rule mistakes for headings. A first implementation
without that guard produced labels like *"the autonomous decision-making of data subjects
while promoting the common good of"*: mid-sentence fragments presented to a reviewer as the
clause's section. `is_hard_wrapped` now detects fixed-width layout (most long lines ending
mid-clause) and suppresses detection entirely for those pages.

A chunk that straddles an article boundary lists **every** section it touches, rather than
claiming only the one it started in: a 900-character window opened in
Article 8 and closed in Article 9 was otherwise labelled "Article 8" on text that is
Article 9.

The trade is deliberate: **clean labels over more labels.** A
wrong `section` on a cited clause actively misleads a DPO/IRB reviewer, while a missing one
merely offers less help. Raising PDF coverage needs a layout-aware extractor (`PyMuPDF`
font-size heuristics, or `pdfplumber` word positions) — a worthwhile follow-up, not a
regex fix.

#### Jurisdiction vocabulary (REWS regional scope)

Initial corpus tagging aligns with East Asia / cross-border sharing priorities discussed with mentors. Use **normalized codes** on every chunk; free-text country names only in `notes` if needed.

| Code | Representative legal basis (corpus labels, not legal advice) |
|------|----------------------------------------------------------------|
| `SG` | PDPA 2012; HBRA and its general, restricted-research, and tissue-banking regulations; Health Information Act 2026 (not yet commenced) |
| `CN` | Human Genetic Resources rules; PIPL; Data Security and Biosecurity Laws; human-research ethics review; export assessment, standard-contract, and 2024 cross-border/network-data rules |
| `TW` | Human Biobank Management Act; PDPA; Human Subjects Research Act |
| `KR` | Bioethics and Safety Act and decree; PIPA and decree; AI framework summary (2025/26). English decrees are labelled reference translations |
| `JP` | Ethical Guidelines and 2024 guidance; APPI; medical-data secondary use; Genomic Medicine Promotion Act (2023) |
| `HK` | Personal Data (Privacy) Ordinance; cross-border guidance/model clauses; eHealth Code of Practice |
| `EU` | GDPR; EHDS; clinical-trials, data-governance and data regulations; SCCs; EDPB consent/clinical-trials guidance; Council of Europe instruments |
| `GA4GH` | Current directly relevant GA4GH / REWS policies, toolkits, and approved product texts |
| `INTL` | WHO, OECD and UNESCO genomic, bioethics, biobank, and health-data governance instruments |

**Query behaviour:** optional `jurisdiction`, `framework`, and `category` filters narrow
retrieval before candidate selection. CLI and web checks accept multiple jurisdictions in
one pass; jurisdiction values are combined as a union, while other active filters are
intersected with that scope.

**Corpus inventory:** [`docs/corpus_manifest.yaml`](corpus_manifest.yaml) (Phase 1)—per
document: `document_id`, `tier`, `content_type`, `jurisdiction[]`, `framework`, source URL,
license/provenance note, local ingest path, and last ingest timestamp. Chroma vector files
are not tracked in git.

### 3.2 Compliance / navigation report (JSON)

Output is a **navigation aid**, not a compliance certificate. The `coverage` field describes topic completeness for human review—not a compliance ruling.

**Current shape** (see README for env-driven behaviour):

```json
{
  "study_type": "genomic_research",
  "coverage": "partial",
  "missing_elements": ["..."],
  "recommendations": [
    {
      "text": "...",
      "evidence_chunk_ids": ["<id-from-retrieval-only>"]
    }
  ],
  "citations": [{ "chunk_id": "...", "reason": "..." }],
  "notes": "...",
  "grounding": {
    "ok": true,
    "issues": [],
    "overlap": {
      "kept_count": 1,
      "dropped_count": 0,
      "dropped_all": false,
      "min_threshold": 0.06
    }
  },
  "grounding_attempts": 1
}
```

**Phase 3 extensions — implemented** ([`evidence.py`](../src/regbot/evidence.py)), nested
under each recommendation as `evidence[]`:

| Field | Purpose |
|-------|---------|
| `chunk_id` | Same allow-list as before |
| `resolved` | `false` when a cited id is not in the retrieved set — the entry is kept, not dropped, so `evidence[]` never silently disagrees with `evidence_chunk_ids` |
| `source`, `page` | From chunk metadata |
| `document_id`, `framework` | From chunk metadata |
| `quote` | Short **verbatim** span selected from chunk text by token overlap — never model-generated |
| `relevance` | **Mechanical** statement of the lexical link ("Shares terminology: …") |
| `jurisdiction` | Copied from chunk metadata for reviewer orientation |
| `governance_hint` | Pointer to the body that normally reviews this scope (DPO, IRB, DAC) — **informational only** |

Two constraints follow directly from the grounding contract (§3.3):

- **`quote` is verbatim.** A paraphrased quote would be a new ungrounded assertion sitting
  inside the block whose whole purpose is traceability.
- **`relevance` is mechanical, not interpretive.** An LLM-authored rationale ("this clause
  matters because…") is exactly the kind of unverifiable claim the allow-list exists to
  prevent. Stating the lexical link lets a reviewer judge relevance themselves.

**Report-level flags (implemented):**

```json
{
  "needs_human_review": true,
  "review_reason": "weak_retrieval",
  "review_reasons": ["weak_retrieval", "grounding_failed"],
  "review_details": "Retrieval returned 0 chunk(s); there is not enough policy context…"
}
```

Set when retrieval is empty (`weak_retrieval`), grounding fails after retries
(`grounding_failed`), or the overlap filter drops any recommendation (`low_overlap`).
When several fire, `review_reason` reports the one that explains the others
(weak retrieval → grounding failure → low overlap); `review_reasons` keeps the full set.
The offline keyword fallback uses the same overlap filter as the LLM path. It chooses the
best retrieved chunk lexically for each fixed recommendation, drops unsupported rows, and
escalates any partial or total drop for human review.

### 3.3 Grounding contract (invariants)

These rules are **code-enforced** on the LLM path:

1. `evidence_chunk_ids` and `citations[].chunk_id` ⊆ chunk ids included in the policy excerpts sent to the model.
2. Violations → automatic retry with explicit allow-list (`max_grounding_retries`).
3. Token recall vs cited chunk texts ≥ `REGBOT_MIN_TOKEN_OVERLAP` (default `0.06`); drops recorded in `grounding.overlap`.
4. Offline keyword fallback: evidence selected lexically, overlap-filtered, and audited
   against the retrieved chunk-id allow-list.

---

## 4. Evaluation Plan

### 4.1 Objectives

| Phase | Question answered |
|-------|-------------------|
| 2 | Does hybrid retrieval return the **right clauses** for mentor-approved queries? |
| 3 | Are reports **reviewable**—grounded, with evidence spans, and honest about uncertainty? |

### 4.2 Retrieval benchmark (Phase 2)

**Gold set:** [`examples/eval/gold_ga4gh.yaml`](../examples/eval/gold_ga4gh.yaml) — 41
queries and 56 anchors with `(query, relevant[], optional jurisdiction)`. **Drafted, not
yet mentor-reviewed; suitable for engineering regression detection, not external validation.**

Labels are **anchors** (`document_id` + `contains` phrase), not literal `chunk_id`s: chunk
ids contain a source-content hash, page, and chunk index, so source or extraction changes
can invalidate a literal id. Anchors resolve against the live manifest at benchmark time, which
keeps the gold set portable across re-ingests and contributors. An anchor matching nothing
is reported as `unresolved_anchors`; the CLI exits non-zero if **any** anchor is unresolved,
including partially stale queries, so a degraded label set cannot pass by scoring only its
surviving anchors.

**Metrics:**

| Metric | Use |
|--------|-----|
| **Provision Recall@k** | Primary engineering gate; are the labelled rules represented in top-k, independent of equivalent chunk splits? |
| Chunk Recall@k | Diagnostic; how many labelled chunk fragments are in top-k? |
| **Precision@k** | Noise in top-k for reviewers |
| **MRR** | Rank of first relevant chunk |

**Procedure**

1. Ingest the corpus: `python -m src.main ingest-manifest --reset`.
2. Score retrieval: `python -m src.main benchmark --gold examples/eval/gold_ga4gh.yaml`.
3. Tune via `REGBOT_SEMANTIC_CANDIDATES` / `REGBOT_BM25_CANDIDATES` / `top_k`; record runs
   in [`eval_results.md`](eval_results.md).
4. `--min-provision-recall 0.90` enforces the scheduled full-pipeline engineering gate at
   the default `k=8`; `--min-recall` remains available for chunk-level experiments. The
   baseline is contributor-labelled and therefore must not be described as independent
   validation until mentor review is complete.
5. Metric logic and stale-anchor handling are unit-tested with a stub retriever. The
   scheduled job rebuilds the full store and runs the real embedding pipeline.

**Re-review the gold set on every corpus change.** Growing the corpus from 13 to 22
documents silently invalidated v0.1: newly ingested briefs were topically relevant to
existing queries, retrieval ranked them first, and the stale gold set scored those correct
hits as misses — a labelling artefact that looked like a code regression. See
[`eval_results.md` §4](eval_results.md).

### 4.3 Report quality (Phase 3)

| Check | Method |
|-------|--------|
| Allow-list never violated | `tests/test_grounding.py` + integration fixtures |
| `evidence[]` populated when chunks exist | JSON schema test on golden outputs |
| `needs_human_review` on empty / weak retrieval | Synthetic consent + empty store |
| No overlap regression | `tests/test_overlap.py` |

---

## 5. Corpus & Operations

### 5.1 Corpus scope (Phase 1)

| Tier | Content |
|------|---------|
| **P0** | GA4GH Framework, policies, statements, lexicon, and priority REWS guidance |
| **P1** | Cross-jurisdiction law and normative guidance: EU, WHO, OECD, UNESCO, GA4GH GDPR briefs, and consent-toolkit materials |
| **P2** | Regional law and guidance tagged per §3.1 (`SG`, `CN`, `TW`, `KR`, `JP`, `HK`), with provenance recorded as primary, publisher/reference translation, or contributor summary |

The finite inclusion and stopping rules are recorded in
[`CORPUS_SCOPE.md`](CORPUS_SCOPE.md). Excluded from the public repo: private DUL templates;
scanned PDFs without OCR (ingest fails with guidance).

### 5.2 Security & ops

- No secrets in git. Local-first processing unless the operator opts into a cloud LLM.
- **Web/API authentication:** no default passwords. HMAC-signed sessions are HttpOnly,
  SameSite=Lax and expire after eight hours by default. A cryptographically random
  per-process signing secret supports zero-configuration local use; production and
  multi-worker deployments must configure a stable 32+ character `REGBOT_SESSION_SECRET`.
  Rotating it invalidates all sessions. Account-free guest viewer access is enabled by
  default and may be disabled with `REGBOT_ALLOW_GUEST_VIEWER=0`. Both guest and named
  `viewer` sessions are read/review-only; `admin` gates ingest, reset, and custom-store
  paths. HTTPS deployments must set `REGBOT_COOKIE_SECURE=1` and should apply login rate
  limiting at the reverse proxy. Streamlit applies the same roles in its server-managed
  session. CLI access remains an OS/filesystem trust boundary rather than an HTTP role
  boundary.
- **Vector store:** `data/regbot_store/chroma/` is git-ignored — it is regenerable binary
  that rewrites wholesale on every ingest (about 351 MB in the current full build).
  `data/regbot_store/manifest.json` **is** tracked: it is text, diffable, and serves as
  both the BM25 corpus and the citation-audit record. Rebuild vectors with
  `python -m src.main ingest-manifest --reset`. Incremental runs skip document ids already
  present in the active store; `ingested_at` in the corpus inventory is audit metadata,
  not a machine-local vector-state flag.
- UI and exports carry a **not legal advice** disclaimer.
- Chroma telemetry off by default.
