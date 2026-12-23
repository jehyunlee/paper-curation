#!/bin/zsh

set -u

# :A resolves the desktop symlink before finding the repository directory.
KG_LAUNCHER="${0:A}"
KG_REPO="${KG_LAUNCHER:h}"
KG_PORT=8888
if [[ "${KG_REPO:A}" == "$HOME/paper-curation" && -d "$HOME/Documents/ai4s/ai4s knowledge graph" ]]; then
  export PAPER_KG_AI4S_URL="${PAPER_KG_AI4S_URL:-http://127.0.0.1:18765}"
fi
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
  "/opt/homebrew/Caskroom/miniforge/base/envs/py312/bin/python3"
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

# Only the desktop launcher opts into local query embeddings on machines
# already provisioned for offline search. The server validates model and data.
if [[ -r docs/_cross/_search_index.offline.json && -r docs/_cross/_search_index_offline_emb.bin ]]; then
  export KG_LOCAL_EMBED="${KG_LOCAL_EMBED:-1}"
fi

print -- "KG 생성본과 최신 논문·서지 자료를 대조합니다."
"$KG_PYTHON" "$KG_REPO/kg/build_knowledge_graph.py" --refresh || kg_fail "KG 갱신에 실패했습니다. 기존 생성본은 유지됩니다."

"$KG_PYTHON" "$KG_REPO/kg/serve.py" --port "$KG_PORT" --probe >/dev/null
KG_PROBE=$?
case "$KG_PROBE" in
  0)
    open "$KG_URL"
    print -- "이미 실행 중인 KG를 열었습니다: $KG_URL"
    exit 0
    ;;
  3)
    kg_fail "기존 KG 서버가 새 그래프 버전을 지원하지 않습니다. 기존 서버 창에서 Ctrl-C로 종료한 뒤 바로가기를 다시 실행하세요."
    ;;
  5) ;;
  *) kg_fail "8888 포트를 다른 프로그램이 사용 중입니다. 해당 프로그램을 확인한 뒤 다시 실행해 주세요. 기존 서버는 종료하지 않았습니다." ;;
esac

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
