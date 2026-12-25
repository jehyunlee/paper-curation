# Paper-Curation Operations Manual

Detailed recipes, concurrency tuning, and recovery flows for the paper-curation pipeline.
## Affiliation registry proposal review
### Pinned operator-curated baseline import

The audited 4,747-record source may be accepted only through this explicit, SHA-pinned mode; it records `operator:jehyunlee` approval and hash-bound replay evidence. It is not a general trust switch:

```bash
python pipeline/audit_affiliation_registry.py import \
  --source <audited-fixed-4747-source.json> \
  --registry pipeline/affiliation_registry.json \
  --corrections pipeline/affiliation_registry_corrections.jsonl \
  --baseline pipeline/affiliation_registry_baseline.json \
  --operator-curated
```

The command rejects any source whose bytes do not match the pinned SHA-256 or whose record count is not exactly 4,747. New or unseen institutions, normal source imports, network resolution, and Scopus enrichment remain proposal-only until authoritative evidence or separate operator review; Scopus is never hierarchy authority.
### Official-only relationship transition

Before any automatic identity application, append the one-shot transition to the pinned import. Supply the canonical registry SHA-256 and event head from the validated current snapshot; begin with `--dry-run`, then publish the receipt. The receipt records the exact `2245 = official_retained + demoted_or_superseded` equation and complete pre-transition relationship-ID hash.

```bash
python pipeline/audit_affiliation_registry.py transition-relationship-policy \
  --registry pipeline/affiliation_registry.json \
  --corrections pipeline/affiliation_registry_corrections.jsonl \
  --baseline pipeline/affiliation_registry_baseline.json \
  --receipt .cache/affiliation-relationship-policy-2026-08-08.json \
  --timestamp 2026-08-08T00:00:00Z --effective-date 2026-08-08 \
  --expected-registry-sha256 <current-canonical-registry-sha256> \
  --expected-event-head <current-event-head> --dry-run
```

Re-run without `--dry-run` only after reviewing that receipt output. The transition preserves historical accepted evidence but retains an accepted relationship only when it already cites reviewed `authority=official` evidence; every other legacy edge becomes a proposal requiring reviewed official membership evidence. Do not hand-edit generated artifacts. Compatibility `group_id` may temporarily disappear while official relationship evidence is reviewed. Wikipedia, Scopus, ROR, and identity/correction facts never automatically establish a relationship.

The bibliography builder is deliberately offline. Run the resolver as a scheduled post-run job on either Mac; it appends every policy and provider result to proposal JSONL, while only provider-owned attempts enter `affiliation_enrichment_attempts`:

```bash
python pipeline/audit_affiliation_registry.py resolve-pending \
  --db .cache/bibliography.sqlite3 --registry pipeline/affiliation_registry.json \
  --proposals .cache/affiliation-proposals.jsonl --allow-network \
  --retrieved-at 2026-08-08T00:00:00Z
```

`--name` and `--country` support an explicit case. Verified-TLS ROR is queried first; only exact country-consistent identities are proposals, and ROR official URLs are recorded for organization/member-page review. Wikipedia exact-title lookup is a discovery fallback only; Scopus is optional metadata only. Each provider gets at most two attempts (one retry); five provider failures open the circuit breaker. Provider failures, limits, and missing credentials remain pending and return exit code 6 for a retryable incomplete batch. Faculty, School, College, and Department fragments are never guessed. Generic-fragment, request-budget, and circuit-breaker policy records remain in proposal JSONL but are never written as provider attempts.

Review proposal JSONL into a separate approved JSONL. Identity approval requires `confidence: 1.0` and exact country-consistent ROR evidence. Relationship approval requires an approved official organization/member-page URL and exact quote; seed labels and Scopus cannot establish membership. Apply under the sidecar lock, then Git-sync the tracked artifacts:

```bash
python pipeline/audit_affiliation_registry.py apply-approved \
  --registry pipeline/affiliation_registry.json \
  --corrections pipeline/affiliation_registry_corrections.jsonl \
  --baseline pipeline/affiliation_registry_baseline.json \
  --approvals reviewed-affiliation-approvals.jsonl \
  --timestamp 2026-08-08T00:00:00Z --effective-date 2026-08-08 \
  --expected-registry-sha256 <current-canonical-registry-sha256> \
  --expected-event-head <current-event-head> \
  --receipt .cache/affiliation-apply-approved-2026-08-08.json
```

Low-confidence or conflicting cases remain pending; never hand-edit registry artifacts. After projecting an approved registry into the bibliography DB, bind release drift thresholds to that reviewed snapshot. The strict checker then blocks publication when active unresolved observations grow beyond the bounded allowance, any unresolved case is older than 30 days, identity/country mismatches increase materially, or one umbrella group exceeds the concentration threshold.
### Affiliation identity freeze and publication protocol

Routine bibliography builds and review generation are offline: they only project already
accepted exact identifiers, aliases, and direct redirects. An observation with a missing
or unmappable country remains pending, except that an exact accepted external identifier
or one globally unique accepted survivor may be reported as a lookup-only result; neither
path creates, enriches, aliases, or merges an identity.

Country values use the tracked ISO 3166-1:2020 derivative from Debian `iso-codes`
upstream 4.18.0 (2025-04-11), source package 4.18.0-1, exact source
`https://sources.debian.org/data/main/i/iso-codes/4.18.0-1/data/iso_3166-1.json`
(`data/iso_3166-1.json`, LGPL-2.1-or-later). The command-owned raw cache is
`.cache/affiliation-oracles/iso-codes/4.18.0-1/iso_3166-1.json`; its raw SHA-256 is
`f01b812b57fba9f31ff621bf33e7c7570a01964dbeb5be2167e94decf538c89f` and
the canonical map SHA-256 is
`079e9037803744d92198452b06ae230ba8952ea6e592b666dbb81206247278e3`.
The closed input domain is current alpha-2, alpha-3, and exact English short names,
plus only these literal aliases:

- `China→CN`; `Taiwan→TW`; `Hong Kong→HK`; `Macao/Macau→MO`;
  `South Korea`/`Republic of Korea`/`Korea, South`/`Korea South→KR`;
  `North Korea`/`Democratic People's Republic of Korea`/`Korea, North`/
  `Korea North→KP`; `Turkey→TR`.
- `United States`/`United States of America`/`USA`/`U.S.A.`/`U.S.→US`;
  `United Kingdom`/`Great Britain`/`Britain`/`UK`/`U.K.→GB`;
  `Russia→RU`; `Vietnam→VN`; `Iran→IR`; `Syria→SY`; `Laos→LA`;
  `Moldova→MD`; `Tanzania→TZ`; `Brunei→BN`; `Bolivia→BO`;
  `Venezuela→VE`; `Czech Republic→CZ`; `Ivory Coast→CI`;
  `Cape Verde→CV`; `Swaziland→SZ`; `Macedonia`/`FYROM→MK`;
  `East Timor→TL`; `Palestine`/`Palestinian Territories→PS`.

