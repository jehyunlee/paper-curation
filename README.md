# Paper Curation

**키 없이 설치하고, 단일 PDF 리뷰부터 전체 큐레이션까지 필요한 범위만 명시적으로 실행합니다.**

논문 PDF → 한국어 구조화 리뷰 → 자동 분류 → 연구 동향 타임라인 → 검색 가능한 사이트 + **Deep Research**(논문 근거 RAG Q&A)까지 — Claude Code가 오케스트레이션하는 개인 논문 큐레이션 파이프라인.

**라이브 데모 — 설치 없이 바로 보기:**

- **Humanoid** — https://paper-curation.jehyunlee.dev/humanoid/
- **Physical AI** — https://paper-curation.jehyunlee.dev/physical-ai/

**세 가지 경로 — 필요한 범위만 고르고, 계획을 확인한 뒤 실행합니다:**

![세 가지 사용 경로](usage_workflow.png)

| 경로 | 무엇을 | 필요한 것 | 어디에서 |
|------|--------|-----------|----------|
| **Read** | 생성된 리뷰·검색·타임라인 열람, 공개 기관표·보고서 내보내기 | 키 없음 | 웹 사이트 · Zotero 우클릭 **Review HTML 열기** · 기능 모듈 |
| **AI** | PDF 리뷰, 근거 기반 요약·질의·비교, AI Chat | 선택한 제공자 (Anthropic 기본 / OpenAI / Google, 요약·질의는 로컬 oMLX 모델 가능) | Zotero 우클릭 **Review 생성** · **Paper Curation 기능 모듈** · CLI |
| **Collection** | 검색 색인·지표·서지 DB·오디오·타임라인, Zotero 동기화·배포·이메일, 컬렉션 전체 처리 | 기능별 요구조건, 명시적 확인 | 기능 모듈 **컬렉션 관리 / 선택 기능** 탭 · `run_feature.py` · `run_full.py` |

독립 기능 모듈과 CLI 작업은 **계획(요구조건·전송 대상·비용) → 확인 → 실행** 순서입니다.
`local_review.py`는 추출·리뷰·HTML·서지 사이드카를 만들고, 공유 코퍼스에 등록된 논문은
소속 토픽 페이지·검색 색인·이미 존재하는 네트워크까지 갱신합니다. 신규 예약 논문은
등록 완료 후 갱신하며, 코퍼스 밖 독립 출력에는 적용하지 않습니다. Curio **Review 생성**은
클릭 즉시 내부 준비 상태·자격증명을 검사한 뒤 리뷰 등록과 공유 관련 논문 기능을
자동으로 더합니다. Curio는 리뷰 예산을 전달하지 않습니다. 이 원클릭 작업에는 계획 확인 창·OK·취소가 없습니다. 관련 논문 후보는
SPECTER2 코사인 + 제목·저자 BM25/RRF로 로컬 검색하지만, 설명 캐시 미스 시에는
양쪽 논문의 요약(제목·분류·리뷰 핵심·독창성 요약)을 Anthropic Sonnet 5에 보내는 짧은 유료 설명 호출이 추가됩니다.
검색 색인은 기존 모드·모델을 유지하고 캐시를 재사용하며, hybrid의 새 청크는 Google
임베딩 호출이 필요할 수 있습니다. 갱신 실패 시 생성된 리뷰는 보존하고 실패 단계를
명시합니다. 코퍼스 전체 카테고리 재적합, 타임라인, 배포, 서지 DB 반영은 자동 실행하지
않습니다. 실패해도 다른 제공자로 자동 전송하지 않고, API 키는 설정 파일이 아닌
**OS 키 저장소**에 둡니다.

