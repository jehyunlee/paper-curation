# Paper Curation Knowledge Graph

```bash
python kg/build_knowledge_graph.py
```

생성된 그래프를 브라우저에서 보려면 다음처럼 KG 서버를 실행한 뒤
`http://localhost:8888`을 엽니다.

```bash
python kg/serve.py --port 8888
```

바탕화면의 `Paper Curation Knowledge Graph.command` 또는 저장소의
`start_knowledge_graph.command`를 더블클릭해도 실행됩니다. 서버는 이 컴퓨터의
8888 포트에서 KG 화면과 논문별 로컬 리뷰를 연결하며, 기존 8000 포트 앱과 분리됩니다.

이 그래프는 AI4S와 SciSci에 한정하지 않고 `docs/papers/_papers_index.json`의 전체 논문을 포함합니다.
화면에서 **전체 관계**, **국가·기관**, **토픽 의미구조** 중 하나를 선택합니다.
토픽 의미구조에서는 별도로 토픽을 고르며, 그 토픽의 논문·대분류·세부분류와 관련 논문만 표시합니다.
같은 논문도 토픽별로 적용된 서로 다른 분류를 따릅니다.

데이터 생성은 로컬 색인과 서지 DB를 읽기만 합니다. 서지 DB는 SQLite `mode=ro`로
열며, 출력은 `kg` 아래에만 기록됩니다. ai4s 저장소나 paper-curation 파이프라인과 DB를 수정하지 않습니다.
저자 식별은 DB의 author ID를 사용합니다. DB에 없는 저자명은 논문별로 유지하여
이름만 같은 서로 다른 사람을 합치지 않습니다. `pdf.unmarked-multi`처럼 저자와
기관의 전조합을 추정한 소스는 저자 소속 연결에서 제외합니다.

`catalog.json`은 선택 가능한 그래프 목록과 논문 수를 제공합니다. 브라우저는 선택한
`views/*.json`만 읽으며, 서버가 지원하는 경우 미리 만든 gzip 파일로 전달합니다.
각 view는 `{metadata, nodes, edges}` 구조이며, 노드 ID는 view 간 일치합니다.
관계의 `source`와 `target`은 항상 실제 노드 ID이고, 근거 출처는 `provenance`에 보관합니다.
관련 논문 근거 전문을 포함하는 전체 자료는 `graph.json`에 보관하지만 화면에서 내려받지 않습니다.
인용 관계는 이번 구현 범위에서 제외하여 `citation_edges: false`로 명시합니다.

색인이나 서지 DB가 갱신되면 위 빌드 명령을 다시 실행합니다. 표준 Python 환경은
`py312`이며 다른 Python으로 직접 실행하면 기존 환경 가드가 Python 3.12로 전환합니다.

## 심층 리서치 · 보고서

상단의 **심층 리서치 · 보고서**에서 질문과 깊이를 지정해 HWPX·Markdown 보고서를
작성합니다. 웹 검색과 Paper Banana 그림 생성은 각각 선택할 수 있습니다. 진행 상태와
실패 사유를 자동 확인하며, 창을 닫아도 AI4S 서버의 작업은 계속됩니다.

보고서 기능은 기존 AI4S 서버(`http://127.0.0.1:18765`)에 연결합니다. 같은 논문·뉴스레터·
원문·웹 자료와 `ai4s/data/report/example`의 예시 보고서,
`ai4s/data/report/writing-guide.md`의 작성 지침, 모델 설정을 사용합니다. 현재 그래프의
토픽·검색 필터는 보고서의 참고자료 범위를 제한하지 않습니다. 별도 API 키는 필요 없으며
AI4S 서버가 실행 중이어야 합니다. 연결이 끊기면 화면에 원인과 상태 새로고침 버튼이 표시됩니다.

작업과 결과 목록도 AI4S와 공유합니다. 결과 파일은 기존 AI4S 보고서 폴더에 저장됩니다.
실패 기록 삭제는 목록에서 숨기는 기존 기능이며 로그를 보존합니다. 생성 폴더의 같은 이름
HWPX를 검토·수정하고 첫 페이지 제목 아래의 ‘검토 전’ 안내를 지운 뒤 **검토 완료**를 누르면
기존 AI4S 검증 절차로 수정본을 읽고 인용 출처를 **AI4S 그래프**에 반영합니다.
이 과정이 Paper Curation KG의 정적 그래프를 재생성하지는 않습니다.