Current territories including `HK`, `MO`, `TW`, and `PS` remain distinct site
codes. Numeric codes, `XK`, `EL`, historical `AN/BU/CS/DD/NT/SU/TP/YU/ZR`,
localizations, successor guesses, fuzzy matches, and package/runtime fallbacks are
unmappable. A branch retains its physical site country, a legal entity its
domicile, and parent geography is obtained only through an accepted relationship.
Multinational umbrellas have `country_scope=multinational` and no country code.
Only accepted `part_of` edges may populate legacy `group_id`;
`jointly_operated_by`, `member_of`, and `network_member_of` are non-parental and
never supply a compatibility parent. A map change needs data-owner and independent
architect/critic approval, `country_map_changed` and correction events,
reprojection, cohort redisposition, and a strict check before automatic apply.

The identity oracle is ROR Schema 2.1 from the
`https://github.com/ror-community/ror-schema` repository at commit
`20ec1cf1edc3e0051de0ea2eae2bfdf536b9ba63`. Its immutable source URL is
`https://raw.githubusercontent.com/ror-community/ror-schema/20ec1cf1edc3e0051de0ea2eae2bfdf536b9ba63/ror_schema_v2_1.json`;
the command-owned copy is
`.cache/affiliation-oracles/ror-schema/20ec1cf1edc3e0051de0ea2eae2bfdf536b9ba63/ror_schema_v2_1.json`
with raw SHA-256
`5df548a5f7a927fc9e94f196d2c3e78c96c25343909999dfda5110b535e2ddf7`.
License status is `NOASSERTION`: the pinned repository tree has no license file
and the upstream repository declares no license. Do not infer or substitute a
license.

The public-suffix oracle is sourced from the official canonical URL
`https://publicsuffix.org/list/public_suffix_list.dat`. The pinned immutable
source is
`https://raw.githubusercontent.com/publicsuffix/list/e1b8015c3b2f0f4f8c18659c2480fc1a22c07b20/public_suffix_list.dat`,
snapshot `2026-07-25_14-20-03_UTC`, commit
`e1b8015c3b2f0f4f8c18659c2480fc1a22c07b20`, both ICANN and PRIVATE sections,
license MPL-2.0. Its command-owned copy is
`.cache/affiliation-oracles/psl/2026-07-25_14-20-03_UTC-e1b8015/public_suffix_list.dat`
with raw SHA-256
`fe6adc7fb8014f57d28d69b18d0aa3e581efb432544922e12131a5d4a87bd954`.
There is no runtime fallback for either oracle.

ROR pages have 5-second connect, 15-second read-idle, and 30-second total
deadlines; 2,097,152 wire and 8,388,608 decoded-byte limits; and maxima of 10
pages or 200 records. An official-site chain has 5-second connect per address,
10-second read-idle, 30-second total, and at most three redirects. Its limits are
1,048,576 wire/4,194,304 decoded bytes per response and 2,097,152
wire/8,388,608 decoded bytes per chain. Limit+1 fails. Only `identity` and
streamed `gzip`, and final `text/html`, `application/xhtml+xml`, or
`application/ld+json`, are accepted.

Automatic fetch rejects every proxy setting, permits HTTPS port 443 only,
validates the complete A/AAAA set as global, and dials a selected vetted IP
directly without re-resolution while retaining the original IDNA hostname for
TLS SNI, certificate verification, and `Host` on every redirect. Every redirect
repeats those checks and must retain the pinned-PSL registrable domain.
Charset precedence is UTF-8 BOM, one HTTP charset, one declaration in the first
1,024 wire bytes, then strict UTF-8. Labels are only `utf-8`/`utf8`,
`windows-1252`/`cp1252`, and `iso-8859-1`/`latin1`; disagreement, ambiguity,
decode replacement, or unsupported labels fail closed. Extraction precedence is
scoped Organization/CollegeOrUniversity JSON-LD, visible title, visible h1, then
explicit legal/contact organization name; country is JSON-LD PostalAddress then
visible legal/contact address. Same-tier multiplicity or lower-tier conflict
fails. Retain no page: at most four exact pointer-bound quotes, 512 UTF-8 bytes
each and 2,048 bytes total, plus digests and transport metadata. Wikipedia is
discovery-only; Scopus is optional enrichment and never authority.
Before any network investigation, `pin-oracles` and `check-oracles` operate only on the
command-installed immutable cache; they never download substitutes. Freeze the exact
5,162 IDs with `freeze-pending-cohort --db … --registry … --cohort … --timestamp …`.
Investigate that artifact with `resolve-pending --db … --cohort … --evidence-dir …`;
each attempt carries its covered pending IDs and its immutable segment is fsynced before
the SQLite join. Evaluate with `evaluate-pending --registry … --db … --cohort …`.
The resulting artifact has one disjoint terminal disposition per frozen ID,
`UNCLASSIFIED=0`, and recomputed decision digest. `apply-investigated --dry-run` checks
that digest and current heads; `--canary` permits at most 50 eligible decisions and every
other batch permits at most 100. A zero-eligible cohort performs no identity mutation, but
is still a durable finalization: the decision segment and hash-chain ledger are fsynced,
all 5,162 dispositions join SQLite in one transaction, registry/cohort heads advance, and
the receipt plus generation descriptor are published descriptor-last.
`recover-investigated --db … --journal …` obtains the writer flock and finishes only
`PREPARED`, `LEDGER_DURABLE`, `DB_COMMITTED`, or `DESCRIPTOR_COMMITTED` journals;
unreferenced evidence and its index entry are quarantined rather than hand-deleted.

Run the audited sequence exactly: freeze the cohort and relationship heads; complete the
official-only relationship transition; investigate into immutable evidence segments;
dry-run at exact heads; apply a 50-decision canary, then no more than 100 decisions per
generation; project; strict-check; emit the cohort/disposition, source-ID/alias/redirect,
country, evidence, relationship, ledger, and generation reports; commit and push target
Git blobs; then publish the matching generation through CAS. A second host fetches Git
before CAS pull and proves DB/logical hashes, registry/event contracts, oracle/country
hashes, cohort, ledger, relationship equation, and strict result equality.

Use the stable local lock pathname only with POSIX advisory `flock`: shared for
readers, exclusive for writers and recovery. Reader timeout is 30 seconds,
writer/recovery timeout 120 seconds, and nonblocking poll interval 0.25 seconds.
The pathname is diagnostic, not ownership, and is never deleted or replaced;
kernel close, process death, and reboot release ownership. Descriptors are
noninheritable and are never passed to a subprocess. A timeout reports busy and
fails closed; no PID, mtime, stale-file deletion, or manual cleanup authorizes
takeover.