📘 **[활용 매뉴얼](docs/user-guide.md)** — 어디에서 무엇을 설정하고 어떻게 동작시키는지 단계별 안내
(설치·연결 → 키 저장 → 리뷰 → 모듈 → 상태 메시지 읽는 법). Zotero 플러그인 Curio와 CLI는
같은 기능 레지스트리를 사용하며, 기능 ID·요구조건 표는
[Setup Guide의 생성 영역](docs/setup-guide.md#공유-기능-레지스트리)이 기준입니다.

🇬🇧 [English README](README.en.md)

### Zotero 신규 논문 자동 리뷰와 KG 갱신 (macOS, Python 3.12)

개인 라이브러리의 `zotero.intake_topic`에 해당하는 컬렉션을 약 3분마다 확인합니다.
`ai4s+scisci`는 **AI4S와 SciSci 두 컴렉션의 합집합**입니다. 최초 목록은 건너뛰고,
새로 들어온 항목에 로컬 PDF가 하나 있고 저장이 끝났을 때 처리합니다. 이미 등록한
논문은 중복 생성하지 않습니다. Zotero 원본은 읽기 전용입니다. 등록된 논문의 토픽은
그 항목이 실제로 들어 있는 구성 컴렉션(`scisci`, `ai4s`, 또는 둘 다)이 먼저이고 합집합
`ai4s+scisci`가 뒤따릅니다. 첫 번째가 `primary_topic`이며, 각 토픽에서 분류·관련 논문·뷰가
만들어집니다.

자동 리뷰는 Claude Code 개인 구독으로 Sonnet 5.5에 논문에서 추출한 텍스트와
서지 정보를 보냅니다. 리뷰와 Data Artifacts 분석 모두 구독 인증이 필요합니다.
API 키나 다른 모델로 자동 전환하지 않습니다. 자체 결제 한도는 두지 않습니다.
[Claude 구독 사용량](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan)과
[추가 사용량 설정](https://support.claude.com/en/articles/12429409-manage-usage-credits-for-paid-claude-plans)이 적용됩니다.
수동 리뷰 및 KG 질문의 모델 설정은 독립적입니다. Paper Curio에서 리뷰 제공자를
‘Claude 구독’으로 고르면 리뷰, 관련 논문 연결 설명, 논문 비교·요약도 같은 구독
(`credential:claude-subscription`, Sonnet 5.5)으로 실행되고 API 키를 읽지 않습니다.
배치 스크립트(`topic_modeling.py` Step 6, `rebuild_connections.py`,
`refresh_paper_connections.py`, `classify_papers.py`)의 관련 논문 연결 설명은
`config.json`의 `"relation_explanations": {"credential": "claude-subscription"}`로
같은 구독에 올립니다. 이 항목이 없으면 Anthropic API 키(`claude-sonnet-5`)를 씁니다.
한쪽에서 만든 설명은 다른 쪽에서도 캐시로 재사용합니다. 서브토픽 명명·카테고리 그룹화,
카테고리 요약, 인사이트, 타임라인 서사는 여전히 API 키로 실행합니다.
Claude Code는 로그인을 키체인에 `USER`별로 저장하므로 모든 호출은 실제 사용자 이름으로
실행해 한 번의 로그인을 리뷰·KG·터미널이 공유합니다.

처음 설치할 때 저장소 루트에서 Python 3.12 환경으로 다음 명령을 실행합니다.

```bash
python pipeline/auto_review.py --init
python pipeline/auto_review.py --enable
```

이후 [구독 로그인 바로가기](scripts/claude_review_login.command)를 실행하면 인증을 확인하고
감시를 시작합니다. `needs-login` 상태가 계속될 때도 같은 바로가기를 사용합니다.
KG 서버를 시작하면 활성화된 감시가 재개됩니다. Mac 로그인 때 감시와 KG 서버를
함께 시작하려면 저장소 루트에서 다음 명령을 한 번 실행합니다.

```zsh
/bin/zsh scripts/login_services.command install
```

현재 사용자의 `~/Library/LaunchAgents/dev.paper-curation.login.plist`에 등록합니다.
로그인하면 Terminal에서 시작 스크립트가 한 번 실행되므로 창이 보일 수 있습니다.
브라우저는 자동으로 열리지 않습니다. [KG 화면](http://127.0.0.1:8888/)은 필요할 때 엽니다.
같은 KG가 이미 실행 중이면 재사용합니다. 다른 서비스가 8888 포트를 사용 중이면
`occupied`로 표시하고 그 서비스를 유지합니다. 감시를 중지하거나 일시 정지한 설정도 유지됩니다.

`/bin/zsh scripts/login_services.command status`로 등록과 실행 상태를 확인합니다.
`/bin/zsh scripts/login_services.command uninstall`은 다음 로그인부터의 자동 시작만
해제합니다. 이미 실행 중인 프로세스는 유지됩니다.
KG 서버 코드를 변경했다면 대화와 초안을 저장하고
`/bin/zsh scripts/login_services.command restart-kg`를 실행합니다.
이 명령은 이 저장소의 로컬 서버가 맞고 사용 중인 연결이 없는지 확인합니다.
재시작 후에는 페이지를 새로고침하고 파일을 다시 첨부합니다.
리뷰 처리 상태는 `python pipeline/auto_review.py --status`로 확인합니다. 일시 정지는 `--pause`,
재개는 `--enable`입니다. 처리 상태와 기준 목록은 `.cache/auto-review/`에 보존합니다.

리뷰가 완료되면 로컬 인덱스와 서지 DB에 등록한 뒤 수동 리뷰와 같은 마무리를 합니다.
연관 논문(분류, 후보 검색, Anthropic API 키로 쓰는 관계 설명)을 계산하고, 토픽 사이트의
화면과 검색 인덱스(검색 인덱스는 Google 임베딩 비용이 생길 수 있음), KG를 갱신합니다.
배포와 이메일은 실행하지 않습니다. 연관 논문이나 화면 갱신이 실패하면
`kg_pending`으로 남겨 다음 주기에 실패한 단계부터 다시 시도합니다. 생성 중 중단 등으로
`held`에 표시된 논문은 원인 확인 후 `python pipeline/auto_review.py --retry ITEM_KEY`로
다시 대기열에 넣습니다. 이때 구독 사용량이 다시 차감될 수 있습니다.

> **[기능 지도 바로 열기](https://tech.jehyunlee.dev/paper-curation/feature-map.html)** — 기능·파이프라인을 펼치고 클릭해 설명, 비용, 전송 대상을 확인하세요. 설치 없이 브라우저에서 동작합니다. [English](https://tech.jehyunlee.dev/paper-curation/feature-map.en.html)

<details>
<summary>🐱 전체 큐레이션(Collection 경로) 파이프라인 한 장 — 수집부터 배포까지</summary>

![Paper Curation 전체 파이프라인](workflow.png)

</details>

> 📚 **[서지 확정 — 누가 어디 소속인가](docs/attribution.md)** — 논문의 저자를
> 기관에 귀속시키는 과정, 왜 LLM 을 마지막에 두는지, 저자 신원을 어떻게
> 정하는지를 따로 정리했습니다.

### 기관명 정규화 기준

서지 DB의 기관명은 아래 규칙을 따릅니다. 일회성 정리가 아니라 **서지 DB를 빌드할 때마다**
(`build_bibliography_db.py`, 리뷰 실행의 finalize) 마지막 단계로 다시 적용됩니다.

**리뷰를 생성하면 그 논문의 저자 소속이 바로 서지 DB에 들어갑니다.** 리뷰가 코퍼스에 등록된 뒤
화면 갱신 단계(`refresh_paper_views.py`)가 `build_bibliography_db.py --review <slug> --offline`을
실행합니다. Zotero 첨부 PDF의 텍스트와 사이드카로 논문·저자·소속을 넣고, 저자별 소속을 잇고,
아래 규칙까지 적용해 기관명·상위 기관·도시·국가 네 칸이 채워진 상태로 끝납니다. 이 단계가
실패하면 리뷰 결과는 남기고 화면 갱신을 실패로 보고합니다(재시도 명령 포함).

1. **기관명** — 대학·연구소 단위로, 영문 공식 명칭을 씁니다. 공식 명칭은 ROR(연구기관
   레지스트리)의 영문명입니다(`Georgia Institute of Technology`, `Georgia Tech` 아님). ROR에
   영문명이 없으면 영문 위키백과 문서 제목, 그것도 없으면 원어 명칭을 씁니다. 다국적 기업의
   국가 표기는 뗍니다(`IBM (United States)` → `IBM`). 논문마다 표기가 달라도 한 기관은 한 이름입니다. 학부·단과대
   (`Harvard Medical School`, `Johns Hopkins University School of Medicine`)는 소속 대학으로
   합칩니다. 단, 그 자체로 독립 기관인 곳(`King's College London`, `Hamamatsu University
   School of Medicine`)은 그대로 둡니다.
2. **상위 기관(parent)** — Helmholtz Association, Max Planck Society, Chinese Academy of
   Sciences처럼 실제 조직 구조상의 상위 기관만 둡니다. University of California 같은
   대학 시스템, 정부·위원회는 상위 기관이 아닙니다. 상위 기관명도 1번 규칙을 따릅니다.
   상위 기관 항목은 비워 두지 않습니다. 상위 기관이 없으면 기관명을 그대로 넣습니다(`IBM`의
   상위 기관은 `IBM`). 그래야 상위 기관으로 묶을 때 `IBM Research - Zurich`와 `IBM`이 함께
   묶입니다.
   `Institute`·`Laboratory`가 들어간 기관은 상위 기관 유무를 검토 목록으로 뽑을 수 있습니다.
3. **소속 번호 제거** — `3Stanford University` → `Stanford University` (`3M`, `23andMe`처럼
   이름의 일부인 숫자는 유지).
4. **워터마크 무시** — `Authorized licensed use limited to: …`, `Downloaded on/from …` 같은
   출판사 다운로드 문구는 소속이 아닙니다.
5. **한 줄로** — 줄바꿈과 줄끝 하이픈(`Uni- versity`)을 이어 붙입니다.
6. **도시·국가** — 소속 문자열에 명시돼 있으면 그대로(`…, Seoul, Republic of Korea` → Seoul,
   South Korea), 없으면 ROR 레코드의 위치(GeoNames)를 씁니다. 국가명은 위키백과 표기
   (`South Korea`, `Czech Republic`)로 통일합니다.

덧붙여 "Research Center", "Interaction"처럼 **일반 명사구만으로 맞은 ROR 연결은 버립니다**
(본문 문장의 `interaction`이 기관 `InterAction`으로 붙던 문제).

**출처 우선순위.** 소속은 논문 자체(Zotero 첨부 PDF의 바이라인·소속 블록, Scopus와 대조된
PDF)를 따릅니다. DOI로 조회한 OpenAlex 소속은 **논문 본문에 그 기관 이름(ROR 이름·별칭·약칭)이
실제로 나올 때만** 남깁니다. 저장된 DOI가 인용 문헌의 것이면 남의 논문 소속이 통째로 붙기
때문입니다(HelioX에 Nature Methods 논문의 Tübingen이 붙던 문제). 같은 논문에 하위 기관
(`IBM Research - Zurich`)이 있으면 조회로 붙은 상위 기관(`IBM`) 링크는 뺍니다. 한 줄에
위첨자 번호(`⁴ … ⁵ …`)로 붙은 여러 소속은 번호마다 나눠 읽습니다.

**검토 중 발견한 오류는 규칙 파일로 고칩니다.** 잘못 연결된 기관, 틀린 이름·도시·국가는
[`pipeline/data/institution_corrections.json`](pipeline/data/institution_corrections.json)
([내려받기](https://raw.githubusercontent.com/jehyunlee/paper-curation/master/pipeline/data/institution_corrections.json))에
한 줄씩 추가하면 다음 빌드부터 계속 적용됩니다. 규칙마다 `reason`이 필수입니다.
위키백과 제목 고정본은 [`pipeline/data/institution_wikipedia_titles.json`](pipeline/data/institution_wikipedia_titles.json)입니다.

```bash
python pipeline/normalize_institutions.py                      # 바뀔 내용 미리보기 (DB 안 씀)
python pipeline/normalize_institutions.py --apply              # 적용
python pipeline/normalize_institutions.py --refresh-wikipedia  # 위키백과 제목 갱신 (네트워크)
python pipeline/normalize_institutions.py --parent-report institutes.csv  # 2번 검토 목록
```

교정 규칙 형식과 운영 절차는 [서지 확정 — 기관명 정규화](docs/attribution.md#기관명-정규화)에 있습니다.

## 목차

- [📘 활용 매뉴얼](docs/user-guide.md) — 설정 위치와 단계별 동작법
- [📖 독자로 둘러보기](#-독자로-둘러보기)
- [🔧 운영자로 설치하기](#-운영자로-설치하기)
- [💰 비용 가이드](#-비용-가이드)
- [기능](#기능)
- [파이프라인](#파이프라인)
- [사용 모드](#사용-모드)
- [서지 확정](docs/attribution.md) — 저자↔기관 귀속, 근거 등급, 검증
- [문서](#문서) — Setup / Operations(megasearch · 한국 망 우회 · Concurrency) / Architecture
- [발표/참고자료](#발표참고자료)

## 📖 독자로 둘러보기

설치도, API 키도 필요 없습니다. 위 라이브 데모 링크를 열면 바로 열람할 수 있습니다.

- **웹에서 보기** — [Humanoid](https://paper-curation.jehyunlee.dev/humanoid/) · [Physical AI](https://paper-curation.jehyunlee.dev/physical-ai/). 카테고리별 카드, 검색, 타임라인, 논문별 한국어 리뷰 페이지가 모두 정적으로 제공됩니다.
- **Deep Research 사용법** — 토픽 페이지 상단의 검색창에 자연어로 질문하면 됩니다. **검색(retrieval)은 키가 전혀 필요 없습니다** — 질의 임베딩은 서버(worker `/api/embed`)가 대신 계산합니다. 답변 생성만 본인 API 키(BYOK)를 브라우저에 입력하면 되며, 입력한 키의 제공자 하나로만 근거 답변을 스트리밍합니다(다른 제공자로 자동 전송 없음). 코퍼스 밖 최신 정보가 필요하면 **웹 검색 토글**을 켜 인라인 링크 인용으로 보강할 수 있습니다.
- **RSS 구독** — 각 토픽은 Atom 피드를 제공합니다: [Humanoid feed](https://paper-curation.jehyunlee.dev/humanoid/feed.xml) · [Physical AI feed](https://paper-curation.jehyunlee.dev/physical-ai/feed.xml). 리더로 구독하면 새로 추가되는 리뷰를 받아볼 수 있습니다.

## 🔧 운영자로 설치하기

기본 설치에는 API 키나 Zotero 컬렉션이 필요하지 않습니다. `setup.py`는 완전
비대화형으로 최소 `config.json`과 `docs/papers/`를 만들며, 키를 묻거나
`config.json`에 복사하지 않고 전체 파이프라인도 자동 실행하지 않습니다.

**가장 쉬운 방법 — Claude Code에서 한 줄** (전체 설치 플로우는 [CLAUDE.md](CLAUDE.md)의 "Installation Flow (Claude Code)" 참고):

> "여기에 paper-curation을 설치해줘: https://github.com/jehyunlee/paper-curation"

**수동 설치:**

```bash
# 1) 클론 + 의존성 (단일 conda env: py312)
git clone https://github.com/jehyunlee/paper-curation.git && cd paper-curation
conda create -n py312 -c conda-forge python=3.12 pip -y && conda activate py312
pip install -r requirements.txt

# 2) 키 없는 로컬 config + SKILL 생성/설치 (파이프라인은 실행하지 않음)
PYTHONUTF8=1 python pipeline/setup.py

# 기능 목록과 요청 계획(쓰기 없음)
python pipeline/run_feature.py --list
python pipeline/run_feature.py --request feature-request.json
```

기본 설치는 keyless입니다. 키는 설정 파일에 저장하지 않습니다. 환경변수가 있으면
OS keyring보다 우선하며, 없으면 `credential:<provider>` 참조가 OS keyring
서비스 `paper-curation`의 비밀값을 가리킵니다. 평문·null·실패 backend는
거부되고 평문 config/file fallback은 없습니다. 키를 argv·요청 JSON·로그에 넣지
마세요. 안전한 저장 예시는 Setup Guide의 credentials 절을 참고하세요.

`--no-install`은 SKILL 설치만 건너뜁니다. setup은 PaperBanana를 클론하거나
클러스터링을 시험하거나 첫 전체 실행을 시작하지 않습니다. 전체
`run_full.py --mode curate`는 Zotero·Anthropic·Google 등 해당 워크플로의
환경변수와 설정을 준비한 뒤 별도로 실행합니다. 배포/이메일도 별도 옵션입니다.

### Zotero에서 시작하기 (Paper Curio)

1. [Paper Curio 최신 릴리스](https://github.com/jehyunlee/paper-curio/releases/latest)에서 **사용 중인 Zotero 버전에 맞는 XPI**를 받아 Zotero **Tools → Plugins**에서 설치합니다 — Zotero 10은 `paper-curio-zotero10.xpi`, Zotero 9(7·8 포함)는 `paper-curio-zotero9.xpi`. 릴리스마다 두 파일이 함께 나오며 기능은 동일합니다.
2. Zotero **Settings → Paper Curio → 출력 위치**에 위 체크아웃 경로를 넣습니다(Python 경로는 비우면 `py312`).
3. **Settings → Paper Curio → API 키**에서 선택한 리뷰 제공자의 키를 **OS 키 저장소에 저장**합니다. 관련 논문 설명은 Anthropic Sonnet 5(`claude-sonnet-5`)를 사용하므로, 리뷰에 OpenAI/Google을 골라도 Anthropic 자격증명이 필요합니다(`ANTHROPIC_API_KEY` 또는 `credential:anthropic`).
4. 논문 항목 우클릭 → **paper-curation Review 생성**을 누르면 내부 준비 상태·자격증명 검사 후 즉시 시작합니다. 비모달 진행 창은 최종 상태까지 열려 있어 Zotero에서 읽기·가져오기를 계속할 수 있습니다. 실행 중 같은 메뉴를 다시 누르면 현재 생성 중임을 보여 주고 **대기**(기본값) 또는 **처음부터 다시 시작**을 고릅니다. 다시 시작을 고르면 진행 창은 기다리는 동안 재시작 중을 표시합니다. 현재 Python 단계가 원자적 게시를 안전하게 마친 뒤 이전 작업과 예약 정리를 끝내고, 같은 논문과 아직 처리하지 않은 선택 항목을 덮어써 캐시 없이 다시 생성합니다. 중복 생성은 시작하지 않으며 이미 발생한 API 비용은 환불되지 않습니다. 요약·질의·비교 등은 우클릭 **Paper Curation 기능 모듈**에서 계획 확인 후 실행합니다.

화면별 설정 항목과 상태 메시지 해석은 **[활용 매뉴얼](docs/user-guide.md)** 을 따릅니다.

### 명령줄에서 시작하기

CLI는 [Setup Guide의 PDF 요청 예시](docs/setup-guide.md#단일-pdf-로컬-리뷰)를
`review-request.json`으로 저장한 뒤 실행합니다.

```bash
python pipeline/local_review.py --request review-request.json            # 계획만
python pipeline/local_review.py --request review-request.json --execute  # 확인 후 실행
```

`run_feature.py --request`도 **JSON 파일 경로**를 받습니다. 기능별 입력과 전송 대상은
[레지스트리에서 생성한 기능표](docs/setup-guide.md#공유-기능-레지스트리)를 확인하세요.

등록된 리뷰의 공유 연결 단계만 계획·실행하려면:

```bash
python pipeline/refresh_paper_connections.py --slug SLUG
python pipeline/refresh_paper_connections.py --slug SLUG --execute
```

기능 요청에서는 `related-papers`의
`params: {"slug":"SLUG"}`를 사용합니다. 후보 검색은 로컬이지만 설명에는 양쪽 논문의
`text.md`와 Anthropic 자격증명이 필요하며, 설명 캐시 미스 시 유료 호출이 발생합니다.

기본 리뷰는 Anthropic Sonnet 5.5이며 자동 fallback이 없습니다. OpenAI와 Google은
명시적으로 고르는 provider입니다. `local` 제공자(oMLX `Qwen3.8-Flash-Next-oQ4e-mtp`)는 요약·대화 전용이며
리뷰 대체가 아닙니다. `provider`, `credential_ref`, `budget`은 요청에서 선택할
수 있고, 예산의 알 수 없는 요율 또는 상한 초과는 실행을 막습니다. 요청 계획을
먼저 확인한 뒤에만 `--execute`를 붙이세요.

기관·서지 DB 갱신은 `bibliography-update`의 별도 로컬 단계입니다. 기본은 변경분만
ingest하며, `--changed-only --skip-zotero --offline --no-email`로 외부 동기화,
온라인 보강, 이메일 없이 실행합니다. 온라인 보강은 선택 사항입니다.

사전 준비 체크리스트, config.json 스키마, 설치 확인, 문제 해결 → **[Setup Guide](docs/setup-guide.md)**

## 💰 비용 가이드

> 정확한 실측이 아니라 **오더 오브 매그니튜드(order-of-magnitude) 가이드**입니다. 실제 비용은 논문 편수·본문 길이·연결 설명 캐시 적중률·타임라인 재생성 빈도·Insights opt-in 여부에 따라 크게 달라집니다.

단계별로 쓰이는 모델과 단가(입력/출력, 100만 토큰당):

| 단계 | 모델 | 단가 (입력 / 출력) |
|------|------|------|
| 리뷰 기본 제공자 | `claude-sonnet-5-5` | $2 / $10 |
| 인사이트 | `claude-sonnet-5` | $2 / $10 |
| 같이 보면 좋은 논문 | 후보: SPECTER2 + BM25/RRF · 설명: `claude-sonnet-5` | 후보 검색은 로컬 · 설명 캐시 미스 시 위 Sonnet 요율로 과금 |
| PDF 그림 추출·재추출 | 로컬 PyMuPDF + Pillow | **API 호출 0회 → $0** |
| 타임라인 내러티브 | `claude-opus-5` (5) | $5 / $25 |
| 타임라인 그림 (PaperBanana) | 플래너·크리틱: `gemini-3.1-pro-preview` · 이미지: `gemini-nano-banana-3` | Gemini 3.1 Pro $2 / $12 (20만 토큰 초과 입력은 $4) + Nano Banana 이미지 요율. 그림 1장당 플래너 입력 ≈ 8.8만 토큰(참조 다이어그램 10개 포함) + 크리틱 ≤3회(각 ≈ 1만) + 이미지 ≤3장. 참조 다이어그램 선택은 로컬 BM25(`lib/paperbanana.rank_references`)라 과금이 없습니다 — 2026-12-25 이전에는 PaperBanana Retriever가 장당 81만 토큰을 Gemini에 보내 장당 약 $3.3가 추가로 들었습니다 |
| 분류 | — (HDBSCAN + UMAP) | **LLM 호출 0회 → $0** |
| 검색 임베딩 | Google `gemini-embedding-001` | Google 임베딩 요금(소액) |

**편당 리뷰 대략치** — 리뷰 1편은 논문 본문 발췌 + 프롬프트를 입력, 6섹션 한국어 리뷰를 출력합니다. 대략 입력 ~15k · 출력 ~4k 토큰으로 잡으면:

- `15k × $2/1M + 4k × $10/1M ≈ $0.03 + $0.04 = ~$0.07` (2026-12 실측 8편 평균: 입력 20.4k · 출력 2.8k 토큰, $0.069)
- 관련 논문 설명 비용은 별도입니다. Sonnet 5 요율을 적용하되, 쌍당 입력은 두 논문 요약 수준(약 2k 토큰)이라 논문 쌍 수·설명 캐시 적중률에 따라 달라지며 위 편당 리뷰 추정치를 그대로 적용할 수 없습니다. 유효한 설명 캐시를 재사용하면 해당 쌍의 LLM 재호출은 없습니다.
- Data Artifacts는 같은 제공자에 별도로 요청합니다. 그림 검증은 Python에서 `extract_figures(..., validate_with_gemini=True)`로 켜고 Google 키가 있으면 Gemini에 그림과 캡션을 보낼 수 있으며 검증 비용이 추가됩니다.

**월간 리뷰·타임라인 대략치** — 주간 ~20편(월 ~80편) 사이클 기준, 관련 논문 설명 비용 제외:

- 리뷰: 80편 × ~$0.11 ≈ **$9**
- 타임라인 내러티브(변경된 카테고리만, Opus, 비정기) ≈ **$1–3**
- 타임라인 그림(카테고리당 후보 3장 × 플래너·크리틱·이미지) ≈ 카테고리당 **$1 안팎 + 이미지 요금**. 토픽 전체(카테고리 10개 + 대표 그림, 후보 33장)를 다시 그리면 그림만 수십 달러이므로 `--categories`로 바뀐 카테고리만 그립니다.
- **소계** ≈ **$10–12**. 관련 논문 설명의 캐시 미스 비용은 여기에 추가됩니다(Insights opt-in `--insights` 또는 전체 타임라인 재생성 시에도 증가).

> **각주**: 분류(HDBSCAN)는 LLM을 전혀 호출하지 않으므로 비용이 없습니다. 관련 논문은 로컬 후보 검색과 유료 LLM 설명 생성을 구분합니다. Deep Research 답변 생성은 독자 BYOK라 운영자 비용에 포함되지 않습니다.

## 기능

**경로별 기능** — 각 기능은 독립적으로 요청하며, 기능 ID는 `pipeline/features.json`의 값입니다:

| 경로 | 기능 (ID) | 설명 |
|------|-----------|------|
| Read | 열람 · `institution-export` · `extract` | 생성된 리뷰·검색·타임라인 열람(키 없음), 공개 기관표 내보내기, 로컬 PDF 텍스트·그림 추출 |
| AI | **구조화 리뷰** `review` | `local_review.py`가 PDF에서 본문과 그림을 추출하고 선택한 제공자가 한국어 리뷰 6개 섹션(Essence·Motivation·Achievement·How·Originality·Limitation & Further Study)을 작성합니다. 새로 쓰거나 다시 쓴 리뷰에는 마지막 섹션 아래 [Data Artifacts](https://app.jehyunlee.dev/dataartifact/) 분석이 들어갑니다. 평점과 총평은 생성하지 않습니다. HTML과 서지 사이드카를 만들고 Curio에서는 등록과 관련 논문 연결도 수행합니다. |
| AI | `summary` · `chat` · `comparison` | 선택한 PDF 본문만 근거로 **원문 인용이 붙은 주장**을 생성. 인용을 찾을 수 없는 답변은 거부. 요약·질의는 로컬 oMLX 모델 가능 |
| AI | **AI Chat / Citedby** | PDF와 멀티턴 대화, 인용 계보 분석 — Zotero 플러그인의 기존 기능 |
| Collection | `keyword-search` · `semantic-search` | BM25 색인·조회(키 없음) / Gemini 임베딩 hybrid 색인·조회(Google 키) |
| Collection | `metrics` · `bibliography-update` | 피인용·레퍼런스 누적, 서지 DB·기관 귀속 반영(기본 offline) |
| Collection | `audio` · `timeline-text` · `timeline-image` | 기존 리뷰의 팟캐스트형 MP3(Gemini TTS), 카테고리 내러티브, PaperBanana 타임라인 그림 — 각각 따로 |
| Collection | `zotero-sync` · `publish` · `email` | 원격 삭제 동기화(dry-run 기본), Cloudflare 배포, 기존 MP3 전달 — **모두 명시적 확인 필수** |

**전체 큐레이션(고급)** — `run_full.py --mode curate`가 아래를 순서대로 실행합니다. Curio
Review 생성은 등록된 리뷰의 관련 논문 연결만 수행하며, 나머지 전체 단계는 실행하지 않습니다:

| 기능 | 설명 |
|------|------|
| **자동 분류** | Bottom-up 토픽 모델링(SPECTER2 + HDBSCAN + UMAP)으로 카테고리 자동 생성·배정 — LLM 호출 0회 |
| **같이 보면 좋은 논문** | SPECTER2 코사인과 제목·저자 BM25 순위를 RRF(`k=60`)로 합쳐 카테고리가 없는 논문도 토픽별로 최대 5편의 이웃을 선택합니다. 토픽 병합·역방향 연결 후 표시 개수는 5편을 넘을 수 있습니다. 이 검색은 유지하며 LLM이 이웃을 고르지 않습니다. Anthropic Sonnet 5가 양쪽 논문의 요약(제목·날짜·저자·분류·리뷰 핵심·독창성 요약)을 비교해 공통 연구 질문·구체적인 방법 확장/차이를 설명하는 실질적인 한국어 이유를 작성합니다. 코사인 점수나 일반적인 임베딩 근접성 문구는 설명을 대신하지 않습니다. |
| **Deep Research** | 자연어 질의 → hybrid 검색(BM25+dense) → 독자 BYOK 제공자의 답변 + `[N]` 인용 |
| **타임라인** | 카테고리별 연구 동향 내러티브 + 다이어그램(PaperBanana) + main research timeline |
| **지식 축적** | Obsidian 연동 — 메모가 다음 질의에 반영되는 compounding knowledge |
| **논문 검색/등록** | arXiv·Semantic Scholar·OpenAlex 병렬 검색 + Zotero 자동 등록(선택) |

관련 논문 설명에는 생성 `model`과 반대 관점에서 별도로 작성한 `reverse` 이유·근거를 보존합니다.
새 설명은 원문 발췌나 정확한 인용을 요구하지 않으며, 이전에 원문 비교로 만든 설명은 원문이 바뀌지 않았다면
인용(`source_quote`·`target_quote`)과 함께 그대로 재사용됩니다. `basis: embedding`과
코사인은 검색 출처이지 의미 관계의 증거가 아닙니다. 후속 연구·반례·반박은 요약이
직접 뒷받침하고 출판 연대와 맞을 때만 방향을 명시하며, 유사도만으로 만들지 않습니다.
리뷰 핵심과 독창성 요약이 모두 없는 논문은 설명할 수 없어 해당 쌍을 건너뛰고, 공급자 오류는 일반적인 유사도 문구로 대체하지 않고 오류를 알립니다.

**전체 큐레이션 옵션** — 플래그/모드로 켤 때만:

| 옵션 | 켜는 법 | 설명 |
|------|---------|------|
| **콘텐츠 배포 (O-1)** | `--mode deploy` 또는 기능 `publish` | Cloudflare Workers + gh-pages 스텁 — [운영 매뉴얼](docs/operations.md#deploy-option-o-1). Audio 이메일은 별도 `email` 기능 |
| **Insights + 네트워크 (O-2)** | `--insights` | 크로스카테고리 인사이트 + UMAP 2D/3D 인터랙티브 네트워크 재생성 |
| **워크플로 다이어그램** | `generate_usage_diagram.py` · `generate_workflow.py` | 사용 경로·파이프라인 고양이 그림(PaperBanana, 기본 `--style cat`) · 키 없이 다시 그리려면 사용 경로 그림 `--style plain`(matplotlib) |

**전체 curate 워크플로 요구사항**: Zotero 컬렉션 + PDF와 자격증명
`ZOTERO_API_KEY`, `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`(환경변수 또는 OS 키 저장소의
`credential:<provider>`). OpenAI는 Chat/Deep Research·Citedby 주제 필터(Decision API) 등의 선택 경로용입니다.

## 파이프라인

`run_full.py` 한 줄이 아래 Core 단계를 순서대로 실행합니다 (위 그림이 전체 흐름):

1. **데이터 수집** — Zotero PDF → `text.md` + `figures/` (선택: arXiv·S2·OpenAlex 검색 후 Zotero 등록)
2. **구조화 리뷰** — Claude가 6섹션 한국어 `review.md`
3. **피인용·레퍼런스** — `citations.md`(이력 누적) + `references.md`. 기본 30일 증분, 외부 API 장애가 파이프라인을 죽이지 않는 soft step(`--skip-metrics`)
4. **토픽 모델링 + 분류** — SPECTER2 + HDBSCAN + UMAP로 카테고리 자동 생성·배정
5. **같이 보면 좋은 논문** — `topic_modeling.py` Step 6, `extract_insights.py` connections pass, 단일 논문 갱신(`refresh_paper_connections.py`) 모두 SPECTER2 코사인 + 제목·저자 BM25/RRF(`k=60`)로 후보를 정한 뒤, Anthropic Sonnet 5로 양쪽 논문 요약(제목·날짜·저자·분류·리뷰 핵심·독창성 요약) 근거의 한국어 설명을 짧은 호출로 만듭니다. 생성 모델·별도 역방향 설명을 보존하고 설명 캐시(이전 원문 비교 설명 포함)를 재사용합니다. 코퍼스 전체는 `rebuild_connections.py --recompute`로 다시 계산하며, 임베딩 캐시가 있어도 설명 캐시 미스에는 유료 LLM 호출이 필요합니다.
6. **카테고리 요약 + 타임라인 내러티브/main·category 다이어그램** & **Deep Research 검색 인덱스**(BM25 + Gemini 임베딩)
7. **토픽 인덱스** `index.html`(Deep Research·Audio Overview 내장) → **로컬 열람**(`serve_local.py`) 또는 **배포**

**브라우저 안에서**: Deep Research(키 자동 감지)와 Audio Overview(Gemini TTS → MP3)가 동작합니다.
**Option 분기**: `--insights`(크로스카테고리 인사이트 + 네트워크) · `--mode deploy`(Cloudflare + gh-pages).

### 리뷰 한 편의 그림 다시 자르기

PyMuPDF와 Pillow가 PDF의 첫 30쪽을 살펴보고, 서로 다른 그림 번호가 20개 미만이면 60쪽을 한도로 탐색을 이어갑니다. 이후 부록에서 번호가 겹치면 첫 30쪽에서 찾은 그림을 유지합니다. 축 이름·눈금·범례는 남기고 캡션·머리글·옆 단의 표기와 바깥 여백은 제외합니다. 여러 쪽에 걸친 그림은 쪽 경계에서 열린 테두리의 위치와 서식이 명확히 일치할 때만 이어 붙입니다.

`figures/`에 최대 20장을 저장하고, 본문 그림 후보 최대 5장의 번호와 캡션을 리뷰 모델에 전달합니다. 기본 그림 추출과 재추출은 로컬 Python에서 같은 규칙으로 실행되며 API 비용이 없습니다.

`001_Example`은 `docs/papers/` 아래의 전체 폴더명으로, PDF 경로는 해당 논문의 원본 절대 경로로 바꾸세요. `--figures`를 생략하면 기존 그림 전체가 대상입니다.

```bash
# 1·5·6번을 저장소 밖의 새 폴더에 미리보기로 저장
python pipeline/recrop_review.py --slug 001_Example --pdf "/absolute/paper.pdf" \
  --figures 1,5,6 --preview-dir /tmp/pc-001-preview

# 미리보기를 확인한 뒤 같은 그림에 적용
python pipeline/recrop_review.py --slug 001_Example --pdf "/absolute/paper.pdf" \
  --figures 1,5,6 --apply
```

`--apply`는 기존 PNG·WebP와 HTML 내보내기용 `_figs_inline.js`만 갱신합니다. 리뷰 본문과 원본 PDF는 그대로 둡니다. 파일명이 `.pdf`로 끝나더라도 실제 내용이 웹페이지이면 재추출을 중단합니다.

- 기본적으로 바뀔 파일을 `.cache/review-recrop/<slug>/`에 백업합니다. `--apply --no-backup`을 쓰면 별도 백업을 남기지 않습니다.
- 선택한 그림 중 추출되지 않은 번호가 있으면 기본적으로 적용을 중단합니다. `--partial`을 추가하면 해당 번호의 기존 파일을 유지하고 나머지 그림만 갱신합니다. 추출하지 못한 파일은 실행 결과의 `missing`에 표시됩니다.

## Citedby — 한 논문에서 시작하는 인용 계보 분석

DOI 또는 로컬 리뷰 논문을 기준으로 OpenAlex·Scopus·Semantic Scholar·arXiv에서
인용논문을 수집하고, 시간에 따른 연구 흐름을 자기완결 HTML 보고서로 만듭니다.

```bash
PYTHONUTF8=1 python pipeline/run_citedby.py \
  --doi 10.xxxx/xxxxx \
  --pdf-first --build-index --serve --open
```

- **인용 흐름 타임라인** — 연구 주제의 생성·소멸·분기·융합, turning-point 논문,
  주요 연구 그룹을 2–3단락의 종합 narrative와 stream별 설명으로 정리
- **PaperBanana 시각화** — 타임라인 그림과 narrative를 기본 생성
  (`--no-timeline`으로 생략)
- **PDF-first 근거 등급** — 기존 corpus 리뷰 > Zotero 보유 PDF 전문 > 초록 > 제목
- **Decision API 주제 필터** — `--topic`을 주고 `OPENAI_API_KEY`가 있으면 OpenAI
  Decision API(`gpt-6-luna`)가 논문마다 주제 관련성 확률을 매겨 0.5 이상만 남깁니다
  (`topic_probability`). 키가 없거나 호출이 실패한 배치는 LLM JSON 판정으로 처리합니다.
  `openai>=3.35` SDK가 필요합니다
- **Deep(er) Research** — BM25+dense hybrid retrieval, 답변 계획, related-paper 탐색,
  선택적 웹 검색, streaming 답변 및 `[ref:N]` 인용
- **Corpus 우선 identity 통합** — 웹 검색 결과가 corpus 논문과 DOI·arXiv·제목으로
  일치하면 외부 자료를 중복 인용하지 않고 기존 corpus reference를 사용
- **문맥별 링크** — 로컬 HTML은 corpus review HTML, PDF는 DOI·arXiv·원문 URL,
  Obsidian은 `papers/{slug}/review.md` 또는 citedby evidence note로 연결
- **독립 출력** — Citedby 보고서와 Deep(er) Research 답변 각각
  PDF·Markdown·Obsidian·Audio Overview 지원
- **로컬 서버 열람** — `--serve --open`으로 `file://` 대신
  `http://localhost:8000/...`을 열어 embedding·streaming·Audio API를 바로 사용


**CLI/에이전트 검색** — 인덱스를 재빌드하지 않는 읽기 전용 질의 경로:
```bash
# Google 없이 키워드 인덱스 구축 (기존 리뷰/논문 목록 필요)
python pipeline/build_search_index.py --topic my_topic --mode bm25
python pipeline/query_search_index.py --topic my_topic --query "과학적 발견 자동화" --mode bm25 --json

# 통합 컬렉션(_cross), API 키 없이 BM25
python pipeline/query_search_index.py --query "과학적 발견 자동화" --mode bm25

# Gemini 질의 임베딩 + BM25 RRF, 구조화 JSON 출력
python pipeline/query_search_index.py --topic humanoid --query "VLA action tokenization" --json
```
기본 컬렉션은 `_cross`이며 `hybrid`·`dense`·`bm25`를 지원합니다. Python에서는
`pipeline.api.query_search_index()`를 호출합니다. 질의는 인덱스를 변경하지 않으며,
curate/rebuild가 인덱스를 갱신하고 deploy preflight가 fingerprint freshness를 확인합니다.
구축은 `pipeline.api.build_search_index(..., mode="bm25")`입니다. 구축을 뜻하던
모호한 `pipeline.api.search_index` 호환 별칭은 제거했습니다.

`build_search_index.py --mode bm25`는 임베딩 API·NumPy·벡터 캐시 없이
`_search_index.json`만 만듭니다. 선택한 토픽의 기존 인덱스 JSON은 바뀌지만 이전
벡터 파일/캐시는 지우지 않습니다. 기본 `--mode hybrid`는 기존 Google 임베딩 경로입니다.
`--dry-run`은 두 모드 모두 파일을 바꾸지 않는 미리보기이며 가짜 벡터를 저장하지 않습니다.
BM25 인덱스를 사용하는 브라우저 답변도 `/api/embed`를 호출하지 않고 선택한 LLM만
사용합니다. 키워드 일치가 없으면 근거 없는 문서를 골라 답변하지 않습니다.
BM25 인덱스에 `dense`/`hybrid` 질의를 보내면 자동 폴백 대신 명시적으로 실패합니다.
개인 메모와 원문 보강은 로컬 전용 토픽에 한하며 공개 토픽에는 넣지 않습니다.

**오프라인 Deep Research (로컬 전용)** — 비행기처럼 인터넷이 없을 때도 검색과 답변을 이 컴퓨터에서
돌립니다. 배포 사이트는 그대로 Gemini 인덱스를 씁니다.
```bash
ollama pull qwen3-embedding:4b-q8_0              # 문서·질의 임베딩 모델 (1회)
python pipeline/build_offline_index.py --all      # 출발 전에: _cross 먼저, 이후 토픽은 캐시 적중
python pipeline/serve_local.py --topic ai4s       # http://127.0.0.1:8000/ai4s/
```
- **검색** — `_search_index.offline.json` + `_search_index_offline_emb.bin`(Ollama
  `qwen3-embedding:4b-q8_0`, 768차원). 토픽 페이지를 `127.0.0.1`/`localhost`로 열면 이 인덱스를 먼저
  읽고 `serve_local`이 질의를 같은 모델로 임베딩합니다. 오프라인 색인이 없거나 Ollama 모델을 쓸 수 없으면
  게시 인덱스(Gemini)를 씁니다. `open*.command`는 예전 코드로 떠 있는 로컬 서버를 자동으로 다시 띄웁니다.
- **답변** — Deep 패널의 **💻 local model**을 체크한 동안만 oMLX `Qwen3.8-Flash-Next-oQ4e-mtp`
  (`127.0.0.1:8001`, 컨텍스트 256K)가 Deep·Deeper Research 답변을 만듭니다. API 키가 필요 없고 웹
  검색과 재정렬은 꺼집니다. 체크하지 않으면 평소처럼 입력한 API 키의 클라우드 모델이 답합니다.
  체크박스는 oMLX가 떠 있을 때 loopback으로 연 페이지에만 보이며 배포본에는 없습니다. oMLX 키는
  `serve_local`이 `OMLX_API_KEY` 또는 키체인 `omlx-local`에서 읽어 `/api/local-llm`으로 중계합니다.
  모델은 매 호출마다 최대 16,384 토큰을 먼저 생각(thinking)한 뒤 답합니다. 생각하는 동안 상태줄에
  진행 글자 수가 보이고, 호출당 최대 몇 분이 더 걸리는 대신 외국 문자 혼입과 근거 없는 주장이 줄어듭니다.
- `_cross` 전체(약 7만 chunk)의 첫 임베딩은 수 시간 걸리므로 `tmux`에서 돌립니다. 벡터는
  `.cache/offline_embeddings.sqlite`에 배치마다 저장돼 중단해도 이어지고, 이후에는 새 chunk만
  임베딩합니다. 한 번 만든 뒤에는 리뷰를 만들 때마다 화면 갱신 단계가 해당 토픽과 `_cross`의 오프라인
  색인도 새 chunk만 임베딩해 함께 갱신합니다. 오프라인 파일은 `docs/.assetsignore`로 배포에서 빠집니다. 운영 상세 →
  [docs/operations.md](docs/operations.md)

**검색 품질 회귀 테스트** — 8개 컬렉션의 고정 40질의·고정 Gemini query vector로
`recall@5/10`, `MRR@10`, 실패 질의를 네트워크 없이 측정합니다. 인덱스 재빌드 뒤에는
해당 컬렉션과 `_cross`가 baseline보다 하락하면 배포를 중단하며, macmini에서는
`scripts/install-retrieval-eval-launchd.sh`로 매주 일요일 03:17 평가를 설치합니다.
초기 `retrieval-v2-bootstrap`은 BM25 top-1 known-item 라벨이므로 절대 품질 점수가 아니라
회귀 감지용입니다. 평가 자료·결정 기록은 `pipeline/eval/`에 있습니다.

단계별 입력·처리·출력 상세 → **[Architecture & Internals](docs/architecture.md)**

## 사용 모드

단일 오케스트레이터 `run_full.py` (3축: `--mode` / `--source` / `--images`):

```bash
# 주간 운영 — 검색 → Zotero 등록 → sync → 신규 리뷰 + timeline 보강
PYTHONUTF8=1 python pipeline/run_full.py --topic ai4s --mode curate --source web --days 7

# 로컬 업데이트 — 검색 스킵, 신규/누락 narrative·timeline 기본 보강
PYTHONUTF8=1 python pipeline/run_full.py --topic ai4s --mode curate --source zotero

# timeline 보강까지 끄고 리뷰/분류만 돌리려면
PYTHONUTF8=1 python pipeline/run_full.py --topic ai4s --mode curate --source zotero --images skip

# 분류만 / 타임라인만 / 배포만
PYTHONUTF8=1 python pipeline/run_full.py --topic ai4s --mode reclassify
PYTHONUTF8=1 python pipeline/run_full.py --topic ai4s --mode retime --images all
PYTHONUTF8=1 python pipeline/run_full.py --topic humanoid --mode deploy

# 실행 계획 미리보기 / 로컬 서버
PYTHONUTF8=1 python pipeline/run_full.py --topic ai4s --mode curate --dry-run
PYTHONUTF8=1 python pipeline/serve_local.py     # localhost:8000 + /api/embed + /api/citedby-answer
```

전체 모드 표, 안전 플래그, Concurrency 튜닝, 복구 절차 → **[Operations Manual](docs/operations.md)**

## 문서

| 문서 | 내용 |
|------|------|
| **[초보자·파워유저 매뉴얼](docs/manual/index.md)** | Paper Curation + Paper Curio 간단버전·심화버전 · PaperBanana 개념도 |
| **[기능 지도](https://tech.jehyunlee.dev/paper-curation/feature-map.html)** | 기능·파이프라인을 트리로 펼쳐 보고 클릭하면 설명·기능 ID·비용·전송 대상을 보여주는 인터랙티브 HTML (`pipeline/build_feature_map.py`로 재생성) |
| **[서지 DB 스키마 지도](https://tech.jehyunlee.dev/paper-curation/bibliography-schema.html)** | 로컬 서지 SQLite DB의 테이블·열·관계를 탐색하는 인터랙티브 지도 · [English](https://tech.jehyunlee.dev/paper-curation/bibliography-schema.en.html) |
| **[활용 매뉴얼](docs/user-guide.md)** | 세 가지 경로 · 설정 위치(Zotero Settings → Paper Curio) · 리뷰/모듈 단계별 실행 · 상태 메시지 해석 · FAQ |
| **[Setup Guide](docs/setup-guide.md)** | 사전 준비 · Claude Code/수동 설치 · config.json · 설치 확인 · 문제 해결 |
| **[Operations Manual](docs/operations.md)** | 모드/안전 플래그 · Concurrency · 한국 망 우회(SPECTER2/arXiv/로컬 fallback) · 배포(O-1) · 복구 |
| **[Architecture & Internals](docs/architecture.md)** | 파이프라인 단계 상세 · 신뢰성 설계 · 내부 구조 · Karpathy LLM Wiki 비교 · 요구사항 |
| **[English README](README.en.md)** | Full English documentation |

## 발표/참고자료

이 프로젝트는 **AAiCON 2026** (국립중앙과학관, 2026.06.25–26)에서 발표되었습니다.

| 형식 | 자료 |
|------|------|
| **구두 발표** | [260625_이제현_AAiCon.pdf](docs/public/260625_이제현_AAiCon.pdf) |
| **포스터** | [260625_이제현_AAiCon_poster.pdf](docs/public/260625_이제현_AAiCon_poster.pdf) |
| **AIX 클리닉 1회** | [AIX 클리닉 1회 (KIST 존슨강당, 2026.07.16.)](docs/public/260715_AIX_clinic_paper_curation.pdf) |

---

*Built with Claude Code.* 🐱
