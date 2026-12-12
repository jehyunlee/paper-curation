#!/bin/zsh

set -u

# :A resolves the desktop symlink before finding the repository directory.
KG_LAUNCHER="${0:A}"
KG_REPO="${KG_LAUNCHER:h}"
KG_PORT=8888
KG_URL="http://127.0.0.1:${KG_PORT}"

kg_fail() {
  print -u2 -- "$1"
  if [[ -t 0 ]]; then
    read -r "?Enter 키를 누르면 닫습니다. "
  fi
  exit 1
}

KG_PYTHON=""
KG_CURRENT_PYTHON="$(command -v python 2>/dev/null || true)"
KG_CANDIDATES=(
  "${PAPER_CURATION_PY312:-}"
  "${CONDA_PREFIX:-}/../py312/bin/python"
  "${KG_CURRENT_PYTHON:h}/../../py312/bin/python"
  "$(command -v python3.12 2>/dev/null || true)"
  "/opt/homebrew/Caskroom/miniconda/base/envs/py312/bin/python"
  "$HOME/miniconda3/envs/py312/bin/python"
  "$HOME/miniforge3/envs/py312/bin/python"
  "/opt/miniconda3/envs/py312/bin/python"
)
for KG_CANDIDATE in "${KG_CANDIDATES[@]}"; do
  if [[ -x "$KG_CANDIDATE" ]] && "$KG_CANDIDATE" -c 'import sys; raise SystemExit(sys.version_info[:2] != (3, 12))' 2>/dev/null; then
    KG_PYTHON="$KG_CANDIDATE"
    break
  fi
done
[[ -n "$KG_PYTHON" ]] || kg_fail "Python 3.12를 찾을 수 없습니다. PAPER_CURATION_PY312에 py312 실행 파일 경로를 지정해 주세요."
[[ -f "$KG_REPO/kg/serve.py" ]] || kg_fail "KG 서버 파일을 찾을 수 없습니다: $KG_REPO/kg/serve.py"
cd "$KG_REPO" || kg_fail "paper-curation 디렉토리를 찾을 수 없습니다: $KG_REPO"

"$KG_PYTHON" "$KG_REPO/kg/serve.py" --port "$KG_PORT" --probe >/dev/null
KG_PROBE=$?
case "$KG_PROBE" in
  0)
    open "$KG_URL"
    print -- "이미 실행 중인 KG를 열었습니다: $KG_URL"
    exit 0
    ;;
  3)
    open "$KG_URL"
    print -- "기존 KG 정적 서버를 열었습니다: $KG_URL"
    print -- "로컬 논문 리뷰까지 열려면 기존 서버 창에서 Ctrl-C로 종료한 후 이 바로가기를 다시 실행하세요."
    exit 0
    ;;
  5) ;;
  *) kg_fail "8888 포트를 다른 프로그램이 사용 중입니다. 해당 프로그램을 확인한 뒤 다시 실행해 주세요. 기존 서버는 종료하지 않았습니다." ;;
esac

if [[ ! -f "$KG_REPO/kg/catalog.json" ]]; then
  print -- "그래프 화면에 필요한 데이터를 준비합니다."
  "$KG_PYTHON" "$KG_REPO/kg/build_knowledge_graph.py" --output "$KG_REPO/kg" || kg_fail "그래프 데이터를 만들지 못했습니다. 위 오류를 확인해 주세요."
  [[ -f "$KG_REPO/kg/catalog.json" ]] || kg_fail "KG catalog.json이 생성되지 않았습니다. 그래프 빌더를 확인해 주세요."
fi

print -- "Paper Curation Knowledge Graph 서버를 시작합니다."
print -- "브라우저 주소: $KG_URL"
print -- "종료하려면 이 창에서 Ctrl-C를 누르세요."
"$KG_PYTHON" "$KG_REPO/kg/serve.py" --port "$KG_PORT" &
KG_SERVER_PID=$!
trap 'kill "$KG_SERVER_PID" 2>/dev/null || true' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

KG_READY=0
for KG_ATTEMPT in {1..50}; do
  kill -0 "$KG_SERVER_PID" 2>/dev/null || kg_fail "KG 서버가 시작 도중 종료되었습니다. 위 오류를 확인해 주세요."
  if "$KG_PYTHON" "$KG_REPO/kg/serve.py" --port "$KG_PORT" --probe >/dev/null; then
    KG_READY=1
    break
  fi
  sleep 0.2
done
[[ "$KG_READY" == 1 ]] || kg_fail "KG 서버의 준비 상태를 확인하지 못했습니다."
open "$KG_URL" || print -u2 -- "브라우저에서 직접 열어 주세요: $KG_URL"
wait "$KG_SERVER_PID"
