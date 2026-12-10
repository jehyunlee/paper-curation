# AGENTS.md

This file provides guidance to Codex (Codex.ai/code) when working with code in this repository.

## Project Overview

검색은 두 모드다. 기본 `hybrid`는 아래의 Google 임베딩 경로이고,
`build_search_index.py --mode bm25`는 API 키·NumPy·벡터 없이 내용 인덱스를 만든다.
BM25 인덱스의 브라우저 답변은 Google 질의 임베딩 없이 선택한 LLM만 사용한다.

Academic paper curation pipeline. The P1 shared single-PDF review endpoint defaults to Anthropic `claude-sonnet-5-5`; OpenAI and Google are explicit review-provider choices, not automatic fallbacks. The existing Chat/Deep Research surfaces remain independently multi-provider (Anthropic/OpenAI/Google). The explicit full workflow can fetch papers from Zotero, review and classify them, and publish a searchable HTML index with per-paper review pages. Topic pages expose a **Deep Research UI** that performs client-side RAG against a pre-built embedding index (Google `gemini-embedding-001`, 768d int8, task-typed) and streams provider-selected answers with `[ref:N]` citations and inline figures. Retrieval is hybrid BM25+dense fused with RRF and LLM re-ranked; query embeddings are computed for the reader by the worker `/api/embed` route (deployed) or `pipeline/serve_local.py` (local), so readers need no API key for retrieval — keys (BYOK) are only for answer generation.

- **Topics**: Configured per-user in `config.json` (e.g., `ai4s`, `scisci`, `bioml`). Per-topic Core-1 search keywords are configurable via the `search_keywords` block (`{topic: {primary: [...], secondary: [...]}}`); `ai4s`/`scisci` ship built-in defaults, so new topics add their own there.
- **Deploy architecture** (split hosting):
  - **Cloudflare Workers (Static Assets + Functions)** serves the full content at the custom domain `paper-curation.jehyunlee.dev` (the `CF_BASE_URL` constant in `prepare_deploy.py`, provisioned via the `[[routes]]` block in `wrangler.toml`; the default `*.workers.dev` URL also resolves but is not the canonical one). `pipeline/prepare_deploy.py` runs `npx wrangler deploy` (token via `CLOUDFLARE_API_TOKEN`/`CF_API_TOKEN` + `CLOUDFLARE_ACCOUNT_ID`). Uploads everything under `docs/` except entries in `docs/.assetsignore` (ai4s/scisci are local-only). `worker/index.js` exposes two routes that need wrangler secrets (`wrangler secret put`): `/api/embed` (Deep Research query embeddings — `GOOGLE_API_KEY`) and `/api/audio-email` (Audio Overview email — `RESEND_API_KEY`).
  - **GitHub `gh-pages` branch** holds tiny redirect stubs only — one `{topic}/index.html` per deployable topic that `meta refresh` + `window.location.replace()` to the Cloudflare URL. Synced idempotently by `prepare_deploy.py`.
  - **GitHub `master` branch** holds only code, `config.example.json`, `wrangler.toml`, and `docs/.assetsignore`. `docs/papers/`, `docs/humanoid/`, `docs/physical-ai/`, etc. are `.gitignore`'d to keep the repo small (full content lives only on Cloudflare + local).
  - User access: `jehyunlee.github.io/paper-curation/{topic}/` → gh-pages stub → Cloudflare URL → full content.
- **Language**: All reviews are written in Korean with technical terms in English

## Installation Flow (Codex)

사용자가 "여기에 paper-curation을 설치해줘: https://github.com/jehyunlee/paper-curation" 같은 요청을 하면, 아래 순서대로 진행한다.

### Step 1: Clone & Dependencies
```bash
git clone https://github.com/jehyunlee/paper-curation.git
cd paper-curation
pip install -r requirements.txt
```

### Step 2: Keyless setup
```bash
PYTHONUTF8=1 python pipeline/setup.py
```

기본 setup은 완전 비대화형이다. `{"zotero":{"collections":{}}}` 형태의 최소
config를 만들고 `docs/papers/`를 생성한 뒤 SKILL.md를 생성·설치한다. 기존
non-secret config field는 보존하고 저장 시 legacy `zotero.api_key`만 제거한다.
API 키를 묻거나 env에서 config로 복사하거나 새로 저장하지 않는다.
`--no-install`은 SKILL 설치만 생략하며 SKILL 생성/설치 실패는 nonzero다.

기본 setup에는 network call, Zotero 연결, PaperBanana clone, clustering probe,
전체 pipeline 실행이 없다.

### Step 3: Optional feature requests

기본 setup은 keyless다. 선택 기능은 공유 레지스트리에서 먼저 계획하고 명시적으로
실행한다:

```bash
python pipeline/run_feature.py --list
python pipeline/run_feature.py --request feature-request.json
python pipeline/run_feature.py --request feature-request.json --execute
```

환경변수가 있으면 OS keyring보다 우선한다. 그렇지 않으면 `paper-curation`
keyring service의 `credential:<provider>` reference를 사용한다. secret을 argv,
config, request JSON, 로그에 넣지 말고 `credentials.py`의 stdin 입력만 사용한다.
요율을 알 수 없거나 budget cap을 넘는 요청은 실행하지 않는다. publish/email은
명시적 기능이며 cloud authorization, 수신자, export rights를 별도로 확인한다.

```bash
PYTHONUTF8=1 python pipeline/setup.py --check-feature review
PYTHONUTF8=1 python pipeline/setup.py \
  --check-feature zotero-sync --check-feature semantic-search
```

### Shared feature requests and local review

```bash
# list capabilities; request plans are read-only
python pipeline/run_feature.py --list
python pipeline/run_feature.py --request feature-request.json
python pipeline/run_feature.py --request feature-request.json --execute
```

`--request` takes a JSON file path, never an inline JSON argument. Example file:

```json
{
  "schema_version": 1,
  "feature": "summary",
  "params": {
    "sources": [{
      "id": "test-record",
      "title": "Synthetic validation record",
      "text": "This synthetic software test contains twelve records. It is not a scientific publication."
    }],
    "question": "Report only the dataset size with an exact supporting quote."
  },
  "provider": "anthropic",
  "credential_ref": "credential:anthropic",
  "budget": {
    "max_cost_usd": 1.00,
    "input_per_million_usd": 3.00,
    "output_per_million_usd": 15.00,
    "max_output_tokens": 2000
  }
}
```

The response envelope is `{schema_version,feature,status,steps,outputs,provider?,
model?,provenance?,error?,cost?}`. Unsupported runtime, capability, or permission
remains explicit in `status`. Unknown pricing and budget-cap breaches block
execution. Curio's module panel uses this registry; features remain independently
requested, so a review does not automatically start the full collection workflow,
deployment, publication, or email.

Review defaults to Anthropic Sonnet 5.5 (`REVIEW_MODELS`) without automatic fallback. OpenAI and Google
are explicit review-provider choices using the reviewed schema. The `local`
provider (oMLX `Qwen3.8-Flash-Next-oQ4e-mtp` on loopback) supports summary and chat only, never reviews.

한국어 리뷰는 교육 트랙·편집본을 포함해 `REVIEW_TEMPLATE`의 항목과 순서를 유지한다.
원문에 근거가 없는 항목은 삭제하거나 추정해서 채우지 않고 그 자리에 정확히
`<해당 내용 없음>`이라고 쓴다. 편집 후에는 Markdown뿐 아니라 최종 HTML에서도
제목과 이 표기가 독자에게 그대로 보이는지 확인한다.

Credentials are environment overrides first, then OS keyring service
`paper-curation` via `credential:<provider>` references. Plaintext, null, failed,
and `keyrings.alt` backends fail safely; there is no plaintext config/file fallback.
Never put a secret in argv, request JSON, config, logs, or UI. Store it interactively:

```bash
python -c 'import getpass,sys; sys.stdout.write(getpass.getpass())' | \
  python pipeline/credentials.py --operation write --provider anthropic
```

Shared-corpus writers coordinate reservation, registration, and cancellation
transactions through a common lock and refresh the Curio list. Successful review
generation/regeneration for a registered paper in canonical `docs/papers/` also
refreshes its topic pages, search indexes, and pre-existing interactive networks
(including the relevant existing `_cross` view), and writes that paper into the
corpus's bibliography DB (`build_bibliography_db.py --review <slug> --offline`:
sidecar + PDF ingest, author links, `finalize` with the institution naming rules). A new Curio reservation defers
this refresh until registration commits; an output outside the canonical corpus
remains standalone. An execute request that reuses a complete matching review
bundle can retry the view refresh without generating the review again.

`pipeline/refresh_paper_views.py` is the views-only recovery/catchup entrypoint:

```bash
python pipeline/refresh_paper_views.py --slug 042_Some_Paper
python pipeline/refresh_paper_views.py --all-topics
```

`--all-topics` covers indexed corpus memberships and configured topics, not just
directories with existing output. Existing search mode (`bm25`/`hybrid`), model,
and source policy (source text/personal notes and local-only restrictions) are
retained; a missing search index defaults to hybrid. Cached embeddings are reused,
but hybrid cache misses may require Google embedding credentials and paid calls.
Each rebuilt topic/`_cross` index is then followed by its offline index
(`build_offline_index.py --refresh`, last so local embedding never delays the
published pages): loopback pages prefer the offline index, so a stale one hides
new papers from local Deep Research. Only a machine that uses offline mode (an
offline `_cross` or topic index exists) embeds, and only the new chunks; a topic
with an offline index fails the refresh when Ollama or the model is unreachable.
`run_update_force` runs the same refresh after its `_cross` step.
View failures preserve the generated review, report failed/partial steps and a
retry command, and must not be reported as indexing complete. Retry the helper,
not a paid review or a full rebuild. This refresh does not classify the corpus,
recompute related-paper connections, regenerate timelines, re-ingest other papers
into the bibliography DB, deploy, publish, or email. Those remain separate stages; publication and email
require explicit requests and separate export-rights, recipient, and cloud checks.

`keyword-search` and `semantic-search` accept `params.operation` of `query` or
`build` (default `query`). `bibliography-update` is the independent local DB stage:
`--changed-only --skip-zotero --offline --no-email` ingests changed records without
Zotero sync, online enrichment, or email; enrichment is optional.

### Comprehensive workflows remain explicit

Zotero 수집의 기본 범위는 **AI4S ∪ SciSci**다. 이 설치의 `config.json`은
`zotero.intake_topic: "ai4s+scisci"`를 사용하며, `run_update_force.py`에서
`--topic`을 생략할 때만 적용된다. `ai4s`, `scisci`의 기존 컬렉션 매핑과
명시 `--topic`의 의미는 바꾸지 않는다. `run_full.py`는 계속 `--topic`이
필수이므로 Zotero 합집합 수집에는 `--topic ai4s+scisci --mode curate --source zotero`를
명시한다. 기본값 수정만으로 진행 중 작업을 다시 시작하거나 전체 리뷰를 실행하지 않는다.

`ai4s+scisci` 수집은 이름이 비슷한 한 컬렉션에 의존하지 않고 **현재 ai4s 컬렉션과
scisci 컬렉션을 각각 읽어 item key로 합친다**. `zotero.collection_unions`로 다른
합집합도 정의할 수 있다. 기존 `get_collection_key()`와 단일 주제 도구의 의미는
유지한다. 합집합 `run_full`에서는 한 컬렉션 기준 삭제를 수행하는 `sync_zotero`
단계를 자동 실행하지 않으며, 기존 로컬 리뷰를 없애지 않는다. 합집합 수집은
Zotero 소속을 변경하지 않고 리뷰 생성 자체는 여전히 명시 실행 작업이다.
입력 컬렉션 소속은 기존 리뷰의 `topics`를 다시 판정하거나 덮어쓰는 명령이 아니다.
기존 topic은 보존하고 신규 리뷰는 선택한 합집합 view로 분류한다. AI4S KG는
로컬 완료 인덱스의 모든 topic을 읽으므로 이 topic 표시로 논문을 제외하지 않는다.

`pipeline/run_full.py --topic {alias} --mode curate --source zotero` 같은 기존 전체
workflow는 별도 명령이며 Zotero/Anthropic/Google 등 그 workflow의 설정과
environment credential이 필요하다. Email/deploy에는 Resend 등 해당 option의
credential이 추가로 필요하다. Timeline에 쓸 PaperBanana도 운영자가 별도로
설치·설정하며 setup이 clone하지 않는다.

## Architecture

### Central Data Store