KG 화면·데이터 생성과 달리, 사용자가 시작하는 보고서 작업은 기존 AI4S 엔진의 자료 캐시와
보고서 상태를 정상 갱신합니다. 이 연결을 위해 AI4S 코드나 기존 데이터를 복사·덮어쓰지 않습니다.
서버 주소가 달라졌다면 `PAPER_KG_AI4S_URL=http://127.0.0.1:<포트>` 환경변수 또는
`python kg/serve.py --ai4s-url http://127.0.0.1:<포트>`로 지정합니다. 로컬 주소만 허용합니다.

검증:

```bash
python -m unittest kg.test_build_knowledge_graph -v
python -m unittest kg.test_server kg.test_report_bridge -v
```

`kg/test_reports_ui.cjs`는 Playwright로 보고서 UI를 검증합니다. 모든 API 요청을 테스트
응답으로 대체해 실제 보고서를 생성하거나 검토 승인하지 않습니다. 별도 `--live-readonly`
모드는 실제 목록과 다운로드만 확인하며 실제 서버의 POST는 차단합니다.

## KG 대화

오른쪽 패널의 **KG 대화** 탭(기본 탭, `#chatTab`)에서 지금 보고 있는 그래프에 질문합니다.
패널의 **대화 범위**가 현재 범위를 나타내며, **전체 관계**·**국가·기관**·**토픽**과 노드
선택을 따라갑니다. 화면 표시 상한과 보기 필터는 근거 탐색에 적용하지 않습니다. 노드를
선택하면 **노드 정보 ↗**로 같은 노드의 상세와 로컬 리뷰를 열 수 있고, 그래프 범위를
바꾸면 그 범위의 대화가 따로 시작됩니다.

답변의 각 주장은 서버가 자료 본문에서 그대로 일치하는지 확인한 뒤에만 `[G1]` 같은 인용
표시와 **참고한 근거** 목록으로 보입니다. 확인할 수 없는 인용이 섞인 답변은 표시하지 않고
그 사유를 안내합니다. 자료로 답할 수 없으면 "근거가 충분하지 않다"는 답변을 그대로
보입니다. 실패는 빨간 안내로 남고 질문 입력은 지워지지 않으며 자동 재시도는 없습니다.
**중지**로 대기를 멈출 수 있고, **새 대화**는 현재 범위의 대화만 지웁니다.
`chat-mock-verified.png`·`chat-mobile-verified.png`·`chat-error-verified.png`·
`chat-insufficient-verified.png`·`chat-provider-verified.png`·
`chat-settings-verified.png`·`chat-settings-unavailable-verified.png`·
`chat-thinking-off-verified.png`·`chat-live-verified.png`가 각각의 실제 표시입니다.

모델은 서버가 정하고, 화면은 서버가 정한 것 중에서만 고릅니다. 서버는
`GET /api/chat/config`로 provider 목록과 각각의 실행 위치(로컬·CLI·클라우드), 기본
provider, 그리고 provider마다 쓸 수 있는 최대 출력 토큰 범위와 추론 단계 사다리를
공개합니다. 입력 아래 **답변 모델** 드롭다운은 이
목록을 그대로 보여주며, 기본 provider는 **Qwen3.8 Flash Next · 로컬**입니다. 서버가 쓸 수
없다고 알린 provider는 `· 사용 불가`로 함께 보이되 선택할 수 없고, 사유는 항목에 마우스를
올리면 확인할 수 있습니다. 유료 클라우드를 고르면 헤더에 실행 위치가 `클라우드`로 바뀌고,
서버가 공개한 한도(2 USD) 이내로만 실행하며 넘으면 실행 전에 거절한다는 안내가 뜹니다.
선택은 이 탭만의 설정으로 저장되어 새로 고쳐도 유지되며, 서버는 매 요청에서 그 provider를
지금 쓸 수 있는지 다시 확인합니다.