The Mac mini authority uses a stable control `flock` and issues a 90-second
boot-bound monotonic lease with a cryptographically random writer UUID and
durable increasing fence token. Heartbeats renew every 20 seconds; acquisition
polls every 2 seconds for at most 120 seconds; each authority RPC times out after
10 seconds; commit requires at least 30 seconds remaining. Acquire remote lease
before local exclusive. Release local exclusive before exact-owner lease release.
Only the current unexpired host/boot/token/run/writer/client tuple may renew or
advance the manifest. Owner death waits for exact expiry; authority reboot
invalidates the boot ID and the next acquisition increments the fence. Early
takeover, stale-token renew/commit, PID tests, remote `mkdir`, wall-clock
takeover, descriptor inheritance, and manual lock/lease/fence/manifest edits are
prohibited.

Recovery obtains exclusive and completes only proven `PREPARED`,
`LEDGER_DURABLE`, `DB_COMMITTED`, or `DESCRIPTOR_COMMITTED` journal state;
unreferenced immutable staging is quarantined. A busy lock/lease, unknown hash,
descriptor mismatch, evidence gap, automatic relationship, duplicate active
identity key, cohort/transition accounting mismatch, heartbeat failure, or
non-APFS/POSIX authority blocks publication. Report the wait/timeout/recovery,
lease acquisition/renewal/expiry/takeover/fence rejection/boot-change, journal,
Git/CAS, and second-host counters for every phase, including explicit zero or
not-executed values.

```bash
python pipeline/audit_affiliation_registry.py apply-investigated \
  --registry pipeline/affiliation_registry.json \
  --decisions .cache/affiliation-decisions.json \
  --db .cache/bibliography.sqlite3 \
  --evidence-dir .cache/affiliation-evidence \
  --ledger .cache/affiliation-ledger.jsonl \
  --corrections pipeline/affiliation_registry_corrections.jsonl \
  --baseline pipeline/affiliation_registry_baseline.json \
  --receipt .cache/affiliation-apply-receipt.json \
  --journal .cache/affiliation-apply.journal \
  --generation-descriptor .cache/affiliation-generation.json \
  --timestamp 2026-08-09T01:59:00Z --effective-date 2026-08-09

python pipeline/audit_affiliation_registry.py snapshot-db-baseline \
  --db .cache/bibliography.sqlite3 \
  --registry pipeline/affiliation_registry.json \
  --baseline pipeline/affiliation_registry_baseline.json \
  --captured-at 2026-08-09T01:59:00Z

python pipeline/check_bibliography_db.py --strict --release-date 2026-08-09 \
  --db .cache/bibliography.sqlite3 \
  --registry pipeline/affiliation_registry.json \
  --baseline pipeline/affiliation_registry_baseline.json \
  --cohort .cache/affiliation-frozen-cohort.json \
  --decisions .cache/affiliation-decisions.json \
  --ledger .cache/affiliation-ledger.jsonl \
  --generation-descriptor .cache/affiliation-generation.json

python pipeline/audit_affiliation_registry.py report \
  --registry pipeline/affiliation_registry.json \
  --db .cache/bibliography.sqlite3 \
  --cohort .cache/affiliation-frozen-cohort.json \
  --decisions .cache/affiliation-decisions.json \
  --ledger .cache/affiliation-ledger.jsonl \
  --generation-descriptor .cache/affiliation-generation.json \
  > .cache/affiliation-final-report.json
```
The trigger-side dispatcher lives in `SKILL.md`; this file is the operator's reference.

## Pipeline overview

Single orchestrator: `pipeline/run_full.py` (3 axes — `--mode`,
`--source`, `--images`). Individual scripts under `pipeline/*.py` are
also importable as functions from `pipeline.api`:

```python
from pipeline.api import (
    search, register, sync, dedup_zotero,
    curate, classify, topic_model, category_summary, insights,
    timeline, network, search_index, topic_index, review_to_html,
    deploy, validate, audit_matching, fix_matching, cleanup,
)
```

## Review view refresh and recovery

Successful review generation/regeneration for a registered paper in canonical
`docs/papers/` refreshes its topic pages, search indexes, and pre-existing
interactive networks after the review locks are released. Relevant existing
`_cross` aggregate views are refreshed too. New Curio reservations defer this
step until registration commits and removes the reservation marker; do not index
an unregistered reservation. Output outside the canonical corpus stays standalone.

`pipeline/refresh_paper_views.py` is a views-only retry/catchup command:

```bash
# Refresh one registered paper's topic views without reviewing it again.
python pipeline/refresh_paper_views.py --slug 042_Some_Paper

# Catch up topic views across indexed memberships and configured topics.
python pipeline/refresh_paper_views.py --all-topics

# Inspect scope, retained search settings, and conditional costs without writes.
python pipeline/refresh_paper_views.py --all-topics --dry-run

# Also clear stale views for a former membership after registration/topic changes.
# Repeat --previous-topic when more than one former topic needs refreshing.
python pipeline/refresh_paper_views.py --slug 042_Some_Paper \
  --previous-topic old_topic
```

The per-paper scope comes from registered corpus memberships, with any supplied
previous topics included for stale-view cleanup. `--all-topics` does not rely only
on pre-existing output folders. Networks are rebuilt only when already present;
this does not create a new network for every topic. Existing `_cross` network
rebuilds retain the all-topic membership rather than shrinking to whichever topic
triggered the refresh.

Each rebuilt topic/`_cross` search index is followed by its offline index
(`build_offline_index.py --refresh`, the last steps of the refresh); see the
offline Deep Research section below.

Search refresh preserves each existing index's `bm25`/`hybrid` mode, embedding
model, and source policy, including source-text/personal-note inclusion and
local-only restrictions. A missing index uses the default hybrid policy. Do not
silently switch hybrid to BM25, change models, or expose local source text/notes
to bypass a failure. Content-addressed embeddings are reused, but new/changed
hybrid chunks can require Google embedding credentials and paid API calls; a
BM25 refresh requires no embedding credential.
`--timeout` bounds each builder in seconds (default 900, maximum 3600).
A review request with `max_cost_usd` does not authorize unpriced Google embedding
calls: its automatic hybrid refresh is blocked and reported separately. The
completed review is retained; the explicit views-only retry is a separate operation.

The helper returns `status`, `topics`, `steps`, `errors`, and a `retry_command`.
If a view fails, the review remains on disk and the failure/partial outputs stay
visible; completed review generation is not proof that search indexing completed.
Restore the reported prerequisite and run the returned views-only retry command.
An execute request for an already complete matching review bundle also retries
the refresh without another paid review. A read-only review plan does not refresh
views. Do not use a paid review rerun or a destructive full rebuild as an indexing
retry.