`docs/papers/` is the single source of truth for all paper content:
- `docs/papers/_papers_index.json` — master index (965 entries) with metadata, categories, scores
- `docs/papers/{NNN_Slug}/review.md` — Korean review in structured markdown
- `docs/papers/{NNN_Slug}/index.html` — generated from review.md by `review_to_html.py`
- `docs/papers/{NNN_Slug}/figures/*.webp` — extracted figures (PNG→WebP for deploy)

### Topic Views

`docs/ai4s/` and `docs/scisci/` each contain:
- `index.html` — category-grouped card view (generated by `build_topic_index.py`)
- `network.html` — D3.js force-directed network visualization (generated by `generate_network.py`)
- `_new_classification.json` — category definitions + paper→category assignments
- `_category_summaries.json` — per-category descriptions, sub-themes
- `_timeline_narrative.json` — executive summary + category analyses (Korean)
- `_category_narratives.json` — per-category narrative cache for timeline generation
- `_method_text_*.txt` — methodology narrative per category
- `category_timeline_*.png` — per-category timeline images (PaperBanana)

### Shared Modules

`pipeline/lib/` contains shared utilities:
- `categories.py` — `CATEGORIES_BY_TOPIC` (canonical category lists) + `category_slug()` (name→filesystem slug)
- `paperbanana.py` — PaperBanana wrapper (path management, agent init, diagram generation). Image model: `gemini-nano-banana-3` (Nano Banana 3), set in PaperBanana's gitignored `configs/model_config.yaml` and its template; PaperBanana treats a call as image generation by its `IMAGE` response modality, not by the model name
- `text_providers.py` — Google text calls use `gemini-4-neon` (BYOK Deep/Deeper Research, citedby, default Google provider). Thinking models bill reasoning inside the output cap, so every Google call and every Anthropic call in `ANTHROPIC_JSON_OUTPUT_MODELS` (adaptive thinking) gets `REASONING_ALLOWANCE` (16,384) on top of the visible budget; `output_token_bound(provider, model, n)` is the billed bound that budget estimates must use. Without it Sonnet 5.5 spent 1,291 of the 2,500-token Data Artifacts cap on thinking and the review failed as truncated. Those Anthropic calls stream (`messages.stream`), because the SDK refuses a non-streaming call whose cap could run past 10 minutes. Anthropic models in `ANTHROPIC_JSON_OUTPUT_MODELS` (Sonnet 5.5, Opus 5.5) reject a forced `tool_choice` with HTTP 400, so they receive the schema through structured outputs (`output_config.format`, SDK `transform_schema`); other Anthropic models keep the forced `emit_*` tool. Range/length keywords the grammar drops are still enforced by `_validate_schema_shape`
- `dateutil.py` — Date parsing and formatting utilities

### Pipeline Scripts (execution order)