**추론 단계**와 **최대 출력 토큰**도 화면에서 고르지만, 고를 수 있는 값은 서버가 정합니다.
`/api/chat/config`의 provider마다 공개한 사다리(`effort.options`)와 슬라이더 범위
(`min`·`max`·`step`·`default`)를 화면은 그대로만 그리므로, 고른 provider가 지원하지 않는
값은 애초에 선택할 수 없습니다. provider를 바꾸면 그 provider에 맞게 사다리·범위·기본값이
갱신되고, 돌려놓은 값은 provider별로 기억되어 새로 고치거나 다른 provider를 들렀다 와도
그대로 돌아옵니다. 출력 한도가 없는 provider(Codex CLI)에는 슬라이더 대신 **직접 설정 불가**를
보여주고 그 사유를 마우스를 올리면 설명하며, 그 항목은 요청에 담지도 않습니다(서버는 그런
key를 400으로 거절합니다). 서버는 받은 값을 자기 공개 범위와 다시 대조해 범위를 넘거나
사다리에서 벗어난 값이면 거절하므로 화면 조작으로 범위를 넘길 수 없습니다. 답변 아래 **이 답변 설정 ·
추론 높음 · 출력 8,192 토큰**은 서버가 실제로 쓴 설정을 그대로 되알려 준 것입니다.
요청 본문은 질문·대화 기록·범위·provider·추론 단계·출력 한도 여섯 항목뿐이고, 브라우저가
파일 경로·모델명·credential을 고르는 길은 없습니다. 이 기능이 유지하는 보안 경계입니다.

로컬 Qwen을 쓰려면 oMLX 서버(`http://127.0.0.1:8001`)에 `Qwen3.8-Flash-Next-oQ4e-mtp`가
실행 중이어야 합니다. 연결되면 화면에 모델명이 보입니다. 모델이 꺼져 있어도 보내기 버튼은
잠기고 그래프 탐색은 그대로 되며, **모델 연결 다시 확인**(`#chatReconnect`)으로 서버를
재시작하지 않고 상태를 다시 읽을 수 있습니다. 로컬 Qwen의 **추론 단계**는 곧 사고(on/off) 스위치입니다.
**없음**은 thinking을 꺼 모델이 바로 답하고, **낮음**(기본)·보통·높음은 사고 예산 1,024·4,096·8,192
토큰을 줍니다. 같은 질문·같은 범위에서 실측으로, 모델을 혼자 쓸 때 **없음 6~8초**·**낮음 24초**,
이 화면과 모델을 함께 쓸 때 각각 50초·101초가 걸렸습니다. 어느 쪽이든 답변의 인용이 자료 본문에서
그대로 일치해 검증되었으니, 고르는 것은 빠르기일 뿐 근거 계약은 같습니다. thinking을 끄고 받은 답변
열 번 중 한 번(화면과 모델을 함께 쓰던 중) 모델이 JSON으로 읽히지 않는 글을 반환했고, 그런 답변은
화면에 사유로 안내되며 질문은 그대로 남고 자동 재시도는 하지 않습니다. 과거에는 thinking을 끈 요청에
엄격한 JSON 문법을 함께 요구했는데, 그 문법이 사고를 억제하면서 모델이 근거를 베끼지 않고 다시
쓰게 만들어 인용이 모두 검증에 실패했습니다. 그래서 로컬 어댑터는 이제 문법을 요구하지 않고, 모델
출력은 JSON 파싱과 서버의 인용 원문 대조로만 검증합니다.
로컬 답변은 질문과 근거의 양에 따라 실측 15초~4분(모델을 함께 쓰는 상태에서는 3분 19초도
실측) 걸리며, 화면은 **15분**까지 기다린 뒤 대기를 중지하고 질문 입력은 그대로 남겨 둡니다.
(한 번 5분에서 대기를 끊은 것이 짧다는 확인을 받고 세 배로 늘렸고, 서버 한도는 그 뒤 20분으로
낮췄습니다.) 서버는 요청당 1,200초로 제한하고 동시에 두 건을 넘으면 새 요청을 바로 거절합니다.
서버는 모델 프로세스를 격리 실행해 시간을 넘기면 프로세스 그룹째 종료하고, 로컬 모델 연결은
그보다 앞선 1,170초에서 멈춥니다. 화면의 15분이 서버가 포기하기 전에 끝나도록 두 값의 순서는
`kg/test_chat.py`가 지킵니다. CLI·클라우드 provider의 자체 대기(570초)는 그대로 두었습니다. 클라우드 provider는 서버가 확인한
공식 요율로 요청 비용을 추정해 2.0 USD를 넘는 실행은 보류하며, 로컬에는 요율이 없어
과금 경로가 없습니다.