This refresh does not run whole-corpus classification/category refitting,
related-paper candidate retrieval or LLM relationship explanations, timelines,
paper collection, bibliography DB ingestion, remote Zotero sync, deployment,
publication, or email. Classification and connection updates remain separate
stages (including Curio's independently invoked related-papers feature); the
helper only renders their current data. Publication and email still require
explicit authorization.

## Modes (run_full.py)

| Mode | Default `--source` | Default `--images` | Purpose |
|------|--------------------|---------------------|---------|
| `curate` | `zotero` | `skip` | Pick up new papers; reuse existing reviews |
| `rebuild` | `zotero` | `all` | Regenerate everything (destructive — review.md/figures wiped) |
| `reclassify` | (none) | `changed` | Re-run topic_modeling + classify only |
| `retime` | (none) | `all` | Regenerate timeline narrative + images |
| `deploy` | (none) | `skip` | wrangler deploy + gh-pages sync |
| `audit` | — | — | Standalone: PDF↔review mismatch audit |
| `fix-matching` | — | — | Standalone: delete artifacts for audit-flagged slugs |
| `dedup` | — | — | Standalone: Zotero collection dedup |
| `validate` | — | — | Standalone: post-build validation gate |

`--source web` adds search + register + sync as a preflight to `curate`.

## Common Commands

```bash
# Weekly run — web search + Zotero register + new-paper review
PYTHONUTF8=1 python pipeline/run_full.py --topic ai4s --mode curate --source web --days 7

# Local-only update (Zotero already has new papers)
PYTHONUTF8=1 python pipeline/run_full.py --topic ai4s --mode curate --source zotero

# Force-rebuild specific slugs (recovery)
PYTHONUTF8=1 python pipeline/run_full.py --topic ai4s --mode rebuild --slugs 088,1093 --strict-pdf

# Reclassify only (no LLM, HDBSCAN approximate_predict)
PYTHONUTF8=1 python pipeline/run_full.py --topic ai4s --mode reclassify

# Timeline narrative + images
PYTHONUTF8=1 python pipeline/run_full.py --topic ai4s --mode retime --images all

# Deploy
PYTHONUTF8=1 python pipeline/run_full.py --topic humanoid --mode deploy

# Dry-run (no execution)
PYTHONUTF8=1 python pipeline/run_full.py --topic ai4s --mode curate --source web --dry-run

# Citedby — PDF-first index + default timeline/narrative + localhost open
PYTHONUTF8=1 python pipeline/run_citedby.py \
  --doi 10.xxxx/xxxxx --slug 042_Some_Paper \
  --pdf-first --build-index --serve --open
```

## Safety flags

- `--strict-pdf` — block fuzzy PDF matching; ID (Zotero/DOI/arXiv) only
- PDF match order (`find_pdf`): Zotero attachment path → DOI in filename → arXiv id in filename → **Zotero web snapshot** (`zotero_snapshot_html`: the item's saved text/html attachment rendered to `.cache/zotero-snapshots/<attKey>.pdf`, visible text only — tool/service/dataset pages that never had a PDF no longer receive a fuzzy-matched paper; the first line `[web-snapshot] <url> <saved>` makes `write_review` add a "review the web resource in the same template" note while the paper prompt stays byte-identical so cache keys hold; storage root `ZOTERO_STORAGE_DIR` → `zotero.storage_dir` → `~/Zotero/storage`) → fuzzy (disabled by `--strict-pdf`)
- Duplicate slugs of one Zotero item (different topics, separate reviews): `python pipeline/merge_duplicate_slugs.py --pairs keep:drop --item-key keep=KEY --execute`, then related-papers `--execute` per kept slug, `build_bibliography_db.py --finalize`, `build_topic_index` / `build_search_index`. `dedup_text.py` remains the tool for slugs that share one text.md.
- `--slugs A,B,C` — restrict to specific slug prefixes
- `--dry-run` — print plan, no execution
- `--skip-dedup` / `--dedup-execute` — control Zotero dedup preflight
- `--yes` — bypass `--mode rebuild` confirmation gate

## Concurrency (Anthropic Tier 4 default)

`run_full.py --concurrency` and `run_update_force.py --concurrency`
control per-paper review parallelism. Default 16 (Tier 4). Lower
tiers should drop:

| Tier | Recommended |
|------|-------------|
| Free / 1 | 2–4 |
| 2 | 6–8 |
| 3 | 10–12 |
| **4** | **16–20** |

Phase 2 added per-category parallelism for the post-review phase:
- `CAT_SUMMARY_PARALLEL` (default 8) — Haiku per-category summaries
- `TIMELINE_NARRATIVE_PARALLEL` (default 8) — Opus per-category narratives
- `TIMELINE_IMAGE_PARALLEL` (default 3) — PaperBanana per-category images. Each image
  runs in its own worker process (`lib/paperbanana_worker.py`): PaperBanana changes
  the process cwd and keeps event-loop-bound clients in module globals, so threads
  could not share it. A stuck worker is killed on stdout idle (10 min) or wall (30 min)
  and the candidate is retried on the Gemini schedule. Reference diagrams for the
  planner are chosen locally (`lib/paperbanana.rank_references`, BM25 over the
  PaperBananaBench pool): PaperBanana's own Retriever sent the first 200 reference
  methodology sections — 815K tokens — to Gemini 3.1 Pro for every image, ~$3.3
  per image at the long-context rate (~$620 for the 190 images of 2026-12-24/25).
  The planner prompt that remains is ~88K tokens (10 examples with images).

Wall-clock for finalize phase: ~25 min → ~6 min at Tier 4.

## Python environment

**Standard: single conda env `py312` (Python 3.12).** `requirements.txt`
includes the clustering stack (umap-learn / hdbscan / sentence-transformers),
so topic modeling/classification runs in-process — no subprocess routing.

```bash
conda create -n py312 -c conda-forge python=3.12 pip -y
conda activate py312
pip install -r requirements.txt
brew install --cask temurin   # Java for opendataloader-pdf
```

## Korean network workarounds

- **HuggingFace LFS blocked**: download SPECTER2 via AWS S3 mirror to
  `.cache/base/`, then `topic_modeling.py` auto-detects:

  ```bash
  mkdir -p .cache && cd .cache
  curl -L -o specter2_0.tar.gz \
       "https://ai2-s2-research-public.s3.amazonaws.com/specter2_0/specter2_0.tar.gz"
  tar -xzf specter2_0.tar.gz
  ```

- **arXiv chronic 429**: `search_papers.py --skip-arxiv` (OpenAlex + S2 only)
- **OpenDataLoader fallback**: PyMuPDF takes over silently; install
  Temurin Java to get pdffigures2 structure
- **Related-Papers connections**: `topic_modeling.py` Step 6, the
  `extract_insights.py` connections pass, and `refresh_paper_connections.py`
  retrieve candidates locally: SPECTER2 cosine nearest-neighbour
  ranks fused with title/author BM25 ranks through RRF (`k=60`), up to
  `RELATED_LINKS` per paper per topic (default 5). Cross-topic unions and reverse
  links can exceed that displayed count. LLM explanations are a separate paid
  stage on cache misses: a short Sonnet 5 call (about 2k input tokens per pair)
  over both papers' summaries (title, date, first three authors, classification,
  review essence, truncated `originality.md`; no original text or exact quotes).
  Reasons must be substantive Korean with independently worded reverse reasons.
  Earlier text-grounded explanations are reused from `.cache/relation_explanations/`
  while the paper's `text.md` is unchanged; papers with neither essence nor
  originality summary are skipped. A pair whose explanation is still invalid
  after one repair is cached as unexplainable and left out of the graph, so a
  rerun neither pays for it again nor blocks on it; provider failures still
  stop the run.
  Each reason states the research field/application domain (corpus
  classification labels are passed as hints and checked against the text), the
  shared problem, and method/data/scope differences; reasons that talk about
  retrieval (SPECTER2, embedding, cosine, BM25, RRF) are rejected.
  The LLM does not choose the neighbours. `basis: embedding` and `evidence.cosine`
  retain retrieval provenance; they do not replace the explanation or force every
  relation to `alternative`. Directional follow-up, extension, or counterexample
  claims require supporting paper evidence. This connection stage is not rerun
  by the views-only review refresh.

  Recompute the whole corpus with
  `PYTHONUTF8=1 python pipeline/rebuild_connections.py --recompute` (topic
  embedding caches; missing/changed vectors embedded locally; global store
  atomically replaced under the exclusive corpus lease; all indexed topic
  memberships included, even those without existing connection files).
  Views (including `_cross`), pages, `review.md` Related Papers blocks, and
  networks are rebuilt, and the existing bibliography DB is synchronized.
  `--recompute --dry-run` only reports the plan; it does not extract or embed.
  A single-topic run (`topic_modeling` / `extract_insights`) updates the global
  store and then re-derives every other topic's view from it, because topics
  share papers: a view left as it was would carry an older copy of a re-explained
  pair, and the import below refuses conflicting copies.
  `sync_paper_connections.py --import` imports only embedding edges and refuses
  incomplete inputs before replacing data. Generated `paper_connections` rows
  retain their explanation model, quotes, reverse reasons, and numeric cosine;
  older neutral embedding rows retain `model = none:embedding`. Similarity alone
  never establishes a causal or citation relationship.

## Schema v1 frontmatter (Phase 3)

Every `docs/papers/{slug}/review.md` carries YAML frontmatter
populated by `inject_frontmatter.py`. Readers prefer frontmatter over
body-regex parsing when `schema_version: v1` is present.

```yaml
---
title: "<full paper title>"
authors: ["First Last", ...]
date: "2021-07-15"
doi: "..."
primary_topic: ai4s
primary_category: "..."
all_categories: [...]
sub_categories: {"Category": "Sub-category", ...}
sub_category: "..."
scores:
  novelty: 5
  technical: 5
  significance: 5
  clarity: 4
  overall: 5
score: 5
essence: "..."
tags: [paper, ai4s, "ai4s/category-slug/sub-slug", ...]
schema_version: v1
---
```

Migration script: `pipeline/_archive/migrate_to_toolschema.py` (one-time, now archived). Originals are
preserved at `docs/papers/.legacy/{slug}_v0.md`. Re-running the
migration is idempotent (existing backups are kept).

## LLM tool-use + cache

Phase 3 migrated `write_review` and `extract_insights.cross_category`
to Anthropic tool-use schemas. Responses are forced into the schema
shape; the SDK retries on mismatch. Post-hoc fixers
(`fix_python_list_literals`, `fix_figure_paths`, `fix_evaluation_format`,
`validate_review_format`) are no longer invoked.

Each tool-use call is wrapped in `api._llm.cached_call` keyed on
`sha256(prompt || model || schema_version)`. Cache layout:

```
docs/papers/{slug}/.llm_cache/{hash}.json     # per-paper (write_review)
docs/{topic}/.llm_cache/{hash}.json           # per-topic (insights)
```

A re-run of `--mode rebuild` on an unchanged paper costs zero LLM
calls. Pass `force=True` to `cached_call` to bypass.

## Figure pre-validator (Phase 4)

`api.extract.pre_validate_figure(png_path)` runs before each Gemini
figure validation call. Heuristics: file size, dimensions, grayscale
variance. Skips ~30% of Gemini calls on obviously-invalid crops while
deferring borderline cases to the LLM.

## Retrieval quality regression

The tracked `pipeline/eval/retrieval_queries.jsonl` corpus contains five fixed
queries for each of the eight current collections. Query vectors are generated
once with Gemini `RETRIEVAL_QUERY` and committed, so routine evaluation is
offline and deterministic.

```bash
# Run all collections and reject recall@5 regressions beyond 0.025
python pipeline/evaluate_retrieval.py \
  --queries pipeline/eval/retrieval_queries.jsonl \
  --vectors pipeline/eval/retrieval_query_vectors.json \
  --all --baseline pipeline/eval/retrieval_baseline.json \
  --min-recall-at-5 0 --strict \
  --output pipeline/eval/results/latest.json \
  --failures pipeline/eval/results/failures.json

# Install the same test on macOS (Sunday 03:17)
scripts/install-retrieval-eval-launchd.sh
```
The installer mirrors only evaluator runtime, tracked corpus, baseline, and the
eight index sidecars to
`~/Library/Application Support/paper-curation/retrieval-eval/`. macOS
LaunchAgents cannot read a repository under `Documents` without TCC approval,
so the scheduled job evaluates this atomic snapshot and writes reports under
`~/Library/Logs/paper-curation/`. Successful orchestrated index rebuilds refresh
the snapshot automatically when the LaunchAgent is installed.

`run_update_force.py` rebuilds `_cross`, then hard-gates the rebuilt source
collection and `_cross` before deploy. The bootstrap labels are BM25 top-1
known-item targets, not exhaustive relevance judgments; therefore the active
gate detects regression from the tracked baseline rather than claiming a
0.95 absolute floor. Review observed failures before adding them to the query
set. Regenerate vectors explicitly after changing query bytes:

```bash
python pipeline/generate_retrieval_vectors.py \
  --queries pipeline/eval/retrieval_queries.jsonl \
  --output pipeline/eval/retrieval_query_vectors.json --force
```

Record measurement-driven model, chunking, or collection changes in
`pipeline/eval/retrieval_decisions.json`; do not revise labels merely to make a
gate pass.

## Citedby operations

`run_citedby.py` is a standalone tool rather than a `run_full.py` mode. For a reviewed
seed paper, pass its slug so all timestamped artifacts stay under that paper:

```bash
PYTHONUTF8=1 python pipeline/run_citedby.py \
  --doi 10.xxxx/xxxxx \
  --slug 042_Some_Paper \
  --pdf-first --build-index --serve --open
```

Default behavior and controls:

- Timeline narrative and PaperBanana image are **on by default**. Use
  `--no-timeline` only for a deliberately text-only or fast run.
- Timeline candidate generation and critique have a **1800-second wall-clock cap**.
  A timeout does not discard the report: the narrative and remaining sections are
  still written, with the image failure shown explicitly.
- `--pdf-first` applies the evidence order corpus review > Zotero PDF > abstract >
  title. Use `--build-index` with it to write `_citedby_index.json` plus the
  int8 embedding sidecar from those enriched sources.
- With `--topic`, the topic filter uses the OpenAI Decision API (`gpt-6-luna`)
  whenever an OpenAI credential resolves (`OPENAI_API_KEY` or `credential:openai`
  in the OS keyring; plaintext `config.json` keys are never read): one predicate question
  per paper, 15 papers per call, kept when the probability is at least 0.5
  (`TOPIC_THRESHOLD` in `lib/citedby/topic_filter.py`). Passing papers carry
  `topic_probability` in the report export. A batch whose Decision call fails
  (network, refusal of the whole request, answer-count mismatch) is judged by the
  existing LLM JSON cascade instead and carries `topic_reason`. Decision answers
  are cached under the run's LLM cache dir, so a re-run with the same topic makes
  no call. Requires `openai>=3.35`; `doctor.py` section 2c flags an older SDK.
- `--serve` reuses a healthy paper-curation server or starts one; `--open` launches
  the generated `http://localhost:8000/...` URL. Do not open the report as
  `file://` when using Deep(er) Research.
- The report and Deep(er) Research result have separate PDF, Markdown, Obsidian,
  and Audio controls. Screen links open local corpus reviews, print links switch
  to DOI/arXiv/source URLs, and Obsidian links target review Markdown or generated
  evidence notes.
- The local server must return 200 from `/api/health`. `/api/embed` needs
  `GOOGLE_API_KEY`; `/api/citedby-answer` uses the configured answer providers.
  A `304` for `_citedby_index_emb.bin` is a normal browser-cache hit.

Re-running the same command creates a new timestamped report and reuses available
corpus chunks, embeddings, and cached analysis. Source failures are soft: available
providers continue, and the final report records the surviving evidence.

## Deploy (Option O-1)

로컬 사용이 기본(Core)입니다. 외부 공유가 필요하면 **3-계층 split-host** 구조로 자동 배포됩니다:

| 계층 | 역할 | 내용 |
|------|------|------|
| **Cloudflare Workers (Static Assets + Function)** | 공개 페이지, 질의 임베딩, Audio Overview | 임시 `dist-public/`에 선별한 공개 파일과 `worker/index.js` |
| **GitHub `gh-pages` 브랜치** | 진입 URL → Cloudflare 리다이렉트 | 토픽별 리다이렉트 스텁 (1KB 미만), `jehyunlee.github.io/paper-curation/{topic}/` → 운영자가 설정한 Cloudflare URL |
| **GitHub `master` 브랜치** | 코드·설정·README | 대용량 `docs/papers/`, `docs/{topic}/` 콘텐츠는 `.gitignore`로 제외 |

배포 전에 `python pipeline/check_public_assets.py`로 공개 토픽·논문·파일 수를 확인한다.
`--files`를 붙이면 로컬에서 상대경로 목록도 볼 수 있다. 기본 점검은 렌더링을 생략한다.
`python pipeline/check_public_assets.py --stage`는 임시 폴더에 실제 공개 사본을 만들어
검색 색인의 최신 상태, 파일 목록 및 공개 내용을 검증한 뒤 폐기한다. 두 점검 모두 업로드하지 않는다.
루트와 논문 폴더의 `_papers_index.json`은 모두 제외한다. 배포 시에는 공개용으로 렌더링한 사본도 검사한다.

사이트 전체가 한 번에 교체된다. `--topic`은 작업의 기준 토픽이고, 실제 전송 범위는 공개 가능한
토픽 전체다. `prepare_deploy.py --topics`에 목록을 명시하면 전체 공개 목록과 일치해야 한다.
`run_feature.py`의 `publish` 요청에는 공개 토픽을 지정한다. 계획의 `public_topics`로 전체 범위를 확인한다.
저장소 루트에서 직접 Wrangler를 실행하지 않는다. 배포 도구가 임시 폴더에 구성 파일과 공개 자산을 함께 준비한다.

```bash
# 배포 (환경변수 필요: CF_API_TOKEN + CLOUDFLARE_ACCOUNT_ID)
PYTHONUTF8=1 python pipeline/run_full.py --topic my_topic --mode deploy
```

자동 처리:
- `--push`는 임시 폴더에서 공개용 HTML과 연결·검색 파일을 준비하고 PNG를 WebP로 변환합니다. 로컬 원본을 유지합니다.
- 공개 사본의 라이선스 제한과 로컬 식별자·비밀값 노출 여부를 검사합니다.
- `npx wrangler deploy` → Cloudflare 업로드 (해시 기반 증분 업로드) + Worker 함수 동시 배포
- gh-pages 리다이렉트 스텁 idempotent 동기화 (새 토픽 자동 감지, 변경 없으면 푸시 스킵)
- Cloudflare 200 OK 검증 (최대 5분 폴링)
- master에는 **코드·설정 변경만** commit + push (대용량 콘텐츠는 `.gitignore`)

환경변수 발급: Cloudflare Dashboard → My Profile → API Tokens → "Edit Cloudflare Workers" 템플릿.
```cmd
setx CF_API_TOKEN "..."
setx CLOUDFLARE_ACCOUNT_ID "..."
```

**Custom domain (권장)** — `wrangler.toml` 의 `[[routes]]` 블록에 `pattern = "your-subdomain.your-domain.tld"` + `custom_domain = true` + `zone_name = "your-domain.tld"` 를 박으면 `wrangler deploy` 가 Cloudflare DNS · SSL · 라우팅까지 자동 설정합니다. 동시에 `prepare_deploy.py` 의 `CF_BASE_URL` 도 같은 값으로 갱신해야 gh-pages 스텁이 새 도메인을 가리킵니다. workers.dev 기본 도메인으로도 동작은 하지만 메일 도메인 일관성을 위해 custom domain 권장.

**Cloudflare Worker secrets (이메일 + 질의 임베딩)** — `worker/index.js` 가 두 라우트를 노출합니다: `/api/audio-email` ([Resend](https://resend.com) API 로 MP3 첨부 메일 발송) + `/api/embed` (`gemini-embedding-001` 질의 임베딩 프록시 — 독자가 키 없이 검색하도록). `wrangler secret put` 으로 등록:

```bash
npx wrangler secret put GOOGLE_API_KEY    # /api/embed 질의 임베딩 프록시용 (gemini-embedding-001, 필수)
npx wrangler secret put RESEND_API_KEY    # Resend 대시보드의 re_xxx 키 (이메일 발송 필수)
npx wrangler secret put AUDIO_FROM        # 예: "Paper Curation <noreply@your-domain.tld>" (도메인 verify 필요)
npx wrangler secret put AUDIO_REPLY_TO    # 답장이 갈 운영자 메일, 예: "you@gmail.com" (선택)
```

- `GOOGLE_API_KEY` 가 없으면 `/api/embed` 가 실패해 Deep Research 검색이 동작하지 않습니다 (배포 시 필수). 로컬에서는 `pipeline/serve_local.py` 가 같은 역할을 합니다.

**오프라인 Deep Research (인터넷 없이, 로컬 전용)** — 비행기처럼 망이 없을 때 검색은 이 컴퓨터의 Ollama 임베딩으로, 답변은 oMLX Qwen3.8-Flash-Next 로 돌린다.

```bash
ollama pull qwen3-embedding:4b-q8_0                       # 질의·문서 임베딩 (1회)
python pipeline/build_offline_index.py --all               # _cross 먼저, 이후 토픽은 캐시 적중
python pipeline/build_offline_index.py --topic ai4s        # 토픽 하나만
python pipeline/serve_local.py                             # http://127.0.0.1:8000/<topic>/
```

- 출발 전에 만든다. `_cross` 전체(약 7만 chunk) 최초 임베딩은 M5 Max 에서 수 시간 걸리므로 `tmux` 에서 돌린다. 벡터는 `.cache/offline_embeddings.sqlite` 에 배치마다 커밋돼 중단해도 이어서 돌고, 게시 인덱스가 갱신되면 새 chunk 만 임베딩한다.
- 한 번 만들고 나면 따로 돌릴 필요가 없다. 리뷰 뒤 화면 갱신(`refresh_paper_views`)과 `run_update_force` 가 게시 인덱스를 다시 만든 다음 `build_offline_index.py --refresh` 로 해당 토픽과 `_cross` 의 오프라인 인덱스를 따라 갱신한다(새 chunk 만, 수십 chunk 에 10초 안팎). 오프라인 인덱스가 하나도 없는 컴퓨터(맥미니 등)는 건너뛰고, 오프라인 인덱스가 있는데 Ollama 나 모델이 없으면 갱신이 실패로 보고된다 — 그대로 두면 loopback 페이지가 새 논문이 빠진 오프라인 인덱스를 쓰기 때문이다.
- 토픽 페이지를 `localhost`/`127.0.0.1` 로 열면 `_search_index.offline.json` 을 우선 로드하고, `serve_local` 이 질의를 같은 로컬 모델로 임베딩한다. 오프라인 인덱스가 없거나 `serve_local` `/api/health` 가 `offline_embed_model` 을 알리지 않으면(Ollama·모델 없음, 구버전 서버) 게시 인덱스(Gemini)로 돌아간다.
- `open*.command` 는 8000 에 떠 있는 서버의 `/api/health` `code_version` 이 체크아웃 코드(`serve_local.py --code-version`)와 다르면 서버를 다시 띄운다. 예전 코드로 몇 주씩 떠 있던 서버는 `/api/local-llm` 이 없어 💻 체크박스가 숨고, 오프라인 인덱스 질의를 Gemini 벡터로 답했다. 이미 열려 있던 탭은 새로고침해야 새 페이지(모델 이름·체크박스)가 보인다. `open_cross.command` 는 통합 인덱스 병합 뒤 오프라인 `_cross` 인덱스도 `--refresh` 로 따라 갱신한다.
- 답변은 기본적으로 입력한 API 키의 클라우드 모델이 만든다. Deep 패널의 **💻 local model** 을 체크한 동안만 oMLX 서버(`127.0.0.1:8001`, `Qwen3.8-Flash-Next-oQ4e-mtp`)가 답한다. 페이지를 열 때마다 해제 상태로 시작하고, oMLX 가 떠 있고 loopback 으로 열었을 때만 보이며, 배포본(Cloudflare)에는 없다. `serve_local` 이 `/api/local-llm` 으로 중계하며 oMLX 키는 `OMLX_API_KEY` 또는 키체인 `omlx-local`(`flashnext` CLI 와 같은 항목)에서 서버가 읽는다. API 키가 필요 없고 웹 검색은 꺼지며, 재정렬(rerank)은 건너뛴다.
- 로컬 답변은 thinking 을 켠다. 브라우저가 매 호출에 `thinking_budget`(`localThinkingTokens()`: 16,384, 컨텍스트 창의 1/4 이하)을 보내면 oMLX 가 그 토큰 수에서 추론을 강제로 닫고 `reasoning_content` 로 따로 흘린다(상태줄에 "생각하는 중... (N자)"). 추론분과 답변분은 합쳐 창의 절반을 넘지 않고 프롬프트 맞춤은 둘을 함께 비워 두며, 로컬 planner 제한 시간은 10 분에 추론분(25 tok/s 가정)을 더한 약 21 분이다. thinking off 는 리뷰 평가(2026-12-11, 같은 8편)에서 2.50/5, 8편 중 6편에 중국어·아랍어 조각이 섞였고 on 은 3.93/5 였다.
- Flash-Next 컨텍스트 창은 256K(`~/.omlx/model_settings.json` 의 `max_context_window: 262144`, 모델 최대)다. 125B MoE(활성 6B) 본체 약 71GB 는 GPU 에 올리고, 51B n-gram 임베딩(29.8GiB)은 `qwen4_ple_ssd_offload: true` 로 SSD 에서 mmap 으로 읽는다(전부 상주시키면 약 105GB 라 다른 작업과 같이 못 돈다). 이 맥(M5 Max)에서 로드 약 21 초, 생성 약 75 tok/s, 2.6 만 토큰 프롬프트 약 12 초. oMLX 관리 화면이나 `PUT /admin/api/models/<id>/settings` 로 바꾸면 재시작 없이 반영된다. 창을 넘는 근거는 뒤 논문부터 빠진다.
- 오프라인 파일은 `docs/.assetsignore` 로 배포에서 빠진다 (Worker 는 Gemini 로만 질의를 임베딩하므로 쓸 수 없다). 토글은 `build_topic_index.py` 로 페이지를 다시 만든 토픽에만 나타난다.
- `RESEND_API_KEY` 가 비어 있으면 `/api/audio-email` 이 503 을 반환하고, 클라이언트는 다운로드만으로 fallback 합니다.
- `AUDIO_FROM` 의 도메인은 Resend 에서 SPF/DKIM/DMARC TXT 3개를 등록해 verify 해두어야 임의 수신자에게 발송할 수 있습니다 (verify 전엔 Resend 계정 메일 1명만 가능).
- 로컬 빌드 시 운영자 본인 메일을 미리 박아두려면 `config.json` 에 `"local_emails": ["a@b.com", ...]` 또는 환경변수 `PAPER_CURATION_LOCAL_EMAILS="a@b.com,c@d.com"`. 배포 시 자동 strip 됩니다.

---


## Bibliography DB operations

The bibliography DB is the persistent memory layer for author, institution, country, DOI/URL, journal, date, Zotero key, and local review-directory queries. It is collection-independent and must be checked after corpus changes.
The Mac mini's `.cache/bibliography.sqlite3` is canonical. The MacBook keeps a local copy; `pipeline/sync_bibliography_db.py --pull` runs before review generation and `--push` runs afterward. Google Drive is backup/transport only, not a live SQLite volume.
Review generation also writes `.cache/review_progress.json`. The live phase label cycles through `PDF 매칭 → text.md 추출 → figure 추출 → review.md 생성 → HTML 변환`, while the log includes the completed/total percentage.
Bootstrap establishes generation zero only when the remote object and manifest are unchanged; run it once before the first CAS-protected push:
```bash
python pipeline/sync_bibliography_db.py --bootstrap
```
Every publish supplies the immutable pull/bootstrap receipt as `--base-receipt` (and
migration receipt when applicable). A strict affiliation generation also supplies the
complete all-or-nothing artifact set; each role is stored as an immutable hash-addressed
object and the descriptor is installed after the cohort, decisions, and ledger:
```bash
python pipeline/sync_bibliography_db.py --push \
  --base-receipt .cache/bibliography.base.json \
  --migration-receipt .cache/bibliography-migration.json \
  --cohort .cache/affiliation-frozen-cohort.json \
  --decisions .cache/affiliation-decisions.json \
  --ledger .cache/affiliation-ledger.jsonl \
  --generation-descriptor .cache/affiliation-generation.json

# The second host fetches/fast-forwards Git first, then stages and verifies every
# declared object before taking the local writer flock and installing descriptor-last.
python pipeline/sync_bibliography_db.py --pull \
  --cohort .cache/affiliation-frozen-cohort.json \
  --decisions .cache/affiliation-decisions.json \
  --ledger .cache/affiliation-ledger.jsonl \
  --generation-descriptor .cache/affiliation-generation.json \
  --phase-receipt .cache/affiliation-pull-phase-receipt.json
```
Every valid pull creates an attempt-unique `in_progress` journal under
`.cache/affiliation-pull-phase-receipts/` before fetching the authority, then
atomically finalizes that same record and updates the shown latest-receipt path
(the shown path is also the default). Final attempt records are never reused.
They record UTC phase duration, exact monotonic writer-lock request,
acquisition, successful release, and derived wait/hold durations; typed
acquisition/release outcomes; the 120-second timeout budget and
timeout/busy/failure counts; manifest revalidation counts; descriptor-last
status; and installed DB/base/migration/artifact hashes. Pull fsyncs every
staged file before replacement and every installed file and destination
directory in descriptor-last order. Immediately before the first active-file
replacement it writes the durable install journal
`.cache/bibliography.pull-install.json`. Strict readers reject that journal; a
later pull under the writer lock reinstalls the current authority generation
in full, completes all durability barriers, clears/fsyncs the journal, and
reports the observed recovery count/status. The attempt-unique record is the
sole audit authority and is finalized before the shown latest path is updated.
An attempt-finalization error leaves the durable record `in_progress`, never
publishes a successful latest copy, and fails the command. The latest path is
best-effort discovery only: failure to refresh it emits the authoritative
attempt path but does not rewrite or invalidate a successfully finalized
attempt. Failed pulls finalize a failed attempt record before returning the
primary error. Custom receipt paths that alias any managed generation output by
resolved filesystem identity, hard link, Unicode normalization, or case
variant—or that enter the immutable attempt directory—are rejected before
authority access.
A missing, partial, or hash-mismatched declared artifact fails closed. All subsequent
migration/publish operations use the immutable pull/base receipt, not a reconstructed
receipt.

```bash
# Institution-centered literature search
PYTHONUTF8=1 python pipeline/query_bibliography.py --institution "Cambridge" --sort date

# Country / author / journal filters
PYTHONUTF8=1 python pipeline/query_bibliography.py --country "United Kingdom" --json
PYTHONUTF8=1 python pipeline/query_bibliography.py --author "Yuan" --sort date --desc

# Completeness gate
PYTHONUTF8=1 python pipeline/check_bibliography_db.py --strict
```

Registry updates must be projected before publication. The strict checker rejects stale registry/baseline/correction projections, any remigration-required marker, relationship-row drift, and every observation slot without exactly one current version; terminal superseded slots retain one current `superseded` observation.

```bash
# Controlled local migration; creates a verified backup and receipt.
# The base receipt comes from the last successful sync pull/bootstrap.
python pipeline/repair_bibliography_institutions.py \
  --db .cache/bibliography.sqlite3 \
  --base-receipt .cache/bibliography.base.json --execute
python pipeline/check_bibliography_db.py --strict

# Local rollback restores the verified pre-migration backup and deliberately
# leaves a remigration-required marker, which blocks push until migration reruns.
python pipeline/repair_bibliography_institutions.py \
  --db .cache/bibliography.sqlite3 --rollback

# Published rollback never rewinds the manifest. It republishes a retained
# immutable object as a newer CAS generation, binds the migration receipt,
# and forces a controlled remigration before the next push.
python pipeline/sync_bibliography_db.py \
  --rollback-generation <older-generation> \
  --migration-receipt .cache/bibliography.sqlite3.affiliation-migrate.json
```

The DB is stale when its paper count differs from `docs/papers/_papers_index.json`. After Zotero ingestion, forced rebuilds, or review corpus changes, run the builder with `--all` on the Mac mini worker before treating institution statistics as current. Institution spelling changes must be added to `institution_aliases`, not patched in individual queries.

Institution naming (official ROR English names, parents, affiliation numbers, watermarks, one-line strings, stated city/country, and source priority: DOI-looked-up OpenAlex links stay only when the paper text names the institution) is applied by the last step of every build and `finalize`. Every generated review writes its paper into the DB of the corpus it was registered in through the `bibliography` view-refresh step (`build_bibliography_db.py --review <slug> --offline`); on a laptop that is the local DB, which the Mac mini pull/push protocol still governs. A wrong link, name, city or country found in review is fixed by adding a rule with a `reason` to `pipeline/data/institution_corrections.json`, never by editing rows: rows are rebuilt and the rule is what survives. Preview with `python pipeline/normalize_institutions.py`, write with `--apply` on the Mac mini (canonical DB), then run the strict checker and push. The pass needs a ROR index with the wikipedia/city columns (`python pipeline/lib/ror_index.py`); refresh pinned titles with `--refresh-wikipedia` when the result reports `wikipedia_unrefreshed`. See [Attribution — institution naming](attribution.md#기관명-정규화).

## Recovery flows

```bash
# Audit PDF↔review mismatches
PYTHONUTF8=1 python pipeline/run_full.py --topic ai4s --mode audit

# Delete artifacts for high-confidence mismatches
PYTHONUTF8=1 python pipeline/run_full.py --topic ai4s --mode fix-matching --yes

# Re-review cleaned slugs
PYTHONUTF8=1 python pipeline/run_full.py --topic ai4s --mode rebuild --slugs <list> --strict-pdf

# Validate
PYTHONUTF8=1 python pipeline/run_full.py --topic ai4s --mode validate --yes  # --yes → --strict
```

## Topic configuration

Each topic ↔ Zotero collection is in `config.json`:

```json
{
  "zotero": {
    "collections": {
      "ai4s": "WKEZLEE8",
      "scisci": "3KVIDDKH",
      "humanoid": "...",
      "physical-ai": "..."
    }
  }
}
```

`docs/.assetsignore` controls which topics ship to Cloudflare.

## See also

- `CLAUDE.md` — codebase-wide Claude Code guidance
- `SKILL.md` — the user-facing skill dispatcher (this trigger entry)
- `pipeline/api/__init__.py` — programmatic API (25 functions)
- `pipeline/api/_llm.py` — caching helpers for LLM calls
- `pipeline/api/extract.py` — figure pre-validation heuristics
