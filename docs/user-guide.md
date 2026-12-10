# Paper Curation 활용 매뉴얼

처음 시작하면 **[초보자용 간단버전](manual/beginner.md)**, 자동화와 라이브러리 운영은
**[파워유저용 심화버전](manual/advanced.md)** 을 보세요. [매뉴얼 목차](manual/index.md)에서 두 제품의 관계와 읽는 순서를 안내합니다.

**어디에서 무엇을 설정하고, 어떻게 동작시키는지**를 단계별로 정리한 문서입니다.
설치 절차의 세부 옵션은 [Setup Guide](setup-guide.md), 전체 큐레이션 운영은
[Operations Manual](operations.md), 내부 구조는 [Architecture](architecture.md)를 참고하세요.

🇬🇧 [English version](user-guide.en.md)

![세 가지 사용 경로](../usage_workflow.png)

## 0. 먼저 알아둘 개념

| 개념 | 뜻 |
|------|----|
| **세 가지 경로** | **Read**(읽기·내보내기, 키 불필요) · **AI**(리뷰·요약·질의·비교, 선택한 제공자; Curio 리뷰의 관계 단계는 Anthropic도 필요) · **Collection**(색인·지표·서지·오디오·타임라인·동기화·배포·이메일, 명시적으로 요청할 때만) |
| **계획 → 확인 → 실행** | 독립 기능 모듈과 명령줄 작업은 먼저 **계획(plan)** 을 만들어 요구조건·전송 대상·예상 비용을 보여주고, 사용자가 **확인**한 뒤에만 **실행(execute)** 합니다. 계획 단계에서는 파일도 API 호출도 발생하지 않습니다. Curio의 원클릭 Review 생성은 예외로, 내부 준비 상태·자격증명 검사 뒤 바로 시작합니다. |
| **공통 레지스트리** | Zotero 플러그인(Paper Curio)과 명령줄(`run_feature.py`)이 같은 기능 목록 `pipeline/features.json`을 사용합니다. 기능 ID·요구조건 표는 [Setup Guide의 생성 영역](setup-guide.md#공유-기능-레지스트리)이 기준입니다. |
| **자격증명** | API 키는 **환경변수 → OS 키 저장소**(macOS Keychain 등) 순으로 읽습니다. 설정 파일·요청 JSON·로그에는 평문 키를 저장하지 않습니다. |
| **자동 폴백 없음** | 선택한 제공자가 실패해도 다른 회사 모델로 자동 전송하지 않습니다. 실패는 상태 코드로 그대로 보고합니다. |
| **한 기능 = 한 작업** | 독립 `local_review.py`는 추출·리뷰·HTML·서지만 만듭니다. Curio Review 생성은 등록, 기존 카테고리 분류(HDBSCAN approximate_predict, 모델 번들이 있는 토픽만, LLM 없음), 관련 논문 연결, 그 논문의 서지 DB 반영(저자 소속을 기관명·상위 기관·도시·국가로 정리)을 추가하며, 코퍼스 전체 카테고리 재적합(topic_modeling)·검색 색인·타임라인·메일·배포는 각각 따로 요청해야 실행됩니다. |

## 1. 설치와 연결 (처음 한 번)

### 1-1. paper-curation 설치 — 터미널

```bash
git clone https://github.com/jehyunlee/paper-curation.git && cd paper-curation
conda create -n py312 -c conda-forge python=3.12 pip -y && conda activate py312
pip install -r requirements.txt
PYTHONUTF8=1 python pipeline/setup.py
```

- 결과: 최소 `config.json`과 `docs/papers/`가 생깁니다. 키를 묻지 않고, 네트워크 호출이나 전체 파이프라인 실행도 없습니다.
- 확인: `python pipeline/run_feature.py --list`가 기능 목록 JSON을 출력하면 정상입니다.
- **Python은 3.12 정확히** 필요합니다(3.14 등은 거부). Windows에서는 로컬 리뷰·코퍼스 잠금이 아직 지원되지 않습니다(macOS/Linux).

### 1-2. Zotero 플러그인 설치 — Zotero

1. [Paper Curio 최신 릴리스](https://github.com/jehyunlee/paper-curio/releases/latest)에서 **사용 중인 Zotero 버전에 맞는 XPI**를 내려받습니다(Zotero 버전은 **Help → About Zotero**에서 확인).
   - Zotero **10.x** → `paper-curio-zotero10.xpi`
   - Zotero **9.x**(7·8 포함) → `paper-curio-zotero9.xpi`
   두 파일은 같은 소스·같은 기능이며 Zotero 호환 범위만 다릅니다.
2. Zotero → **Tools → Plugins → ⚙️ → Install Plugin From File…** → 내려받은 파일 선택.
3. 이후 업데이트는 Zotero가 자동으로 확인하며, 설치한 Zotero 버전용 파일만 받습니다. Zotero를 9에서 10으로 올리면 `paper-curio-zotero10.xpi`를 한 번 수동 설치하세요(설정·키 참조는 유지됩니다).

### 1-3. 두 프로그램 연결 — Zotero → Settings → Paper Curio → **출력 위치**

| 항목 | 입력할 값 |
|------|-----------|
| **paper-curation 루트 경로** | 1-1에서 클론한 폴더의 절대 경로 (`docs/papers/`가 있는 폴더). 비우면 `~/Documents/.../paper-curation` 등을 자동 탐색합니다. |
| **Python 경로** | 비우면 기본 conda `py312`를 사용합니다. 다른 위치에 만들었다면 그 인터프리터 경로를 적습니다. |
| **Fallback 출력 경로** | paper-curation이 없는 컴퓨터에서 기존 리뷰를 열람만 할 때 사용. 새 리뷰는 만들지 못합니다. |
| **기존 review 덮어쓰기** | 기본 OFF. 파이프라인이 만든 기존 리뷰는 건너뛰고, Curio가 만든 기존 리뷰는 리뷰를 다시 만들지 않고 등록·관련 논문 연결을 재시도할 때 재사용합니다. |

설정 창 상단의 상태 줄이 “연동됨”으로 바뀌면 연결이 끝난 것입니다.

### 1-4. API 키 저장 — Zotero → Settings → Paper Curio → **API 키**

1. **리뷰 제공자**에서 하나를 고릅니다: Anthropic · Sonnet 5.5(기본) / OpenAI · GPT-5 / Google · Gemini 4 Neon.
2. 해당 제공자의 키 입력칸에 키를 붙여 넣고 **OS 키 저장소에 저장** 버튼을 누릅니다.
   - 값은 OS 키 저장소로 들어가고, Zotero 설정에는 `credential:<provider>` 참조만 남습니다.
   - 같은 버튼에 **빈 값**을 저장하면 그 키가 삭제됩니다.
   - 버튼이 “먼저 paper-curation과 Python keyring 환경을 연결하세요”라고 하면 1-3을 먼저 끝내세요.
3. 다른 대화 제공자(OpenAI/Gemini)나 문헌 DB 키(Scopus 등)는 접힌 **다른 대화 제공자 및 선택 기능** 영역에서 같은 방식으로 저장합니다.

터미널에서 저장하려면(키를 화면에 표시하지 않음):

```bash
python -c 'import getpass,sys; sys.stdout.write(getpass.getpass())' | \
  python pipeline/credentials.py --operation write --provider anthropic
python pipeline/credentials.py --operation status --provider anthropic     # 값은 출력하지 않음
PYTHONUTF8=1 python pipeline/setup.py --check-feature review                # 준비 상태 진단
```

> 이전 버전(v0.9.x)의 평문 키 설정은 더 이상 읽지 않습니다. 업그레이드 후 위 절차로 키를 다시 저장하세요.
> 자동화 환경에서는 환경변수(`ANTHROPIC_API_KEY` 등)를 주입해도 되며, 환경변수가 OS 저장소보다 우선합니다.

## 2. 경로 A — 읽기 · 내보내기 (키 불필요)

| 하고 싶은 일 | 어디에서 | 어떻게 |
|--------------|----------|--------|
| 공개 사이트 열람 | 브라우저 | [Humanoid](https://paper-curation.jehyunlee.dev/humanoid/) · [Physical AI](https://paper-curation.jehyunlee.dev/physical-ai/) — 카드·검색·타임라인·논문별 리뷰 |
| 내 리뷰 열기 | Zotero 우클릭 → **paper-curation Review HTML 열기** | 이미 생성된 `docs/papers/{slug}/index.html`을 브라우저로 엽니다(생성하지 않음) |
| 연구기관 정보 보기 | Zotero 우클릭 → **paper-curation 연구기관 정보 보기** | 서지 DB에 든 그 논문의 소속기관·상위기관·도시·국가(ROR 링크·출처)와 저자별 소속을 별도 창에 표로 보여줍니다. 여러 편이면 한 창에 함께(읽기 전용) |
| 로컬 사이트 전체 열람 | 터미널 | `PYTHONUTF8=1 python pipeline/serve_local.py` → `http://localhost:8000/` |
| 공개 기관표 내보내기 (`institution-export`) | 기능 모듈 → **읽기 / 내보내기** → *공개 기관표 내보내기* | `outdir` 지정 → 실행 계획 확인 → 실행. 개인정보·수식·로컬 경로가 있으면 내보내기가 거부됩니다 |
| 로컬 PDF 추출만 (`extract`) | 기능 모듈 → **읽기 / 내보내기** → *로컬 PDF 추출* | 선택 항목의 PDF 경로가 자동 채워짐. 빈 `output_dir`에 `text.md`·`figures/` 생성. API 호출 없음 |

## 3. 경로 B — 논문 AI

### 3-1. 리뷰 생성 (Zotero에서) — `review`

1. 라이브러리에서 **논문 항목**을 선택합니다(PDF 첨부 줄이 아닌 상위 항목). 로컬 PDF가 첨부되어 있어야 합니다.
2. 우클릭 → **paper-curation Review 생성**.
3. 계획 창·OK·취소 없이 내부 준비 상태·자격증명을 검사한 뒤 즉시 실행합니다. Curio는 리뷰 예산을 전달하지 않습니다: PDF 텍스트·그림 추출 → 리뷰 → `review.md` + `index.html` + `bibliography.json` → 코퍼스 등록 → 공유 관련 논문 기능. 제목·초록·그림 캡션·본문 발췌만 선택한 제공자에 전송되고, 이어지는 **관련 논문** 단계는 SPECTER2 임베딩 공간에서 로컬로 계산하므로 아무것도 전송하지 않고 키도 필요 없습니다. 관련 논문은 카테고리 미배정 논문도 포함하며 카테고리 재적합·검색 재구축·타임라인·배포는 하지 않습니다. 등록 단계에서 그 논문 하나는 서지 DB에 오프라인으로 반영됩니다.
4. 최종 **completed** 상태는 등록과 관련 논문 연결까지 끝난 경우입니다. **partial**과 **연결 재시도**가 보이면 리뷰는 등록·보존됐지만 연결이 실패한 것이므로 그 제어로 연결만 재시도합니다. 연결 0개를 성공으로 표시하지 않습니다.
5. 결과 열기: 우클릭 → **paper-curation Review HTML 열기**.

여러 항목을 선택하면 순서대로 처리합니다. 비모달 진행 창은 최종 상태까지 유지되므로 Zotero에서 읽기·가져오기를 계속할 수 있습니다. 실행 중 같은 메뉴를 다시 누르면 현재 생성 중임을 보여 주고 **대기**(기본값) 또는 **처음부터 다시 시작**을 고릅니다. 다시 시작을 고르면 진행 창은 기다리는 동안 재시작 중을 표시합니다. 현재 Python 단계가 원자적 게시를 안전하게 마칠 때까지 기다린 뒤 협력 취소를 요청합니다. 이전 작업의 남은 단계와 소유 예약 정리가 끝나면 같은 현재 논문과 아직 처리하지 않은 선택 항목을 덮어써 저장된 리뷰 캐시를 우회하고 새로 생성합니다. 중복 동시 생성은 없고 이미 청구된 API 비용은 환불되지 않습니다. 덮어쓰기 OFF에서 Curio가 만든 리뷰를 재시도하면 기존 리뷰를 재사용해 등록·연결을 다시 시도하고, 파이프라인이 만든 기존 리뷰는 기존 건너뛰기 의미를 유지합니다.

### 3-2. 리뷰 생성 (명령줄에서) — `review`

[Setup Guide의 요청 예시](setup-guide.md#단일-pdf-로컬-리뷰)를 `review-request.json`으로 저장한 뒤:

```bash
python pipeline/local_review.py --request review-request.json            # 계획만 (파일·API 호출 없음)
python pipeline/local_review.py --request review-request.json --execute  # 확인 후 실행
```

`--request`는 **JSON 파일 경로**를 받습니다. 종료 코드 0은 `ready`/`completed`/`exists`, 2는 차단 상태입니다.

`local_review.py`는 독립 실행으로 추출·리뷰 생성·HTML·서지 사이드카만 만듭니다. 요청의 선택적 예산 계약은 그대로이며 Curio에는 적용되지 않습니다.
이미 등록한 리뷰의 공유 연결 단계만 계획·실행하려면:

```bash
python pipeline/refresh_paper_connections.py --slug SLUG
python pipeline/refresh_paper_connections.py --slug SLUG --execute
```

### 3-3. 요약 · 질의 · 비교 (기능 모듈) — `summary` · `chat` · `comparison`

1. 근거로 쓸 논문(1편 이상, 비교는 2편 이상)을 선택한 상태에서 우클릭 메뉴 맨 아래 → **(adv.) run Paper Curation modules** → **논문 AI** 탭.
   (우클릭 **paper-curation Comparison**은 같은 화면의 *근거 기반 비교* 카드를 바로 엽니다.)
2. 카드에서 **선택한 PDF 본문 사용**을 누르면 선택 논문의 본문이 `sources`에 채워집니다.
3. 제공자를 고릅니다. 요약·질의는 **local** 제공자(oMLX `Qwen3.8-Flash-Next-oQ4e-mtp`)도 선택할 수 있습니다(무료, 로컬). 비교와 리뷰는 클라우드 제공자만 지원합니다.
4. `question`(질의는 필수)과 필요하면 비용 상한·단가를 적습니다.
5. **실행 계획 확인** → 계획 JSON에서 제공자·전송 대상·비용을 읽습니다 → **선택 작업 실행** → 확인 대화상자에서 OK.
6. 결과는 **원문 인용이 붙은 주장 목록**입니다. 인용을 원문에서 찾을 수 없는 답변은 거부되며, 근거가 부족하면 `insufficient-data`로 끝납니다.
7. **결과 JSON 내보내기** 또는 **공유용 HTML 보고서 내보내기**로 저장합니다. HTML 보고서에는 로컬 경로·키가 들어가지 않습니다.

입력을 고치면 이전 계획은 무효가 되어 다시 **실행 계획 확인**을 눌러야 합니다.

### 3-4. AI Chat (PDF와 대화)

우클릭 → **paper-curation AI Chat — single / multiple**. paper-curation 연동 없이도 동작하는 기존 기능이며, 창 상단에서 모델을 고르고 EN/KO 답변 언어를 바꿀 수 있습니다. 여기서 쓰는 키는 1-4에서 저장한 OS 키 저장소 또는 환경변수를 사용합니다.

## 4. 경로 C — 컬렉션 관리 · 선택 기능

모두 우클릭 → **(adv.) run Paper Curation modules**의 **컬렉션 관리** / **선택 기능** 탭, 또는 명령줄 `run_feature.py`에서 실행합니다. 명령줄은 요청 JSON 파일을 만들어 `--request` 로 넘기고, 계획을 확인한 뒤 `--execute`를 붙입니다.

```bash
python pipeline/run_feature.py --list                                   # 기능 목록·요구조건
python pipeline/run_feature.py --request feature-request.json           # 계획
python pipeline/run_feature.py --request feature-request.json --execute # 실행
```

요청 파일 형식: `{"schema_version":1,"feature":"<기능 ID>","params":{...},"provider"?:..., "budget"?:...}`

### 4-1. 검색 색인·조회

`related-papers` 기능은
`params: {"slug":"SLUG"}`를 받습니다. 자격증명이 필요 없고, Curio Review 생성과
같은 임베딩 공간 최근접 이웃 계산을 하며(LLM 호출 없음) 카테고리 재적합·검색
재구축은 하지 않습니다.

이 로컬 기능의 요청에는 `provider`와 `credential_ref`를 넣지 않습니다.
Anthropic 필드를 보내는 옛 Paper Curio는 이 계약에 맞춘 업데이트가 필요합니다.
그 버전에서 연결 단계가 실패하면 리뷰를 다시 생성하지 말고
`python pipeline/refresh_paper_connections.py --slug SLUG --execute`로 연결만 갱신합니다.

| 기능 ID | 필요한 것 | 메모 |
|---------|-----------|------|
| `keyword-search` | 키 없음 | `params.operation`이 `build`면 BM25 색인 생성, `query`(기본)면 조회. Google 없이 동작 |
| `semantic-search` | Google 키 | 임베딩 기반 색인·조회. BM25 색인에 의미 검색을 요청하면 자동 대체 없이 명시적으로 거부됩니다 |

```json
{"schema_version":1,"feature":"keyword-search","params":{"topic":"my_topic","operation":"build"}}
```

### 4-2. 지표 · 서지 DB · 기관표

| 기능 ID | 필요한 것 | 메모 |
|---------|-----------|------|
| `metrics` | 키 없음(공개 API) | 피인용·레퍼런스를 `citations.md`·`references.md`에 누적 |
| `bibliography-update` | 키 없음(기본 offline) | 변경분을 로컬 DB에 반영하는 독립 단계. Zotero 원격·이메일은 건드리지 않습니다 |
| `institution-export` | 키 없음 | 공개용 기관 정규화 표(CSV·XLSX) |

### 4-3. 오디오 · 타임라인

| 기능 ID | 필요한 것 | 메모 |
|---------|-----------|------|
| `audio` | Google 키, `ffmpeg` | 기존 리뷰(또는 검증된 저장 대본)로 MP3 생성. 메일은 보내지 않습니다 |
| `timeline-text` | Anthropic 키 | 카테고리 내러티브(텍스트)만 |
| `timeline-image` | PaperBanana 설정 + 백엔드 키 | 저장된 내러티브로 그림만. 준비 안 된 백엔드는 계획 단계에서 `needs-runtime`으로 막힙니다 |

### 4-4. 동기화 · 배포 · 이메일 (확인 필수)

| 기능 ID | 필요한 것 | 메모 |
|---------|-----------|------|
| `zotero-sync` | Zotero API 키, `config.json`의 컬렉션 매핑 | 기본 `dry_run: true`. 실제 삭제 반영은 `dry_run:false` + `confirm:true` |
| `publish` | Cloudflare 토큰·계정 ID, Node.js, Git | `confirm:true` 필수. 업로드·저장소 변경이 일어나므로 공개 권한을 먼저 확인 |
| `email` | Resend 키 | **기존 MP3 파일**을 지정 수신자에게 전달. 오디오를 새로 만들지 않습니다 |

### 4-5. 컬렉션 전체 처리 (고급)

- Zotero 컬렉션 우클릭 → **이 컬렉션 전체 처리 (리뷰·주제분류·타임라인)** — 새 컬렉션이면 별칭을 물어 `config.json`에 등록한 뒤 실행합니다(배포 제외).
- 터미널: 반드시 `--dry-run`으로 계획을 먼저 봅니다.

```bash
PYTHONUTF8=1 python pipeline/run_full.py --topic my_topic --mode curate --source zotero --dry-run
```

전체 처리가 실행 중이면 같은 코퍼스의 리뷰·모듈 작업은 잠금 때문에 `busy`로 대기합니다. 모드·복구 절차는 [Operations Manual](operations.md)을 보세요.

## 5. 상태와 오류 메시지 읽는 법

| 상태 | 의미 | 할 일 |
|------|------|-------|
| `ready` | 계획 완료, 실행 가능 | 내용 확인 후 실행 |
| `exists` | 파이프라인이 만든 같은 논문의 완성된 리뷰가 이미 있음 | 덮어쓰려면 설정 **기존 review 덮어쓰기** ON |
| `needs-key` | 선택한 제공자의 키가 없음 | 필요한 키를 1-4에서 OS 키 저장소에 저장 |
| `needs-runtime` | Python 3.12·PyMuPDF·제공자 SDK·PaperBanana 등 준비 안 됨 | 1-1, 1-3 확인. `setup.py --check-feature <기능>` |
| `insufficient-data` | PDF 없음/읽기 실패/메타데이터 불일치, 근거 부족 | PDF 첨부·항목 선택 확인 |
| `budget-exceeded` / `budget-unavailable` | 상한 초과 / 단가 미확정 | 독립 기능 요청의 예산·단가를 조정. 모델은 호출되지 않았음 |
| `blocked` | `confirm:true`가 필요한 작업 | 의도한 작업이면 확인 값 추가 |
| `busy` | 다른 코퍼스 작업(전체 처리, 다른 리뷰)이 진행 중 | 끝난 뒤 재시도 |
| `completed` | 성공 | — |
| **partial** (“연결 실패”) | 리뷰는 등록·보존됐지만 관련 논문 연결을 끝내지 못함 | **연결 재시도**를 사용합니다. 리뷰를 다시 만들지 않고 관계 단계만 재시도합니다 |

플러그인 오류 메시지는 `[코드]`를 함께 표시합니다(예: `[corpus-busy]`). 원인 문구는 안전한 고정 메시지이며, 제3자 라이브러리의 원문 오류는 키 노출 위험 때문에 표시하지 않습니다.

## 6. 자주 묻는 질문

- **무엇이 외부로 전송되나?** Curio Review 생성은 제목·초록·그림 캡션·본문 발췌(최대 12,000자)를 **선택한 리뷰 제공자**에게 보내고. 관련 논문은 임베딩 공간에서 로컬로 계산해 전송이 없습니다. 독립 `local_review.py`는 첫 전송과 로컬 리뷰·HTML·서지 출력만 수행합니다. 요약·질의·비교: 선택한 PDF 본문. 읽기·키워드 검색·추출·오프라인 서지 반영은 전송이 없습니다.
- **다른 제공자로 자동 재시도하나?** 하지 않습니다. 실패는 상태로 보고되며, 재시도는 사용자가 명시적으로 합니다.
- **키가 평문으로 남는 곳은?** 없습니다. 설정에는 `credential:<provider>` 참조만, 값은 OS 키 저장소. `credentials.py --operation read`는 플러그인 내부 파이프 전용이므로 터미널에서 실행하지 마세요.
- **Windows에서 리뷰가 안 된다.** 로컬 리뷰·코퍼스 잠금은 POSIX 파일 잠금이 필요합니다. 읽기와 AI Chat은 동작합니다.
- **비용은?** 리뷰 1편은 대략 $0.05–0.15(모델·분량에 따라 다름)이며 Curio Review 생성에는 금액 상한이 없습니다. 독립 요약·질의 요청은 선택적으로 예산을 지정할 수 있고, local 모델로는 무료 실행할 수 있습니다.
- **기존 전체 파이프라인(run_full)은 없어졌나?** 아닙니다. 4-5의 고급 작업으로 그대로입니다. Curio Review 생성은 등록, 기존 카테고리 분류(HDBSCAN approximate_predict, 모델 번들이 있는 토픽만, LLM 없음), 관련 논문 연결, 그 논문의 서지 DB 반영만 더하며 코퍼스 전체 카테고리 재적합(topic_modeling)·검색 재구축·타임라인·배포를 자동 실행하지 않습니다.