브라우저에 노출되지 않는 것: provider credential과 그 저장 위치, 모델의 추론 내용
(`reasoning_content`), 서버의 파일 경로와 실행 파일, 클라우드 요율·비용 계산, 원문 파일
전체(서버가 고른 근거 본문과 제목만 전송), 서지 DB 접속 정보. 오류 응답에도 화면에
필요한 안내 문구만 담깁니다. 대화 기록은 데이터로만 취급되어 지시로 해석되지 않습니다.

실행 중인 KG 서버를 다시 시작할 때는 먼저 pid와 로그를 확인하고 같은 포트·같은 커맨드로
되돌립니다.

```bash
cat kg/.server.pid                                    # 실행 중이라고 적힌 pid
ps -p "$(cat kg/.server.pid)" -o command=             # 정말 kg/serve.py인지 확인
tail kg/.server.log                                   # 마지막 오류부터 확인
kill "$(cat kg/.server.pid)"
nohup /opt/homebrew/Caskroom/miniconda/base/envs/py312/bin/python kg/serve.py --port 8888 \
  >> kg/.server.log 2>&1 & echo $! > kg/.server.pid
```

같은 커맨드에 `--probe`를 붙이면 아무 프로세스도 건드리지 않고 8888 상태를 출력합니다.
KG 서버면 `running`(0), KG 이전의 정적 서버면 `legacy`(3), 다른 프로그램이면 `occupied`(4),
비어 있으면 `stopped`(5)이며, 종료 코드가 같은 번호입니다. 기존 8000 앱과 18765 AI4S 보고서 서버는
이 서버와 분리되어 있으니 건드리지 않습니다. 채팅 코드를 고쳤다면 재시작해야 반영됩니다.

검증:

```bash
python -m unittest kg.test_chat kg.test_server kg.test_report_bridge kg.test_build_knowledge_graph -v
node kg/test_chat_ui.cjs
```

`kg/test_chat_ui.cjs`는 기본이 목 응답으로 채팅 UI 전 경로를 검증하고 새 보고서를 만들지
않습니다. 별도 `--live-local` 모드는 실행 중인 로컬 Qwen에 실제로 **한 번만** 요청합니다.
Playwright는 저장소에 없으므로 `NODE_PATH`가 가리키는 위치에서 찾습니다. 예:

```bash
mkdir -p /tmp/kg-playwright
(cd /tmp/kg-playwright && PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm install playwright@1.63.0)
# 마지막 줄은 저장소 루트에서 실행합니다.
KG_TEST_URL=http://127.0.0.1:8888 NODE_PATH=/tmp/kg-playwright/node_modules node kg/test_chat_ui.cjs
```

크로미움 실행 파일은 `~/Library/Caches/ms-playwright`의 캐시를 쓰며, 다른 것에 맞추려면
`KG_TEST_BROWSER`에 경로를 지정합니다. 검증 대상 서버는 `KG_TEST_URL`(기본
`http://127.0.0.1:8898`)로 고릅니다. 목 검증을 위해 같은 커맨드를 `--port 8898`로 하나 더
띄우면 되고, 확인 표시 `*-verified.png`는 테스트가 갱신하며 저장소에 커밋하지 않습니다.
같은 방식으로 `kg/test_ui.cjs`는 그래프 화면을, `kg/test_graph_model.cjs`는 그래프 데이터
모델을 검증합니다. 그래프 데이터 모델 테스트는 서버를 띄우지 않아도 돌아갑니다.