| Step | Script | Purpose |
|------|--------|---------|
| Entry | `pipeline/run_full.py` | 3-axis orchestrator (`--mode/--source/--images`). Chains all steps below in the right order; also exposes `--mode audit/fix-matching/dedup/validate` as standalone tool entrypoints |
| 0 | `pipeline/search_papers.py` | arXiv/S2/OpenAlex search + dedup + relevance filter |
| 0 | `pipeline/register_zotero.py` | Zotero registration + PDF download |
| 0 | `pipeline/sync_zotero.py` | Sync deletions/renames from Zotero |
| 0.5 | `pipeline/dedup_zotero.py` | Zotero collection dedup (title60 + DOI + arXiv + PDF). Preflight (dry-run) auto-integrated into `run_update_force` |
| 0.6 | `pipeline/merge_duplicate_slugs.py` | **코퍼스 slug 병합** — 한 Zotero 아이템이 토픽별 sync 로 두 slug 가 된 경우(각자 추출·리뷰·다른 토픽). `dedup_text.py` 는 같은 text.md 일 때 한쪽을 삭제만 하므로 토픽 소속이 사라진다 → 이 도구는 keep.topics 에 drop 토픽을 합치고 zotero_item_key 를 채운 뒤 drop 을 인덱스·디렉토리·분류·연결·임베딩 캐시·UMAP 좌표·요약/인사이트 사이드카에서 제거/리매핑, wiki-link 리디렉트, drop 디렉토리는 `.cache/merge-backups/<ts>/` 에 tgz. 정식본 규칙 `choose_keep`: Curio 마커 > 인덱스 키 일치 > Zotero DOI 일치 > 제목 일치 > 토픽 수 > 점수 > 낮은 번호. 기본 dry-run, `--pairs keep:drop,...` `--item-key keep=KEY` `--execute`. 실행 후 keep 마다 related-papers `--execute`(새 토픽 분류+연결) → `build_bibliography_db.py --finalize` → `build_topic_index` / `build_search_index` |
| 1 | `pipeline/run_update_force.py` | Full batch: Zotero fetch → PDF parse → figure extract → **Zotero↔text sanity gate** → review → HTML. ID-first `find_pdf()` with `--strict-pdf` blocking fuzzy |
| 1.5 | `pipeline/run_metrics.py` | **피인용수·레퍼런스** — `citations.md`(이력 append + 피인용 10회↑ 인용목록) + `references.md`(DOI>URL>서지). 기본 30일 증분이라 매 사이클 태워도 비용 거의 없음. **soft step**(외부 API 장애가 파이프라인을 죽이지 않음). `--skip-metrics` 로 생략 |
| 2 | `pipeline/build_papers_index.py` | Rebuild `_papers_index.json` with integrity fields (`text_md_sha256`, `doi_verified`, `zotero_item_key`) via atomic write |
| 3 | `pipeline/classify_papers.py` | **HDBSCAN approximate_predict (원 설계)** — `topic_modeling` 이 저장한 `_hdbscan_model.joblib` 번들(hdbscan_model + UMAP transformer + centroids + tid→cat) 로드 → UMAP 5D 투영 → `hdbscan.approximate_predict` 로 primary sub-cluster 결정. Outlier(-1)는 768D centroid 코사인 최단점으로 강제 배정. `all_categories` 는 centroid 거리 오름차순 top-N parent. SPECTER2 임베딩은 proximity adapter + CLS pooling (업그레이드 후 새 임베딩을 반영하려면 `topic_modeling.py` 를 한 번 재실행해 `_hdbscan_model.joblib` 번들을 재생성해야 함). LLM 호출 없음. **UMAP/hdbscan/sentence-transformers env 필수** (py312 단독 — py314 금지, `_env_guard` 가 py312 로 자동 재실행) |
| 4 | `pipeline/build_category_summaries.py` | Per-category 한글 description + sub-themes via Haiku |
| 4.5 | `pipeline/topic_modeling.py` + `pipeline/extract_insights.py` + `pipeline/lib/related.py` | Required core paper-connection policy: SPECTER2 cosine and title/author BM25 ranks remain RRF-fused into up to `RELATED_LINKS` candidates per paper per topic (default 5); cross-topic unions and reverse links can increase the displayed count. LLM neighbor selection MUST NOT replace retrieval. Each related-paper reason MUST be a substantive Korean LLM explanation grounded in both papers' summaries (title, date, authors, classification, review essence, originality summary; no original-text excerpts or exact quotes required): a shared research question, a specific methodological extension/difference, or a summary-supported follow-up/counterexample. Directional claims require summary support and consistency with publication chronology; similarity scores alone are neither explanations nor evidence of follow-up/refutation. This policy applies to the `extract_insights.py` connection pass, single-paper `refresh_paper_connections.py` (Curio), and `rebuild_connections.py --recompute`; it does not assert that the explanation path is already implemented or choose its API/model. Full recomputation includes all indexed memberships and synchronizes the existing bibliography DB. Cross-category Research Insights remains opt-in with `run_full --insights`; its backend fallback is Anthropic → OpenAI → Gemini. |
| 5 | `pipeline/generate_timelines.py` | Bottom-up timeline narrative (Opus) + PaperBanana images. Gemini retry schedule 3×60s → 2×1800s |
| 5.5 | `pipeline/generate_network.py` | D3.js force-directed network visualization |
| 5.5 | `pipeline/generate_workflow.py` | Pipeline workflow diagram (PaperBanana, `--style cat/fairy/academic`) |
| 6 | `pipeline/validate_papers.py` | Strict validation gate: figure refs, classification schema, category whitelist, DOI cross-validation, duplicate text.md, timeline↔category match. `--strict` exits 1 |
| 7 | `pipeline/review_to_html.py` | Convert review.md → index.html (canonical template) |
| 8 | `pipeline/build_topic_index.py` | Generate `{topic}/index.html` with cards, search, timelines, Deep Research UI. BYOK tiers (`MODEL_MAP`): Fast = Sonnet 5.5 (`claude-sonnet-5-5`) / GPT-5.5 / Gemini 4 Neon, Smart = top = Opus 5.5 (`claude-opus-5-5`) / GPT-6.2 Astra (`gpt-6.2-astra`) / Gemini 4 Neon. The LLM re-rank uses Fast inside a 6 s budget, so it lowers thinking (Anthropic `output_config.effort=low`, GPT-5.x `reasoning_effort=none`, Gemini `thinkingLevel=low`) and reads every text block, since an adaptive-thinking reply can start with a thinking block. Deeper runs every step on the top model (investigation plan, report outline, section writers, assembler); cloud planner timeouts are 60 s / 90 s, and a plan that fails or times out silently falls back to the query / a default outline. Opus 5.5 thinks by default and GPT-5/6 reason inside the output cap, so those calls get `REASONING_ALLOWANCE` (16,384) on top of the visible budget |
| 8.5 | `pipeline/build_search_index.py` | Build Deep Research RAG index — section-aware chunks + Google `gemini-embedding-001` (`output_dimensionality=768`, `task_type=RETRIEVAL_DOCUMENT`; non-3072 차원은 비정규화로 돌아오므로 **반드시 L2-normalize 후 int8 양자화**) + BM25 sparse terms → `{topic}/_search_index.json`. 쿼리 임베딩은 worker `/api/embed` / `serve_local.py` 가 `RETRIEVAL_QUERY` 로 처리 |
| 8.6 | `pipeline/build_offline_index.py` | **오프라인(기내) Deep Research** — 게시 인덱스의 같은 chunk 를 로컬 Ollama `qwen3-embedding:4b-q8_0` 로 재임베딩(Matryoshka 768d 절단 → L2 → int8, 질의만 `Instruct:` 접두, `pipeline/lib/local_embed.py`) → `{topic}/_search_index.offline.json` + `_search_index_offline_emb.bin`. 벡터는 `.cache/offline_embeddings.sqlite` 에 토픽 공유 캐시(`--all` 은 `_cross` 먼저). 리뷰 화면 갱신(`refresh_paper_views`)과 `run_update_force` 는 게시 인덱스 재빌드 뒤 `--refresh` 로 오프라인 인덱스를 따라 갱신한다(오프라인 `_cross`/토픽 인덱스가 있는 컴퓨터만, 새 chunk 만 임베딩; 소스가 이미 반영됐으면 건너뛰고, 빌드 중 소스가 바뀌면 새 소스로 다시 빌드). loopback 페이지는 `serve_local` `/api/health` 가 `offline_embed_model` 을 알릴 때(Ollama 모델 응답)만 오프라인 인덱스를 우선 로드하고 `serve_local` `/api/embed` 가 인덱스 model 로 Ollama 임베딩. 답변 모델은 기본이 독자 BYOK 클라우드다. Deep 패널 `💻 local model` 체크박스를 **체크한 동안만**(매 로드 해제 상태, 저장 안 함, 웹 검색 off) `serve_local` `/api/local-llm` 프록시 → oMLX(`127.0.0.1:8001`) `Qwen3.8-Flash-Next-oQ4e-mtp`(`pipeline/lib/local_llm.py`)가 답한다. 브라우저가 매 호출에 `thinking_budget`(`localThinkingTokens()`: 16,384, 창의 1/4 이하)을 보내 thinking 을 켠다. oMLX 가 그 토큰 수에서 추론을 닫고 `reasoning_content` 로 따로 흘려 보내며, 컨텍스트 맞춤은 답변분과 추론분을 함께 비워 둔다. thinking off 는 리뷰 평가(2026-12-11)에서 2.50/5(외국 문자 혼입 6/8), on 은 3.93/5였다. 요약·대화·originality 의 json_schema 호출은 oMLX 문법이 추론을 막으므로 thinking off 로 남는다. 체크박스는 `_local_model_toggle_html()` 이 내는데 `PC_PUBLIC_BUILD=1`(prepare_deploy 의 배포 사본 재렌더)에서는 마크업 자체가 빠지고, 로컬에서도 loopback + oMLX 가동 시에만 보인다. oMLX 키는 `OMLX_API_KEY` 또는 키체인 `omlx-local` 에서 서버가 읽고 브라우저로 내리지 않는다. Flash-Next 컨텍스트 창은 oMLX 모델 설정 `max_context_window=262144`(256K, 모델 최대); 클라이언트는 oMLX 가 보고하는 창을 넘는 근거 블록만 뒤에서부터 덜어낸다. `.assetsignore` 로 배포 제외. 게시 인덱스나 `index.html` 이 갱신되면 다시 돌릴 것(캐시로 신규 chunk 만 임베딩) |
| 9 | `pipeline/cleanup.py` | Remove stale files (old timelines, graphify temp, caches) + prune stale category entries from narrative JSONs |
| 10 | `pipeline/prepare_deploy.py` | PNG→WebP, API-key strip/restore, `wrangler deploy` → Cloudflare, idempotent gh-pages stub sync, Cloudflare 200 OK polling. No master commit (docs/* is gitignored) |
| Recover | `pipeline/audit_matching.py` | PDF↔review mismatch audit (duplicate text.md + 4-axis cross-check). Output `{topic}/_audit_report.json` |
| Recover | `pipeline/fix_matching.py` | Recovery tool: delete review/figure artifacts for audit-flagged slugs + print re-review command. Default dry-run, `--execute` for real |
| Recover | `pipeline/fix_review_headers.py` | **제목 헤더 복구** — review.md 본문의 `# 제목` + `> **저자**:` 헤더가 유실되면 `review_to_html` 이 제목을 slug 디렉터리 **절대경로**로 대체해 `<title>`·`<h1>`·`og:title` 에 로컬 경로가 노출된다. `review.md.broken.bak` 에 원본 헤더가 있으면 그대로 회수하고, 없으면 frontmatter(title/authors/date/doi)로 재구성한 뒤 `index.html` 을 재생성한다. 기본 dry-run, `--execute` 로 적용. `validate_papers.py` 의 `NO_TITLE_HEADER` 체크가 재발을 잡는다 |
|Tool|`pipeline/run_citedby.py`|**Citedby** — DOI 하나로 인용논문 수집(OpenAlex·Scopus·S2·arXiv) → 독창성 추출 → 주제 필터(OpenAI 키가 있으면 Decision API `gpt-6-luna` 관련성 확률 ≥0.5, 없으면 LLM JSON 판정) + 5W1H 요약 → **자기완결 HTML 문서** + CSV. 브라우저 [PDF 출력] 버튼으로 링크 살아있는 PDF. 내 Zotero 라이브러리에 있는 논문은 `zotero://open-pdf` 바로열기 링크. 코어는 `pipeline/lib/citedby/`|
| Tool | `pipeline/run_citedby.py --pdf-first` | **PDF-first citedby** — 인용논문을 코퍼스·내 Zotero 로컬 DB(`zotero.sqlite`)와 대조해 **근거 등급**(코퍼스 전처리물 > 보유 PDF 전문 > 초록 > 제목)을 매기고, 전문을 청킹·임베딩해 `_citedby_index.json` 생성(`--build-index`). 리포트에 Deep Research 패널(BM25+dense RRF, BYOK) · 논문별 `zotero://open-pdf` 링크 · **컬렉션 배정 제안**(기존 컬렉션만) 포함. Deep Research 는 `serve_local.py` 로 열어야 동작 |
|Tool|`pipeline/run_metrics.py`|**Metrics** — 코퍼스 논문의 피인용수·레퍼런스 수집 → `docs/papers/{slug}/citations.md`(피인용 **이력** 누적 + 임계값 10회 이상이면 인용논문 목록) + `references.md`(DOI>URL>서지 순 표기). 기본 30일 증분. 피인용수는 소스별 보존(Scopus·Crossref·OpenAlex) + OpenAlex 연차보정 백분위. 코어는 `pipeline/lib/metrics/`|
| Tool | `pipeline/build_slide_deck.py` | **Slide deck** — 토픽 코퍼스(`_category_summaries` / `_timeline_narrative` / `_new_classification` / `_insights` + `_papers_index`)에서 대분류별 편수 상위 서브카테고리(`--per-category`, 기본 5; 4개뿐인 대분류는 4장) + 오프닝·종합 10장 = **발표 슬라이드 원고**(ai4s: 10개 대분류 → 48 + 10 = 58장)를 생성. **편수는 `_category_summaries.json` 의 `count` 를 믿지 않고 `load_corpus()` 가 `recount_categories()` 로 `_new_classification.json` 에서 다시 센다** — 요약본은 `build_category_summaries.py` 가 돌던 시점의 스냅샷이라 이후 신규 논문이 빠진다. 두 기준을 함께 싣는다: `count`(고유 배정 = primary만, 대분류 합 = 코퍼스 크기, 커버리지 산술의 분모) + `card_count`(중복 포함 = all_categories, **토픽 인덱스 `build_topic_index.py` 의 카테고리 헤더 편수와 동일** — 사이트는 논문을 배정된 모든 카테고리에 카드로 노출). 사례는 `--since`(기본 2025) 이후 우선, 불릿의 시스템명이 대표 논문과 일치할 때만 `[n]` 인용 마커를 붙이고 레퍼런스는 **논문별 리뷰 문서(`docs/papers/{slug}/index.html`)로 링크**. **집필본은 전부 `pipeline/lib/slide_prose_ai4s.py`**(`CATEGORY_KO`/`CATEGORY_LEAD`/`NARRATIVE`/`PROSE`, `PROSE_AUTHORED`)에 있고, 본문 편수·슬라이드 번호는 `{count}`·`{cat_count}`·`{n:NAME}`·`{s:SUBNAME}` 류 **플레이스홀더**라 `ProseContext` 가 빌드 시점 값으로 치환한다(치환 불가 키는 KeyError). 출력은 `reports/build/{topic}_slides_<N>.html`(자기완결·인쇄용) + `reports/source/{topic}_slides_<N>.md`(Obsidian) |
| Tool | `pipeline/build_slide_essay.py` | **Slide essay (v2)** — `build_slide_deck.py` 의 데이터·레퍼런스·인용 마커 로직(`prepare_corpus`)을 재사용하되, 슬라이드 한 장을 **책 한 절 분량의 줄글**로 쓴 판본. 본문은 `pipeline/lib/slide_prose_ai4s.py` 의 `PROSE`(lead/body/close, 58장), 화면 헤드라인은 `NARRATIVE` 에서 온다. **덱·줄글은 `CATEGORY_KO` 의 분류체계(`PROSE_AUTHORED` 날짜)로 집필된 날짜별 산출물**이다 — `topic_modeling` 이 분류체계를 다시 짜 카테고리 이름이 바뀌면 `load_corpus()` 가 `TaxonomyMismatch` 로 빌드를 거부하고(exit 2) `Ai4sProseCountDriftTests` 는 사유를 밝히고 skip 된다. **재집필 절차**: `build_slide_dossier.py --topic ai4s` (대분류별 근거 JSON → `reports/slide-dossier/<topic>/`) → 대분류별·오프닝/종합 집필 JSON(`prose/<slug>.json`, `prose/_frame.json`; 편수는 플레이스홀더, 시스템명은 dossier 표기) → `assemble_slide_prose.py --topic ai4s`(계약 검사: 키 일치·불릿 5개·줄글 1,000자·플레이스홀더 이름·코퍼스 편수 하드코딩 금지 → 모듈 생성). 같은 분류체계 안에서 편수만 늘면 재집필 없이 빌드된다. 출력은 `reports/build/{topic}_slides_<N>_v2.html` + `reports/source/{topic}_slides_<N>_v2.md` |
| Tool | `pipeline/build_slide_pptx.py` | **Slide PPTX** — `build_slide_deck.build_slides()` 의 불릿판 슬라이드를 16:9 PowerPoint 로 내보내고, 같은 장의 줄글(`build_slide_essay.build()`)을 **발표자 노트**에 넣는다. 데이터·집필본·레퍼런스 선정을 두 빌더에서 그대로 가져오므로 HTML/MD 와 내용이 같다. 레퍼런스는 하이퍼링크(`--link-base`, 기본 `../../docs/papers` — PPTX 위치 기준 상대경로; 배포 URL 을 주면 절대 링크). 한글은 `Malgun Gothic`(Office 동봉)으로 명시 — 비워 두거나 Apple SD Gothic Neo 를 주면 PowerPoint 가 바탕체로 대체한다. 의존성 `python-pptx`. 출력 `reports/build/{topic}_slides_<N>.pptx`(gitignore) |
| Tool | `pipeline/build_slide_brief.py` | **정책 브리핑 PPTX**(과기정통부 보고 형식, 그림 중심 ≈45장) — 58장 덱의 데이터·집필본을 재사용하되 표지·핵심 요약·목차 / I 코퍼스·방법(연도 차트, 방법 흐름도, UMAP 의미 지도, 규모 차트) / II 대분류마다 2장(서브카테고리 차트 + 대표 도판, 대표 연구 도판 3장) / III 수렴·부상/쇠퇴·공백(`_insights.json` 카드 + 근거 도판) / IV 검증 여섯 축 + 근거 도판 / V 행동 5(줄글 근거 문단 짝 맞춤) · 관전 포인트 / 부록(방법·지형표·도판 출처). 도판 = 각 논문 리뷰(`review.md`)가 고른 Figure(`figures/figN.webp` → PNG 캐시 `.cache/slide-brief/<topic>/figs/`, 흰 여백만 자동 제거 — 본문 단이 딸려온 도판을 이미지 통계로 거르는 시도는 축·패널까지 잘라 먹어 접었다). 줄글은 발표자 노트. **화면 텍스트는 브리핑 문체 전용 집필본 `pipeline/lib/slide_brief_ai4s.py`**(`BRIEF_NARRATIVE`·`BRIEF_LEAD`·`ACTION_RATIONALE`; 58장 덱의 `NARRATIVE` 를 명사형 종결·30% 축약으로 다시 쓴 것, `BRIEF_AUTHORED` 날짜) — 재집필 절차: `reports/slide-dossier/<topic>/brief/_brief_style.md` 계약대로 `<slug>.json`·`_frame.json`(gitignore) 작성 → `assemble_slide_brief.py --topic ai4s --authored YYYY-MM-DD [--check]`(키·플레이스홀더 일치, 플레이스홀더 제외 길이 ≤70%, 서술형 종결 금지, 라틴 시스템명 추가 금지, 행동 근거 = 행동 수 + '실행 순서' 1문단). 저작을 거치지 않은 리뷰 `essence`·`_insights.json` 설명은 `nominalize()` 가 규칙으로 '~다.'→'~음/~ㅁ' 변환(`shorten()` 은 명사구 쉼표가 아니라 연결어미 뒤에서만 자른다). 본문 글자는 `FS=1.2` 배율(제목·KPI 숫자 제외, `scale=False`). 도판 출처는 저자명 대신 **DOI/URL 하이퍼링크**(`source_links()` — `.cache/bibliography.sqlite3` 의 `doi`→`url` 순, `PAPER_CURATION_BIBLIO_DB` 로 경로 지정). **모든 기하는 `E()` 로 정수 EMU** — `INNER_W * 0.6` 같은 float 가 xfrm 에 남으면(`cx="6711513.0"`) PowerPoint 가 그 차트/도형을 조용히 버린다(LibreOffice 는 관대해서 눈치 못 챈다). 의존성 `python-pptx`·`matplotlib`. 출력 `reports/build/{topic}_brief_<N>.pptx`(gitignore) |
| Tool | `pipeline/build_institution_report.py` | **Institution report** — 토픽 상위 N개 기관의 **연구 흐름 서술 문단**(측정값에서 조립, LLM 미사용) + **연도별 누적 막대 SVG**(분류별 색분할) + **대표 도판 3장**(N/S/C 우선) + **연도별 주제 흐름** + **연구그룹**(저자 공유 연결성분 → 저자가 겹치지 않으면 다른 랩으로 보고 시간과 무관하게 병렬 배치) + **주요 연구자**(편수·Nature/Science/Cell 게재) + **링크된 레퍼런스**. `.cache/bibliography.sqlite3` 만 읽고 코퍼스를 바꾸지 않는다. 출력은 `reports/build/{topic}_institutions_top{n}.html`(자기완결) + `reports/source/{topic}_institutions_top{n}.md`. 호출: `run_full.py --mode report --top N` · `pipeline.api.institution_report()` · 직접 실행 |

Step 0 scripts are for full/update modes only (skipped in --local). Step 1 is the heavy batch (default `--concurrency 16`, Tier 4 — see README "Concurrency 가이드"). Wall-clock is ~20~30분 for ~80 papers at concurrency 16; ~1.5h at 4 (Tier 1 보수값).

### Optional Step 0 boost: scholar-megasearch

`pipeline/search_papers.py` 는 arXiv + Semantic Scholar + OpenAlex 3개 소스만 본다. **신규 토픽 첫 build** 나 **분야가 넓어 단일 인덱스 누락이 우려되는 주간 사이클** 에는 [scholar-megasearch](https://github.com/TaewoooPark/scholar-megasearch) 스킬을 Step 0 대안으로 쓸 수 있다 — 20+ DB (Crossref / PubMed / bioRxiv / medRxiv / DOAJ / CORE / BASE / OpenAIRE / Zenodo / Unpaywall / HAL / DBLP / IACR / SSRN / Europe PMC + arXiv / S2 / OpenAlex) fan-out → DOI/arXiv/title30 dedup with provenance → corroboration ranking → OA PDF 다운로드까지 한 번에. 한국 망 arXiv 429 도 자동 fallback.

| Step | Script | Purpose |
|------|--------|---------|
| 0-mega | scholar-megasearch (skill) | 20+ DB fan-out → `literature_search/<topic>_<date>/corpus.json` + `pdfs/manifest.json` |
| 0-mega | `pipeline/megasearch_to_zotero.py` | corpus → `_search_results.json` 변환 + `_papers_index.json` cross-dedup (이미 리뷰한 논문 자동 제외) + 받아둔 PDF 를 Zotero PDF 디렉토리로 pre-stage |

연결 패턴:

```bash
# 1) Codex 안에서 스킬 실행 (예: bioml 토픽 첫 build)
#    "search every database for biology + ML for the last year, L4 with PDFs"
#    → literature_search/bioml-ml_2026-06-08/{corpus.json, pdfs/}

# 2) corpus → _search_results.json 변환 (cross-dedup + PDF pre-stage)
PYTHONUTF8=1 python pipeline/megasearch_to_zotero.py \
  --topic bioml \
  --corpus literature_search/bioml-ml_2026-06-08/corpus.json \
  --pdfs-dir literature_search/bioml-ml_2026-06-08/pdfs \
  --min-sources 2          # 2개 이상 DB 가 surface 한 corroborated 만

# 3) 기존 파이프라인 진입 — register_zotero 가 Zotero 등록 + PDF 첨부
PYTHONUTF8=1 python pipeline/register_zotero.py --topic bioml

# 4) 이후는 평소대로 — run_full --mode curate --source zotero 가 sync → review → ...
PYTHONUTF8=1 python pipeline/run_full.py --topic bioml --mode curate --source zotero
```

`megasearch_to_zotero.py` 가 자동으로 처리하는 것:
- **min-sources 필터** — `--min-sources 2` 이상이면 corroboration 노이즈 컷
- **`_papers_index.json` cross-dedup** — DOI / arXiv-id / title30 매치 시 skip, `_megasearch_skipped_known.json` 에 로그
- **PDF pre-stage** — scholar-megasearch 가 받은 OA PDF 를 `safe_filename(title) + ".pdf"` 형식으로 Zotero PDF 디렉토리에 복사 → `register_zotero.download_pdf()` 가 존재 체크에서 단축되어 재다운로드 안 함
- **paper dict 매핑** — `year` → `date`, `sources` → `_megasearch_sources` (traceability 유지)

`--register` 한 줄로 변환 + Zotero 등록까지 한 번에:

```bash
PYTHONUTF8=1 python pipeline/megasearch_to_zotero.py \
  --topic bioml --corpus run/corpus.json --pdfs-dir run/pdfs --register
```

**언제 쓰나**:
- 신규 토픽 첫 build — 광범위 sweep + L3+ citation snowball 로 seed corpus 확보
- bioml/chem/medical 처럼 `search_papers.py` 가 잡지 못하는 PubMed/bioRxiv/medRxiv 가 중요한 토픽
- 한국 망에서 arXiv 429 가 chronic 한 시기

**언제 안 쓰나**:
- 주간 운영 (`run_full --mode curate --source web --days 7`) — 기존 `search_papers.py` 가 빠르고 충분
- `--source zotero` (로컬 Zotero 만) — Step 0 자체가 skip

**MCP 의존성**: `~/.Codex.json` 의 `mcpServers` 에 `arxiv-mcp-server` / `asta` / `paper-search-mcp` 가 등록돼 있어야 함 (`scholar-megasearch/setup/install.sh` 가 자동 등록). `uv` 가 없으면 arxiv-mcp-server 만 비활성 (paper-search-mcp 가 arXiv 도 커버하므로 운영에는 영향 없음).

### run_update_force.py flags

| Flag | Effect |
|------|--------|
| `--resume` | Update mode: skip existing review.md, preserve categories |
| `--timeline` | Regenerate timeline images (with --resume: changed cats only) |
| `--category` | Re-run topic_modeling, auto-enables --timeline for changed cats |
| `--resume --timeline` | Update + changed category timeline images |
| `--resume --category` | Update + full reclassification + changed cat timelines |

## Python Environment

**표준 환경: 단일 conda env `py312` (Python 3.12, macOS / Linux)** — 오케스트레이터·LLM·웹·PDF·HTML·클러스터링 단계 모두 여기서 돌린다. `requirements.txt` 가 umap-learn / hdbscan / sentence-transformers 를 포함하므로, 현재 인터프리터로 클러스터링 라이브러리 import 가 성공하면 `topic_modeling.py` / `classify_papers.py` 가 **별도 서브프로세스 없이 in-process** 로 실행된다. Python 3.12 는 numba 의 `CALL_KW` 비호환 문제가 없어 단일 env 로 충분하다.

**⚠️ py314 사용 금지 (운영자 지시 2026-06-18)**: paper-curation 은 **py312 단독**으로만 돌린다. Python 3.14 는 numba 의 bytecode interpreter 가 3.14 의 `CALL_KW` opcode 를 처리하지 못해 `umap_cluster.transform()` → `sklearn.pairwise_distances(metric=callable)` 경로에서 죽는다 (`op_CALL_KW: pop from empty list`). 이를 피하려고 과거엔 py314 메인 + py312 보조 듀얼을 썼으나, 지금은 **py312 단일 표준**으로 통일했다. 모든 실행 진입점(`__main__`)이 `_env_guard.force_py312()` 를 호출해, py312 가 아닌 인터프리터(예: py314)로 실행되면 **py312 로 자동 재실행**한다. py312 를 못 찾으면 명확히 실패하며 절대 py314 로 진행하지 않는다 (탐색 우선순위: `PAPER_CURATION_PY312` → 형제 env `../py312/bin/python` → `which python3.12`).

### macOS / Linux (권장)

```bash
# 1) miniconda 가 이미 깔려 있다고 가정. 최초 1회 단일 env 생성:
conda create -n py312 -c conda-forge python=3.12 pip -y
conda activate py312

# 2) 핵심 의존성 설치 (umap-learn / hdbscan / sentence-transformers 포함)
pip install -r requirements.txt

# 3) Java Runtime — opendataloader-pdf 는 Java CLI 래퍼. 없으면 PyMuPDF 로
#    조용히 fallback 되어 표/구조 추출 품질이 떨어짐.
brew install --cask temurin   # macOS Eclipse Temurin (OpenJDK)

# 4) 새 셸이 열릴 때 py312 자동 활성화
echo 'conda activate py312' >> ~/.zshrc

# 5) 평소 사용 — 클러스터링 라이브러리가 import 되므로 classify/topic_modeling 도 in-process 로 실행
PYTHONUTF8=1 python pipeline/run_full.py --topic ai4s --mode curate --source web --days 7
```

> py312 단독 환경만 지원한다. py314 등 다른 인터프리터로 실행해도 `_env_guard.force_py312()` 가 py312 로 자동 재실행하므로, 별도 듀얼 env 구성은 필요 없다 (위 "⚠️ py314 사용 금지" 참조).

### Windows fallback (Smart App Control 환경)

Windows Smart App Control(WDAC) 이 Python 3.14 의 numba/llvmlite DLL 을 차단하는 경우도 위와 동일한 `py312` env 로 분리되어 자동 라우팅된다. 콘다 env 가 형제 위치 (`<base>/envs/py312`) 에 없으면 `PAPER_CURATION_PY312` 환경변수로 절대 경로를 지정:

```cmd
set PAPER_CURATION_PY312=C:\Users\<you>\miniconda3\envs\py312\python.exe
PYTHONUTF8=1 python pipeline\run_full.py --topic ai4s --mode curate --source zotero
```

### 한국 망 환경 우회 (SPECTER2 / arXiv)

한국 ISP 에서 `huggingface.co` LFS 가 막혀 SPECTER2 (`allenai/specter2_base`) 다운로드 실패하는 경우, AWS S3 미러로 한 번 받으면 `topic_modeling.py` 의 `SPECTER2_MODEL` 상수가 `.cache/base/` 를 자동 인식한다:

```bash
mkdir -p .cache && cd .cache
curl -L -o specter2_0.tar.gz "https://ai2-s2-research-public.s3.amazonaws.com/specter2_0/specter2_0.tar.gz"
tar -xzf specter2_0.tar.gz   # base/ + adapters/
```

arXiv 가 chronic 429/timeout 인 경우 `search_papers.py --skip-arxiv` 로 우회 (OpenAlex + S2 만 사용, 윈도우당 ~8분 단축). README "한국 망 환경 우회" 섹션 참고.

## Bibliography DB (persistent corpus memory)

`pipeline/build_bibliography_db.py` is the canonical builder for the collection-independent bibliographic DB. It stores title, authors, first author, DOI/URL, publication date, journal, Zotero item key, one review directory, normalized institutions, parent groups, country names, and institution aliases. Do not rely on conversational memory for this dataset.

- Query by institution/country/author: `PYTHONUTF8=1 python pipeline/query_bibliography.py --institution "Cambridge" --sort date`
- Validate completeness before using or publishing: `PYTHONUTF8=1 python pipeline/check_bibliography_db.py --strict`
- The Mac mini local DB (`.cache/bibliography.sqlite3`) is canonical; the MacBook keeps its own local copy and `pipeline/sync_bibliography_db.py` pulls before review generation and pushes after DB updates. Google Drive is only a backup/transport copy, never a live SQLite volume.
- Rebuild the full DB only with `--all`; the full-corpus worker uses a persistent Mac mini LaunchAgent and writes progress to `.cache/logs/bibliography_full.log`.
- Only one review-generation job may write the canonical SQLite file at a time. The MacBook sync hook refuses to treat Google Drive as a live database and transfers atomically over SSH.
- Review-generation progress is persisted in `.cache/review_progress.json` and phase labels are printed as `PDF 매칭 → text.md 추출 → figure 추출 → review.md 생성 → HTML 변환`; use the JSON file or the run log for a live status view.
- Any new paper-ingestion or Zotero-sync workflow that changes `_papers_index.json` MUST either rebuild the DB or leave a clearly visible stale-db validation failure. The DB is not authoritative when its paper count differs from `_papers_index.json`.
- Affiliation resolution order is Zotero first (its records are transcribed from the publisher, so they are ground truth for bibliographic fields), then Scopus FULL abstract metadata and PDF front matter as **gap-fillers only** — never overrides. Institutions come from Scopus plus active PDF verification using the leading pages and author-information blocks; the reference list is never read. Scopus-only rows stay `scopus-unconfirmed`; PDF-confirmed rows use `scopus+pdf`. `pipeline/tests/test_affiliation_extraction_contract.py` gates this — it is backed by strings that actually reached the shipped DB.
- The affiliation organisation registry (`affiliation_registry.json`, `affiliation_organizations`, `lib/affiliation_registry.py`, `audit_affiliation_registry.py`) was retired 2026-08-09: `institutions.organization_id` was NULL for every row, all 4,373 organisations were typed `other`, and the whole 45 MB payload reduced to two usable aliases. The ISO country map survives as `lib/country_map.py`, the writer lock as `lib/bibliography_lock.py`, and the CAS content digest as `lib/db_digest.py`.
- Review generation writes a per-paper `docs/papers/{slug}/bibliography.json` sidecar (`run_update_force.write_bibliography_sidecar`): the Zotero record, its creator list, and the ROR-normalised institutions — captured while the Zotero item, `text.md` and the matched PDF are all still in hand. `build_bibliography_db.py` consumes it and **skips paging the Zotero library entirely** when every paper in the build has one (that read is a fixed ~200 s and its failure mode was silent `zotero_item_key` loss). A sidecar is refused when its schema is unknown, the Zotero key is missing, or `text_md_sha256` no longer matches `text.md`, so a stale one never outranks a fresh extraction. It is a file rather than a direct DB write because reviews run at `--concurrency 16` and a per-paper insert would serialise them behind one SQLite writer lock.
- Institution naming is ROR-backed. `pipeline/setup_affiliation_sources.py` is the reproducible acquisition step (idempotent; `--check` reports, `--refresh-ror` pulls a new release): it downloads the ROR dump from Zenodo, projects `.cache/ror/ror_index.sqlite3`, and resolves the operator-curated Scopus group table across three layers, most explicit first — `PAPER_CURATION_AFGROUP_DICT` (live copy, so operator edits apply without a commit), `pipeline/data/dict_afgroupname_confident.json` (**pinned baseline committed to the repo**, which is what makes a clean checkout reproduce the same parent groups), then `.cache/affiliation/` (staged from the KIER Google Drive as a last resort). `check_bibliography_db.py --strict` fails when no layer has it, because losing the table costs 2,336 curated hierarchies while ROR keeps resolving — nothing else in the report would move. `run_update_force.py` runs it before `build_bibliography_db`, because all three artifacts live under gitignored `.cache/` and a wiped cache otherwise degrades silently to raw PDF strings — `check_bibliography_db.py --strict` now fails when `ror_share` drops below 0.40.
- `institutions` carries `ror_id`, `parent_name`, `parent_ror_id`, `name_source`. Multilingual and acronym variants collapse onto one ROR record (`Universität Wien`=`University of Vienna`, `清华大学`=`Tsinghua University`, `Fraunhofer …(ISE)`=`Fraunhofer … ISE`); English labels win over native ROR display names. `parent_name` is the *outermost* eligible research umbrella (Max Planck Society, Helmholtz Association, Chinese Academy of Sciences, Fraunhofer-Gesellschaft). Ineligible as parents: administrative organs (`Ministry`, `Government of`, `Board of`, `Office of`, `Department of`, VA networks) and multi-campus public university systems, whose campuses are independent research performers. Co-occurrence on one affiliation line is not a hierarchy — the umbrella must own the institute in ROR.
- Institution aliases belong in `institution_aliases`; never create a second spelling ad hoc in downstream queries.
- Completion reporting is part of the worker contract: the full run sends a Resend email to `jehyun.lee@gmail.com` when `RESEND_API_KEY` is available.
## Common Commands

All scripts require `PYTHONUTF8=1` on Windows to avoid cp949 encoding issues. 전체 코퍼스 작업 진입점은 `pipeline/run_full.py` (`--mode/--source/--images`)이고, 단일 PDF 리뷰는 `pipeline/local_review.py`의 별도 plan/execute 경로를 사용한다. 로컬 리뷰는 현재 Python 3.12와 POSIX `fcntl` 잠금이 필요하다. 다른 개별 스크립트는 디버깅·복구용으로 직접 호출한다.

```bash
# 주간 운영 — 검색 + Zotero 등록 + sync + 신규 리뷰
PYTHONUTF8=1 python pipeline/run_full.py --topic ai4s --mode curate --source web --days 7

# Zotero 합집합 업데이트 — 검색 스킵, sync + 신규 리뷰
PYTHONUTF8=1 python pipeline/run_full.py --topic ai4s+scisci --mode curate --source zotero

# 특정 슬러그만 force-rebuild (감사·복구 시)
#   --slugs 는 "이 논문들만 바뀌었다"는 선언이라 후처리도 그 범위로 좁혀진다:
#   topic_modeling 은 저장된 HDBSCAN 번들을 재사용(--skip-classification)하고,
#   narrative/timeline 은 바뀐 카테고리만, review_to_html 은 해당 논문 + 연결된
#   이웃 페이지만 다시 만든다. (--slugs 없는 --mode rebuild 는 전편 재생성이므로
#   토픽 전체 재생성이 그대로 맞다.)
PYTHONUTF8=1 python pipeline/run_full.py --topic ai4s --mode rebuild --slugs 088,1093 --strict-pdf

# 분류만 다시 (Phase 3 node-based, LLM 호출 없음)
PYTHONUTF8=1 python pipeline/run_full.py --topic ai4s --mode reclassify

# 타임라인 narrative + 이미지 재생성
PYTHONUTF8=1 python pipeline/run_full.py --topic ai4s --mode retime --images all

# 배포만: wrangler deploy → Cloudflare + gh-pages 스텁 동기화 (master 커밋 없음)
# (humanoid·physical-ai 만 Cloudflare; ai4s/scisci는 docs/.assetsignore 로 제외)
# 요구 env: CF_API_TOKEN (or CLOUDFLARE_API_TOKEN) + CLOUDFLARE_ACCOUNT_ID
# Worker secrets (1회): wrangler secret put GOOGLE_API_KEY (/api/embed) + RESEND_API_KEY (/api/audio-email)
PYTHONUTF8=1 python pipeline/run_full.py --topic humanoid --mode deploy

# 키 없는 검색 인덱스 구축 — 기존 리뷰/논문 목록을 사용
python pipeline/build_search_index.py --topic my_topic --mode bm25
# --dry-run은 두 모드 모두 파일 변경/가짜 벡터 생성 없음
python pipeline/build_search_index.py --topic my_topic --mode bm25 --dry-run

# 에이전트/CLI 읽기 전용 검색 — 기본 _cross, 빌드/파일 변경 없음
python pipeline/query_search_index.py --query "scientific discovery agents" --mode bm25 --json
python pipeline/query_search_index.py --topic humanoid --query "VLA action tokenization" --mode hybrid --json
# Python: from pipeline.api import query_search_index

# 검색 품질 회귀 — 고정 query vector, 네트워크 호출 없음
python pipeline/evaluate_retrieval.py \
  --queries pipeline/eval/retrieval_queries.jsonl \
  --vectors pipeline/eval/retrieval_query_vectors.json \
  --all --baseline pipeline/eval/retrieval_baseline.json \
  --min-recall-at-5 0 --strict \
  --output pipeline/eval/results/latest.json

# 실행 계획 미리보기 (변경 0)
PYTHONUTF8=1 python pipeline/run_full.py --topic ai4s --mode curate --source web --dry-run
```

### 개별 스크립트 (디버깅·감사·복구)

검색 모드는 명시적으로 선택한다. BM25 인덱스의 `retrieval_mode`는 `bm25`, `dim`은 0,
`model`/`quant`는 null이며 `emb_file`과 chunk 벡터는 없다. dense/hybrid 질의는 이를
임베딩 호출 전에 거부한다. BM25 재구축은 기존 벡터/캐시를 삭제하지 않고, 배포 검사는
선택된 sparse 모드를 Google 의존 hybrid로 자동 변경하지 않는다. 원문·개인 메모는
로컬 전용 토픽에만 포함한다. 운영 코퍼스의 모드 전환/재구축은 별도 명시적 실행이다.

```bash
# 오매칭 감사·복구
PYTHONUTF8=1 python pipeline/audit_matching.py --topic ai4s
PYTHONUTF8=1 python pipeline/fix_matching.py --topic ai4s --execute

# Zotero 중복 탐지·삭제
PYTHONUTF8=1 python pipeline/dedup_zotero.py --topic ai4s
PYTHONUTF8=1 python pipeline/dedup_zotero.py --topic ai4s --execute

# 빌드 검증 게이트 (--strict 면 이슈 시 exit 1)
PYTHONUTF8=1 python pipeline/validate_papers.py --topic ai4s --strict

# 분류만 단독 (UMAP transform + hdbscan.approximate_predict)
# 사전 조건: topic_modeling 이 `_hdbscan_model.joblib` 번들을 미리 저장해 두었어야 함
PYTHONUTF8=1 python pipeline/classify_papers.py --topic ai4s
PYTHONUTF8=1 python pipeline/classify_papers.py --topic ai4s --slugs 088,1093 --dry-run

# Topic modeling (UMAP/hdbscan/sentence-transformers 의존 — 단일 py312 env 활성 상태)
PYTHONUTF8=1 python pipeline/topic_modeling.py --topic ai4s

# Cleanup stale files (dry-run / execute)
PYTHONUTF8=1 python pipeline/cleanup.py
PYTHONUTF8=1 python pipeline/cleanup.py --execute
```

### 안전 플래그 (run_full / run_update_force 공통)

- `--strict-pdf` — fuzzy 매칭 차단, ID(Zotero/DOI/arXiv)로만
- PDF 매칭 순서(`find_pdf`): Zotero 첨부 경로 → DOI 파일명 → arXiv 파일명 → **Zotero 웹 스냅샷**(`zotero_snapshot_html`: 아이템의 저장된 text/html 첨부를 가시 텍스트만 남겨 `.cache/zotero-snapshots/<attKey>.pdf` 로 렌더. 도구·서비스·데이터셋 페이지처럼 PDF 가 없는 항목이 fuzzy 로 엉뚱한 논문 PDF 를 받던 경로를 끊는다. 스냅샷 첫 줄 `[web-snapshot] <url> <저장일>` 마커를 `write_review` 가 보면 "웹 자료를 같은 틀로 리뷰" 지시를 추가하고, 논문 프롬프트는 바이트 동일해 캐시 키가 유지된다. 저장소 위치 `ZOTERO_STORAGE_DIR` → `zotero.storage_dir` → `~/Zotero/storage`) → fuzzy(`--strict-pdf` 면 없음)
- `--slugs A,B,C` — 특정 슬러그만 처리
- `--dry-run` — 실행 계획만 출력
- `--skip-dedup` / `--dedup-execute` — Zotero dedup preflight 제어
- `--insights` — 크로스카테고리 Research Insights 생성 opt-in (기본 Core 는 paper-connections 만)
- `--yes` — `--mode rebuild` 확인 게이트 우회

## Key Design Decisions

- **연결 재계산 안전 계약**: 전체 범위는 기존 출력 파일이 아니라 논문 인덱스의 토픽 소속으로 정한다. `RELATED_LINKS`는 **토픽별·source별 선택 한도**이며 토픽 병합과 역방향 연결 후 표시 개수는 이를 넘을 수 있다. `--recompute --dry-run`은 계획만 읽고 originality·provenance·임베딩·JSON·DB를 쓰지 않는다. 실제 재계산은 공용 exclusive corpus lease 아래 수행하고 전역 JSON은 원자적으로 교체한다. 빈 결과와 삭제된 연결의 화면도 갱신한다. 기존 서지 DB의 검색 근거와 `evidence.cosine` 수치는 JSON↔DB 왕복에서 보존한다. LLM 설명도 양쪽 논문 근거와 관계 방향을 잃지 않게 JSON·DB·화면에 전달해야 한다. 입력 JSON 하나라도 불완전하면 DB 전체 교체를 중단한다. `related-papers` 설명 단계의 provider·model·credential 요청 계약은 별도 구현에서 정하며, 이 정책에서 특정 API·모델을 확정하지 않는다.
- **Bottom-up topic modeling**: `topic_modeling.py`는 BERTopic 대신 sklearn HDBSCAN + UMAP을 직접 사용. HDBSCAN fine-grained clustering → c-TF-IDF 키워드 추출 (Grootendorst 2022, 클러스터=1문서 tf × 클래스 idf) → Sonnet 배치 작명 → Sonnet 카테고리 그룹핑. `min_cluster_size`를 자동 조정하여 sub-topic 40~100개를 목표로 한다.
- **Multi-class classification**: Papers get 1 `primary_category` + 1-3 `all_categories`. The topic index shows cards under every matching category.
- **연관 논문 후보는 dense + lexical 하이브리드**: `topic_modeling.compute_related_candidates` 가 SPECTER2 코사인 순위와 **제목·저자 BM25 순위**를 RRF(k=60, Deep Research 검색과 동일 상수)로 융합해 top-k 를 뽑는다. 코사인 단독이던 시절엔 같은 제목 시리즈의 직전편처럼 **명백히 연관인데 기여 내용이 옮겨간** 논문을 통째로 놓쳤다 — `10911 Accelerating Scientific Research with Gemini in the Real-World` 에서 직전편 `044 ... Case Studies and Common Techniques` 가 코사인 **465위/2929** 라 top-5·top-25 어디에도 못 들었다(그 논문 참고문헌에 실제로 인용돼 있는데도). 코퍼스 참고문헌에서 뽑은 **in-corpus 인용 956쌍** 기준 recall@5 6.80%→**8.89%**, recall@25 17.15%→**23.01%**. `papers` 인자를 안 넘기면 코사인 단독으로 떨어지므로 **호출부는 반드시 `{slug,title,authors}` 를 넘긴다**(topic_modeling·extract_insights·paper-curio pybridge 셋 다). ablation: 저자 토큰을 빼면 23.01%→19.56%, RRF 가중치를 0.5 로 낮추면 20.82% — 그래서 **제목+저자, 가중치 1.0(순정 RRF)** 이다.
- **연관 논문 검색과 설명은 분리한다**: 후보 검색은 SPECTER2 코사인 + 제목·저자 BM25/RRF를 유지하며 **LLM이 이웃 논문을 고르는 방식으로 대체하지 않는다**. 검색된 각 논문의 연결 이유는 **반드시 양쪽 논문의 내용을 근거로 LLM이 실질적인 한국어 설명을 작성**한다. 두 논문이 공유하는 연구 질문, 각자의 접근법, 구체적인 방법론의 확장·차이를 밝혀야 한다. "SPECTER2 임베딩 공간에서 가까운 논문 … 코사인" 같은 일반 문구나 점수 나열은 설명이 아니다. `basis: embedding`과 `evidence.cosine`은 검색 근거일 뿐, LLM 설명을 금지하거나 관계를 항상 `alternative`로 고정하는 근거가 아니다.
- **관계 설명은 증거와 방향을 지킨다**: 양쪽 논문의 요약(제목·날짜·저자·분류·리뷰 핵심·독창성 요약)에서 확인되는 내용을 사용하며 원문 발췌나 정확한 인용은 요구하지 않는다. 후속 연구·방법 확장·반례·반박은 **요약이 해당 주장을 직접 뒷받침하고 출판 연대와 맞을 때만** 서술하고, 어느 논문이 어느 논문을 확장·반박하는지 방향을 명시한다. 유사도나 출판 순서만으로 후속·반박 관계를 만들어내지 않는다. 근거가 부족하면 확인된 공통 질문·방법 차이까지만 설명하고 강한 관계를 단정하지 않는다. 방향성 있는 설명을 역방향 연결에 그대로 복사하지 않는다. 설명용 API·모델은 이 문서에서 확정하지 않으며, 이 필수 정책을 기존 설명 경로의 구현 완료 주장으로 읽지 않는다. 후보 폭은 `RELATED_LINKS`(기본 5). 코퍼스 전체 재계산: `rebuild_connections.py --recompute`.
- **`_load_connections()` 는 mtime 최신 파일이 이긴다**: 한 논문이 두 토픽에 속하면 두 토픽 파일에 같은 키가 있다. 두 목록은 **양쪽이 같은 시점에 sync 됐을 때만** 같다 — paper-curio 브리지는 primary 토픽 하나만 sync 하므로 나머지는 묵은 스냅샷으로 남는다. 디렉토리 이름 정렬로 `update()` 하던 동안엔 알파벳상 뒤인 파일이 이겼고(`ai4s-icml2026` 의 `-` > `ai4s+scisci` 의 `+`), 방금 재생성한 37개 링크가 묵은 28개로 덮여 페이지에 안 나왔다. **union 은 오답** — 토픽 파일은 이미 `build_slug_resolver` 로 pruning 된 뷰라 합치면 지운 엣지가 되살아난다.
- **`originality.md` 는 자기 `text.md` 해시를 들고 있어야 신뢰된다**: 이 파일은 캐시인데 오래도록 **출처 기록이 없었다** — 존재하고 비어있지만 않으면 원문을 다시 보지 않아서, 한번 잘못 들어간 파일이 영구히 남아 그 논문의 임베딩·분류·연관논문을 전부 **남의 내용으로** 계산하게 만들었다. 실측 29편(0.7%): 슬러그 `256`(RFdiffusion, Nature 2023)이 슬러그 `065`(VibeGen)의 문장을 들고 있었고 256 의 text.md 에 "VibeGen" 은 **0회** 등장한다. 지금은 `originality.meta.json`(`text_md_sha256`)이 옆에 붙는다 — `bibliography.json` 사이드카와 같은 규약이다. **사이드카가 없는 기존 파일을 재추출하면 안 된다**: 전량 재추출은 임베딩을 흔들어 카테고리를 33% 뒤집는다(30편 표본, 구↔신 코사인 중앙값 0.965). `derives_from()` 으로 자기 원문에서 나올 수 있는지 검증해 통과하면 사이드카만 채우고(backfill), 실패한 것만 다시 뽑는다. `validate_papers.py` 의 `orphan-originality` 가 재발을 잡는다.
- **`derives_from` 정규화는 `split_sentences` 와 반드시 맞춘다**: 추출기는 원문 문장을 그대로 잘라 쓰지만 그 전에 `split_sentences` 가 **NFKD 정규화**(합자 ﬁ→fi, 악센트 분해)를 걸고 `_strip_metadata_leaks` 가 공백·구두점을 손보며 PDF 는 단어를 하이픈으로 끊는다. 이 셋 중 하나라도 대조 쪽에서 빠지면 멀쩡한 파일이 "남의 것" 으로 걸린다 — 같은 코퍼스가 **거친 대조 729편 → 하이픈 복원 118편 → NFKD 까지 맞춰 29편** 으로 줄었다. 위양성으로 재추출하면 멀쩡한 논문의 임베딩까지 움직이므로 이 수치는 그냥 통계가 아니다.
- **`_extract_rule_based` 는 문장 수와 문자 수를 둘 다 건다**: 이 함수는 originality 문장을 *고르는* 게 아니라 첫 트리거 문장부터 잘라 온다. 예전엔 끝 경계가 없어 초록 창(1000자) 경로는 괜찮았지만 트리거를 못 찾아 전문으로 재호출하면 논문 한 편이 통째로 들어왔다 — 262편이 20KB 초과, 최대 711KB. SPECTER2 는 512 토큰에서 자르므로 그 텍스트의 **평균 1.2%** 만 임베딩됐다. 문장 수(12)만으로는 못 막는다: PDF 추출이 마침표를 잃으면 `(?<=[.!?])\s+` 가 어디서도 쪼개지 못해 논문 한 편이 '문장 1개' 가 된다. 문자 상한(4000)이 그걸 막는다.
- **임베딩 캐시는 모델뿐 아니라 입력도 검사한다**: `_embeddings_cache.json` 은 `embed_model` 태그는 보면서 **슬러그 집합만** 보고 hit 을 판정했다 — originality 가 바뀌어도 같은 논문이면 옛 벡터를 돌려주는 반쪽 가드였다. 이제 슬러그별 `originality_sha256` 을 함께 저장하고 기록이 없거나 어긋나는 슬러그만 재계산한다. 기록 없는 캐시는 '검증 불가' 라 전량 재계산이 되므로, 기존 캐시는 마이그레이션으로 해시를 채워 둬야 한다.
- **`.html 다운로드` 는 빌드 시 구워 둔 payload 로 임베딩한다**: 다운로드본의 존재 이유는 **보내면 상대방이 그림까지 보는 것**이다. 그런데 `file://` 로 연 페이지에서는 이미지 바이트에 닿을 방법이 없다 — Chromium 실측: `fetch('figures/fig1.png')` → `TypeError: Failed to fetch`, `drawImage` 후 `toDataURL` → `SecurityError: Tainted canvases may not be exported`, XHR 도 차단. 예전 코드는 캔버스를 "fetch 가 막히는 file:// 대비 fallback" 이라 적어 뒀지만 **캔버스가 오염되는 경우가 바로 그 file://** 이라 두 경로가 함께 죽었고, 그래도 다운로드는 진행돼 사본이 `figures/…` 상대경로를 든 채 ~/Downloads 로 떨어져 **그림이 전멸한 HTML 이 조용히 저장**됐다. **막히지 않는 통로는 `<script src>` 하나뿐이다**(실측 확인). 그래서 `review_to_html.write_figure_payload` 가 그 페이지가 참조하는 figure 를 data URI 로 굳혀 `_figs_inline.js` 에 써 두고, 버튼을 누를 때만 지연 로드한다 — 페이지 열람 비용 0, file:// 에서도 자기완결 HTML 이 나온다(실측: 3장 1.1MB, figures/ 없는 폴더에서 열어 1786×2526 렌더 확인). http(s) 에선 fetch 가 원본을 무손실로 가져오므로 payload 는 3차 fallback 이다. **PNG 만 배포와 같은 WebP q90 으로 줄여 싣는다** — 이 코퍼스의 PNG 는 장당 800KB 를 넘어 3장짜리 한 편이 3.5MB 가 되고(줄이면 1.1MB), 이미 WebP 인 97% 는 바이트 그대로 실어 세대 손실을 피한다. **해상도를 깎는 안은 버렸다**: figure 중간 폭이 이미 1,396px 라 1600px 재인코딩은 25%만 줄이면서 손실만 남긴다(실측 120장). 비용은 페이지당 평균 240KB · 전량 1.06GB 이고 gitignore + `docs/.assetsignore` 로 Cloudflare 에도 안 올라간다. 원본 figure 의 (크기, mtime) 서명이 첫 줄에 있어 증분 재빌드는 base64 를 다시 뜨지 않는다. payload 생성은 `convert_review` **안**에 있다 — index.html 을 쓰는 호출자가 네 곳이라(`review_to_html`·`run_update_force`·`fix_review_headers`·`validate_papers`) 밖에 두면 한 곳이 빠뜨렸을 때 payload 만 묵어 **조용히 오래된 그림을 내보낸다**. `pipeline/tests/test_download_html.mjs` 가 실제 `_DL_JS` 를 추출해 가짜 DOM 에서 돌려 고정한다.
- **다운로드 사본은 키를 지우고 나간다**: `downloadPageHtml`/`downloadCmpHtml` 은 `document.documentElement.cloneNode(true)` 로 문서를 통째 복제하는데, 로컬 페이지에는 `window._GEMINI_KEY = "AIza…"` 가 실제 값으로 구워져 있다(배포본만 `prepare_deploy` 가 비운다). 공유하라고 만드는 파일이 키를 실어 나르던 셈이다. `_DL_SCRUB_JS` 가 사본의 `<script>` 본문에서 `_GEMINI_KEY`·`_ANTHROPIC_KEY`·`_OPENAI_KEY`·`_LLM_KEY`·`_LOCAL_EMAILS` 리터럴을 비운다 — **리터럴만** 이라 `window._GEMINI_KEY = GKEY;` 같은 코드는 살아남는다. review 페이지와 compare 페이지가 **같은 스니펫 하나를** 공유한다(사본을 두면 갈라진다).
- **Whitelist .gitignore**: Everything is excluded by default (`*`), then only code + configs are whitelisted. Under `docs/` only `index.html` (landing redirect), `setup-guide.md`, and `.assetsignore` are tracked on master. All topic content (`docs/papers/`, `docs/humanoid/`, `docs/physical-ai/`, etc.) is gitignored — it lives locally and on Cloudflare, never on master. `wrangler deploy` uses `docs/` directly; `docs/.assetsignore` excludes ai4s/scisci and local caches from the Cloudflare upload.
- **Two themes**: `ai4s` uses red accent (#D63423), `scisci` uses blue (#2374D6). Theme selection flows through `review_to_html.py` and `build_topic_index.py`.
- **Figure extraction**: PyMuPDF renders pages containing "Figure N" / "Fig. N" at 3x zoom. Up to 5 figures per paper from pages 0-14.
- **Slug format**: `{NNN}_{Title_first_40_chars}` where NNN is zero-padded sequence number.
- **PDF-change auto-detect**: `run_update_force.py` 가 매 실행 시작 시 `_papers_index.json` 의 `pdf_path` 캐시와 디스크 mtime을 비교해 PDF가 review.md 보다 새 것이면 자동으로 `forced_slugs` 에 추가한다 (Zotero API 호출 0, 순수 stat). 캐시는 `find_pdf()` 성공 시 자동 적재되므로 처음 한 사이클을 돈 뒤부터 작동.
- **Subprocess timeouts (LLM steps)**: `run_step()` 에 박힌 wall-clock cap — `topic_modeling=3600s`, `extract_insights=14400s (4h)`, `generate_timelines=21600s (6h)`. 실제 토픽 크기(논문 수)에 맞춰 한 번 늘려 둠 — 한국망↔Anthropic 응답 변동성을 흡수. paper_connections는 후보 검색과 LLM 설명 생성을 구분하며, 임베딩 계산 전용·무모델 단계로 간주하지 않는다. 설명 생성의 시간·재시도 정책은 구현 시 명시한다.
- **Anthropic SDK 안정화**: 모든 Anthropic client 는 `Anthropic(timeout=180.0, max_retries=4)` (streaming Opus 만 `timeout=600.0`). `generate_timelines.opus_streaming_call` 은 mid-stream `Connection reset` 을 5-회 exp backoff 로 자체 wrap (SDK 의 max_retries 가 stream 시작 후 끊김을 못 잡음). `fetch_zotero_items` 도 동일한 retry 로직 적용.
- **Zotero `attachments:` URI 핸들링**: `find_pdf()` priority 1 (Zotero children API) 에서 `attachments:<filename>` 접두사를 `ZOTERO_DIR/<filename>` 으로 해석. Zotero 의 "Linked Attachment Base Directory" 설정을 따른다.

## External Dependencies

- **Zotero Web API**: Collection names are configured for the full workflow. Resolve `ZOTERO_API_KEY` or `credential:zotero` through the OS keyring; never store/read the key in `config.json`.
- **Anthropic API**: Shared reviews default to `claude-sonnet-5-5` from the provider contract (`lib.text_providers.REVIEW_MODELS`, mirrored by `local_review.MODEL` and Paper Curio's `pybridge.ts`); other Anthropic text capabilities keep `DEFAULT_MODELS` (`claude-sonnet-5`). Narrative/vision modules declare their own models and prerequisites. Credentials use environment/OS keyring, never generated HTML. Browser answers use explicit reader BYOK; classification itself remains non-LLM.
- **Google Gemini API**: Figure validation in `pipeline/run_update_force.py`, TTS for Audio Overview, and **Deep Research embeddings** — `gemini-embedding-001` (`output_dimensionality=768`, `task_type=RETRIEVAL_DOCUMENT` for the index in `pipeline/build_search_index.py`, `RETRIEVAL_QUERY` for queries). Query embeddings are served to readers by the worker `/api/embed` route (deployed) or `pipeline/serve_local.py` (local), so readers need no key for retrieval. CLI credentials come from the `GOOGLE_API_KEY` process environment. **Gotcha**: non-3072 dims come back non-normalized — L2-normalize before int8 quantization.
- **OpenAI API (optional)**: reader BYOK answer generation + `extract_insights` cross-category fallback + Citedby topic filter via the Decision API (`client.decisions.create`, `gpt-6-luna`, `pipeline/lib/citedby/decisions.py`; needs `openai>=3.35`). Decision returns probabilities only, no text — use it for yes/no or pick-one judgments, never for steps that must show a reason sentence. No longer required for the search index. CLI credentials come from the `OPENAI_API_KEY` process environment.
- **PyMuPDF (fitz)**: PDF text extraction and figure rendering
- **Pillow**: PNG→WebP conversion in `pipeline/prepare_deploy.py`
- **Zotero PDF storage**: `config.json` 의 `zotero.pdf_dir`. 같은 라이브러리를 여러 머신에서
  쓰면 경로가 다르므로 `get_zotero_dir()` 이 순서대로 해결한다 —
  ① `ZOTERO_DIR` 환경변수 → ② `zotero.pdf_dir_by_host[<hostname>]` (짧은 호스트명, 대소문자·
  `.local` 무시) → ③ `zotero.pdf_dir_candidates` 중 **실제로 존재하는** 첫 경로 → ④ `zotero.pdf_dir`.
  Zotero 의 `linked_file` 첨부는 **만들어진 머신의 절대경로**를 그대로 들고 있어서
  (`C:\\Users\\jehyu\\GoogleDrive\\Zotero\\...`), 경로를 하나로 박으면 다른 머신에서 1,025편이
  "파일 없음" 이 된다. `audit_zotero_pdf.resolve_pdf_path` 가 두 구분자 모두에서 파일명을 잘라
  로컬 디렉토리에서 찾는다.

### 저자↔기관 정확도는 교차 검증으로 못 잰다 (2026-08-13 측정)

OpenAlex 기탁 소속과 PDF 파서 결과를 비교해 일치율을 내려 했으나 **지표로
쓸 수 없다.** 335쌍에서 0%, 상위 관계까지 펼쳐 1,017쌍에서 1.7% 가 나왔는데
둘 다 오류가 아니라 **겸직과 입도 차이**였다.

```
Ming Y. Lu   OpenAlex: Brigham and Women's Hospital, Mass General, MIT
             PDF     : Broad Institute, Harvard Medical School      ← 양쪽 다 맞음

Gang Huang   OpenAlex: Peking University
             PDF     : National Key Laboratory of Data Space …      ← 후자가 전자 산하
```

- 한 저자가 여러 기관에 속하는 게 정상이고, 두 출처가 **서로 다른 소속을 골라**
  기록해도 불일치로 셈된다
- 상위 관계로 펼쳐도 `parent_name` 이 3,526곳 중 588곳에만 있어 대부분 해결 안 됨

**`check_attribution_accuracy.py` 는 일치율을 내지 않는다.** 두 출처가 완전히
다른 기관을 말하는 쌍만 뽑아 **국가 불일치 순으로** 정렬해 사람이 볼 목록을
만든다 — `University of Hong Kong` vs `Massachusetts Institute of Technology`
같은 건 겸직이 아니라 한쪽의 오류다.

**정확도는 표본 수동 검증으로만 확인된다.** 지금까지의 실측:

|검증|결과|
|---|---|
|LLM 판독 vs 마커 파서 (30편, 70쌍)|88.6% 일치, 불일치 8건 중 2건은 파서가 틀림|
|`shared-byline` 수동 검토 (16편)|4편 오류 발견 → 규칙 수정|
|라벨↔정식명 정합성 (13,208건)|불일치 368건(2.79%), 다수는 번역·정식명 오탐|

### 저자↔기관 파서를 고칠 때 반드시 회귀를 먼저 잰다

`pipeline/check_attribution_regression.py --snapshot` → 수정 → `--compare`.
논문 단위로 "어느 파서가 이 논문을 푸는가"를 기록하므로, 총계로는 보이지 않는
교환(신규 N편 / 손실 N편)이 드러난다. 손실이 있으면 exit 2.

이 절차가 실제로 막은 것들:

|시도|결과|
|---|---|
|마커 알파벳을 발견된 문자로만 제한|회귀 330|
|소속 블록을 고정 기호 집합으로 파싱|회귀 125|
|문서 각주가 지명한 알파벳을 무조건 신뢰|회귀 11|
|`looks_like_affiliation` 에 200자 상한|회귀 116 · 신규 23|
|`extract_header` 줄번호 가드를 ROR 기반으로 교체|회귀 1 · 목표 논문 미해결 → 되돌림|
|**후행 기호 마커(`MIT†`) + 전원 공통 기호(`■`) 무시**|**회귀 5 · 신규 0 → 되돌림**|

마지막 항목은 형태 자체는 실재한다(`MIT†`, `Google DeepMind‡`, `UC Berkeley§`).
그러나 대상 논문(`1455`, `1567`)은 그 수정으로도 끝까지 풀리지 않았고 — 블록을
읽어도 기관 행 대조에서 막힌다 — 대신 정상 동작하던 5편(`AutoGen`, `LIBERO`,
`Open Catalyst 2020` 등)이 깨졌다. **효과 0, 손실 5.**

### arXiv API 는 소속·DOI 보강에 쓰지 않는다 (2026-08-13 측정)

arXiv Atom API (`export.arxiv.org/api/query`) 를 저자 소속 또는 DOI 보강에
쓰자는 제안이 반복해서 나오는데, **둘 다 실측 결과 쓸 수 없다.**

|측정 대상|결과|
|---|---|
|`<arxiv:affiliation>` — 미해결 논문 56편|**0편 (0%)**, 저자 705명 중 0명|
|`<arxiv:affiliation>` — 코퍼스 무작위 150편|1편 (0.7%), 저자 1,642명 중 4명 (0.2%)|
|`<arxiv:doi>` — DOI 없는 arXiv 논문 805편 전수|**4편 (0.5%)**|

- **소속**: `<arxiv:affiliation>` 은 투고자가 제출 폼에 직접 입력해야만 채워지는
  선택 필드다. arXiv 는 PDF 에서 추출하지 않고 입력을 요구하지도 않는다.
  스키마에는 있지만 실제로는 거의 비어 있다.
- **DOI**: 805편 전수 조회에 **약 40분** 걸렸고 (한국망 429 로 5개 배치 실패,
  배치당 8초 대기 필수) 얻은 것은 4편이다. 비용 대비 가치가 없다.
- 저자별 소속이 실제로 필요하면 **Scopus (`authors.author[].affiliation`) 와
  OpenAlex (`authorships`)** 를 쓴다 — 둘 다 출판사 기탁 정보라 채워져 있다.
  전제 조건은 DOI 이고, DOI 보강은 `resolve_missing_dois.py` 의 제목 검색이
  담당한다 (2,374편 중 259편, 11%).

### 기관 후보가 없으면 사다리 전체가 놀고 있다 (2026-08-14 측정)

저자↔기관 파서 여덟 개와 LLM 판독기는 **모두 그 논문의 기관 목록
(`paper_institutions`) 에 접지**한다. 목록이 비어 있으면 페이지를 아무리 잘 읽어도
붙일 데가 없다. 커버리지가 낮을 때 파서부터 의심하기 전에 **후보가 있는지** 본다.

```sql
SELECT COUNT(*) FROM papers p
 WHERE EXISTS(SELECT 1 FROM paper_authors  WHERE paper_id=p.paper_id)
   AND NOT EXISTS(SELECT 1 FROM paper_institutions WHERE paper_id=p.paper_id);
```

발견 당시 415편이 여기 걸렸고, 이들은 `--unresolved`(unmarked-multi 필요) 와
`--augment`(linked>0 필요) 를 **둘 다 빠져나가** 어떤 보강도 받지 못하고 있었다.

|`paper_institutions.source`|건수|
|---|---:|
|`scopus+pdf`|8,947|
|`openalex`|3,204|
|`scopus-unconfirmed`|761|
|**`pdf`**|**297**|

기관 후보는 사실상 **기탁이 만들고 PDF 는 확인만** 하고 있었다. 원인은 PDF 경로가
후보를 뽑을 때 논문 전체를 한 줄로 이어붙인 뒤 마커로 쪼개, 모든 조각이 240자
상한에 걸려 버려진 것이다. Scopus 가 소속 문자열을 넘겨주는 논문만 살아남았다.

**고칠 때 지켜야 할 세 가지** (전부 실측으로 얻음):

1. **줄 단위로 훑되 자리로 거른다.** 창 전체를 줄 단위로 보면 본문 산문이 들어온다
   — `GPT-4o (OpenAI, 2023) and Claude (Anthropic, 2024)` 가 소속으로 읽힌다.
   `looks_like_affiliation` 도 이걸 통과시킨다(True). **틀린 것은 문자열이 아니라
   자리**이므로 문자열 검사로는 못 막는다. 초록 앞 맨줄(앞 25줄) + 마커로 시작하는
   줄, 두 자리만 본다.
2. **하이픈 줄바꿈은 매칭 전에 복원한다.** `University of Mary-` / `land` 는
   `University of Mary`(노스다코타의 실재 대학)로 **깨끗이 매칭되어 조용히 틀린다.**
   잘린 이름은 거부가 아니라 복원이 답이다.
3. **PDF 는 기관을 만들지 못한다.** 첫 실행에서 PDF 단독 경로가 기관 11개를 새로
   만들었고 **6개가 틀렸다** — 감사문의 재단(`Carnegie Corporation of New York`),
   줄바꿈에 잘린 이름(`Jiaotong University` ← Xi'an Jiaotong), 부서
   (`Research and Development Center`). 셋 다 **ROR 이 승인할 만큼 실재하는 이름**
   이었다. ROR 은 문자열의 실재만 판정하지 그 조각이 소속인지는 모른다. 그 11개가
   나른 링크는 738건 중 30건(4.1%) 뿐이라, `known_institution()` 으로 **이미 아는
   기관에만 연결**하게 했다. 기관을 새로 들이는 일은 기탁과 레지스트리가 맡는다.

결과: 근거 확정 3,628(86.5%) → **3,706(88.3%)**, 신뢰 링크 26,212 → **26,905**,
기관 0 논문 417 → **331**, ai4s 84.8% → **86.8%**, 파서 변경으로 링크를 잃은 논문 0.

### 근거 등급 목록은 `pipeline/lib/evidence.py` 한 곳에만 둔다 (2026-08-14)

`RESOLVED_SOURCES` 가 **네 모듈에 복사되어** 있었고 갈라졌다. `report_field_leaders`
와 `audit_author_attribution` 에서 `pdf.shared-byline` 이 빠져 있었는데, 전량
재계산으로 그 등급이 12 → 163편으로 커지자 **일어나지도 않은 2.7%p 커버리지 하락**
으로 보였다. 목록을 네 번 복사하면 그 목록은 반드시 자기 자신과 어긋난다.

지금은 `pipeline/lib/evidence.py` 가 단일 출처이고 네 소비자가 전부 import 한다
(`report_field_leaders`, `audit_author_attribution`, `extract_byline_llm`,
`check_attribution_accuracy`). 테스트가 **동일성(`assertIs`)** 으로 고정한다 —
값만 같은 별개 튜플이 바로 예전에 깨진 상태이기 때문이다.

튜플 순서는 **실행 순서**다. `llm.byline` 은 맨 뒤에 있고, 이는 약해서가 아니라
**돈과 시간을 쓰는 유일한 판독기**이기 때문이다. 300편 A/B 에서 순서를 올려도
해결하는 논문은 완전히 같았다(240 대 240, `only_parsers 0 / only_reader 0`).
순서는 reach 가 아니라 depth 를 살 뿐이고, depth 는 `--augment` 로 필요한 논문에만
산다. 테스트가 이 순서도 고정한다.

> **변이 테스트 주의**: `tuple(t)` 는 `t` 를 그대로 돌려준다. 사본을 만들어
> 검사하려면 `tuple(list(t))` 를 써야 한다. 통과하는 변이 테스트는 테스트가 아니다.

### 링크의 증거는 여러 개다 — `source` 는 기본키의 일부 (2026-08-15)

`paper_author_institutions` PK 는 `(paper_id, author_id, institution_id, source)`
다. `source` 가 키 밖에 있던 동안 **한 링크는 출처를 하나만** 들 수 있었고, 독립된
두 증거가 일치해도 그 사실이 사라졌다 — 200편 표본에서 기탁 링크의 **15.4%** 를
PDF 파서도 똑같이 도출했는데 전부 버려졌다. 재계산 후 지금은 26,911개 링크 중
**2,719개(10.1%)** 가 두 출처 이상의 확증을 달고 있다.

`INSERT OR IGNORE` 가 두 번째 출처를 무시했기 때문에 LLM 판독기 첫 실행이 **0행을
쓰고 곧이어 81편의 링크를 지웠다.** 삽입은 무시됐고 삭제는 무시되지 않았다.

**집계 규칙**: 링크 하나가 행 여러 개다. 행을 그대로 SUM 하면 **가장 잘 뒷받침된
링크가 두 번 계산된다**. 인용수·제1저자·교신저자 합산은 반드시
`SELECT DISTINCT paper_id, author_id, institution_id` 로 좁힌 뒤 집계한다.
`COUNT(DISTINCT paper_id)` 류는 영향 없다.

**삭제 규칙**: 그 실행이 **다시 만들 출처만** 지운다. 논문 재빌드는 `pdf.%` 만
지운다 — 무-조건 `WHERE paper_id=?` 는 `llm.byline` 까지 지웠고(415편 실행에서 1편
손실), `openalex`/`scopus` 까지 넣으면 그것들은 별도 스크립트가 만들므로 복구되지
않는다(60편 실행에서 546건 손실).

### 저자 신원: ORCID 는 참값이지만 '부착'은 아니다 (2026-08-15)

`authors.normalized_name` 이 **소문자 변환뿐**이라 한 사람이 여러 행으로 갈라져
있었다 — 악센트 56그룹(`Barabási`/`Barabasi`), 하이픈 변종 42그룹(U+2010/U+002D),
이니셜 간격 40그룹(`B.A.`/`B. A.`). 랭킹에 그대로 드러났다: ai4s 리포트가
`Pheng-Ann Heng(3)` 옆에 `Pheng‐Ann Heng(2)` 를 찍어 한 사람 실적을 반토막 냈다.
`lib/author_identity.fold_author_name()` 이 키다.

**폴딩이 글자를 지우면 안 된다.** 처음 쓴 `[^a-z0-9]` 는 키릴·CJK·한글을 통째로
지워 **모든 비라틴 이름이 빈 키로 접혀 한 저자로 병합**될 뻔했다. 결합 문자와
문장부호만 정규화하고 글자는 어느 문자체계든 보존한다.

**ORCID 는 식별자로는 믿을 수 있지만, 이름에 붙인 주체는 OpenAlex/Scopus 다.**
한 ORCID 를 두 행이 나눠 가진 11건 중 **2건이 서로 다른 사람**이었고
(`Sungdong Kim`/`Sunkyu Kim`, `S. B. King`/`Aditi T. Merchant`), 둘 다 OpenAlex
에서는 author id 가 달랐다. 그래서 규칙은:

- 같은 ORCID + 이름이 호환 → 병합 (`Gu, Xuemei`/`Xuemei Gu` 는 이름만으로는 안 접힘)
- 같은 ORCID + 이름이 비호환 → **병합하지 않고 양쪽의 ORCID 를 지운다.** 어느 쪽이
  맞는지 기록에 없으므로 한쪽만 남기는 것은 근거 없는 결정이다
- 호환 판정(`names_compatible`): 성이 일치하고, 나머지 토큰은 같거나 한쪽이 다른
  쪽의 이니셜. `Sungdong`/`Sunkyu` 는 둘 다 완전한 이름이라 거부된다

`orcid` 에 부분 UNIQUE 인덱스가 걸려 있다 (`WHERE orcid <> ''`).

**`외 다수`/`et al.` 는 저자명이 아니다.** 15행이 오염돼 있었고, 마커가 문자열
중간에 오는 경우도 있다(`Loubna Ben Allal 외 다수 (Hugging Face`) — 마커부터
끝까지 자른다.

마이그레이션 결과: authors 19,404 → **19,256** (병합 148), 재폴딩 3,436,
ORCID 정리 6, et-al 정리 15.

### 시도는 성공과 별개로 기록한다 (2026-08-15)

`extraction_attempts (paper_id, extractor, attempted_at, outcome, links, detail)`
— `linked | empty | unreadable | error`. 성공만 적는 표는 **"읽어봤나?"** 에 답하지
못한다. `llm.byline` 행이 없는 논문이 "안 읽음"인지 "읽었는데 못 붙임"인지 구분되지
않아, 보강 대상을 고를 때 이미 읽은 논문을 미판독으로 셌다. 페이지당 과금되는
판독기에서 이 차이는 **다시 청구되느냐**의 차이다.
`lib.evidence.record_attempt()` / `attempted()` 를 쓴다.

### 정의만 되고 호출되지 않는 정리 함수를 의심한다 (2026-08-14)

`drop_sub_unit_institutions()` 는 **1년 가까이 정의만 되어 있고 어디서도 호출되지
않았다.** 일회성 복구로 한 번 쓴 뒤 빌드에 연결하지 않아, 그날 이후 만들어진 부서
행은 계속 쌓였다. 지금은 `finalize()` 에서 다른 정리 단계와 함께 돈다.

판정 기준도 넓혔다. 이름이 `Department`/`College` 로 **시작**할 때만 걸러서는
`Research and Development Center`·`National Centre` 같은 것이 남는다 — **모든 기관이
공유하는 단어로만** 이루어져 고유명사가 하나도 없는 이름은 기관이 아니다
(`_is_generic_institution_name`). 줄바꿈이 고유명사를 삼켰을 때 남는 잔해다.

이런 이름은 **랭킹을 조용히 오염시킨다**. 제거 시 2편이 해결을 잃었는데, 둘 다
유일한 기관이 `National Centre` 였고 그 문자열은 **논문 어디에도 없었다**(기탁
오염). 회귀 검사기의 "손실"은 해결 수만 세므로, 거짓 귀속 제거와 구분되지 않는다
— 회귀가 보고되면 **그 논문의 원문을 직접 확인**한다.

## 분야별 기관·연구자 분석 (Field leaders)

`python pipeline/report_field_leaders.py --topic ai4s --top 20`

**근거 등급을 반드시 구분한다.** 논문이 어떤 기관 소속을 달고 있다는 사실
(`paper_institutions`)은 그대로 세도 되지만, **저자를 그 기관 중 하나에 귀속**시키려면
바이라인 위첨자가 필요하다. 기관이 여럿인데 마커가 없으면 빌더는 저자×기관 전조합을
넣는다 — `paper_author_institutions` 의 86%(31,566/36,667)가 이 `pdf.unmarked-multi`
추정이다. 이걸로 기관별 연구자를 세면 **그 기관에 있던 적 없는 사람**이 상위에 올라온다.

리포트가 세는 링크는 셋뿐이다:

|source|의미|
|---|---|
|`openalex`|출판사가 기탁한 저자↔기관 매핑 (ROR 기반) — 가장 강함|
|`pdf.byline-marker`|위첨자가 실제로 해석된 것|
|`pdf.sole-affiliation`|기관이 하나뿐이라 모호함이 없는 것|

`--include-guessed` 를 주면 전조합까지 포함하되 리포트에 경고가 찍힌다.

**OpenAlex 보강** — `python pipeline/enrich_openalex_authorships.py --execute`
DOI 보유 논문에 대해 저자별 기관(ROR)·교신저자 플래그·OpenAlex 저자 ID·ORCID 를 가져와
`source='openalex'` 로 **기존 PDF 링크 옆에** 추가한다(덮어쓰지 않음). 이게 없으면
교신저자와 ORCID 는 DB 전체에서 0건이다.

**피인용** — `python pipeline/run_metrics.py` (기본 30일 증분).
`--quiet` 는 진행 출력을 끄고, 수집은 전량을 모은 뒤 일괄 기록하므로 중간에 파일이
늘지 않는다. DOI 가 있어야 조회되므로 상한은 DOI 보유 논문 수다(현재 1,812/4,196 = 43%).
리포트가 커버리지를 함께 출력하는 이유 — 일부만 수집된 피인용으로 순위를 매기면
**수집된 논문이 먼저 올라올 뿐**이다.

## paper-curio (Zotero 플러그인) — 공통 로컬 리뷰 실행기의 Desktop 진입점

소스: `/Users/jehyunlee/Documents/내노트북/01_Work/01_Devs/AX/paper-curio` (TypeScript, Zotero 플러그인).
Curio의 모듈 패널은 공통 feature registry 요청을 만들고, CLI와 같은 계획 → 비용/전송
확인 → 명시적 실행 순서를 사용한다. 리뷰 기본값은 Anthropic Sonnet 5.5이며 OpenAI/Google은
명시 선택이다. `local` 제공자(oMLX `Qwen3.8-Flash-Next-oQ4e-mtp`)는 요약·대화 전용이다. 공유 코퍼스 writer는
reserve/register/cancel 트랜잭션과 공통 잠금으로 조정하고 Curio 목록을 갱신한다.
분류·연결·검색·타임라인·게시·이메일은 이 작업의 자동 후속 단계가 아니다.
게시와 이메일은 명시 요청 및 별도 cloud authorization, recipient, export-rights 확인이 필요하다.
자기가 만든 항목은 Zotero item 의 `extra` 에 `papercurio: {slug};{date}` 마커를 남긴다 —
출처 판별은 이 마커가 유일하게 확실한 신호다(슬러그 대소문자는 정황 증거일 뿐).

**리팩터링 이전 서지 DB 등록 완성도** (과거 `pipeline/audit_ingest_inputs.py` 실측, 현재 보장 아님; papercurio 224편 vs 본체 3,972편):

|지표|papercurio|본체|
|---|---|---|
|`source_documents(text)` 보유|78.1%|100%|
|저자↔기관 링크|70.1%|79.2%|
|기관 링크|82.1%|84.0%|
|`scopus-unconfirmed` 소속|22.8%|8.0%|
|`zotero_item_key` 누락|0편|44편|

- text.md 가 없는 49편 중 **40편은 Zotero 에 PDF 자체가 없다** — 추출할 원문이 없으니 본체도 동일하게
  비운다. papercurio 결함이 아니다. 나머지 10편은 PDF 가 리뷰 생성 **이후** 첨부된 경우다.
- `scopus-unconfirmed` 가 2.8배 높은 건 위 결과다: 대조할 본문이 없으면 Scopus 소속을 확인할 수 없어
  신뢰도 0.95(`scopus+pdf`) 로 승격되지 못한다.
- 당시 누락됐던 `bibliography.json`은 현재 공통 리뷰 실행기의 필수 산출물이다.
  로컬 리뷰에서는 서지정보·text 해시·리뷰 제공자/모델을 남기고 기관 보강은 별도 단계로 둔다.
  사이드카·작업 디렉터리·캐시는 로컬 전용이며 `docs/.assetsignore`로 배포에서 제외한다.

**PDF 를 나중에 붙일 때 주의**: 아이템의 `url` 을 눌러 받은 PDF 는 그 url 이 가리키는 논문이지 그
아이템의 논문이 아닐 수 있고, Zotmoov 가 파일명을 **아이템 제목으로 자동 변경**하므로 파일명으로는
절대 판별할 수 없다. 본문 텍스트로 확인해야 한다 —
`python pipeline/inspect_zotero_item.py --keys <KEY> --check-pdf`.
