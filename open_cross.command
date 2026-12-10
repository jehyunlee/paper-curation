#!/bin/bash
# Cross-topic 통합 Deep/Deeper Research (로컬 전용) — 더블클릭 한 번에 열기.
# 전 토픽 검색 인덱스를 slug dedup 병합(빠름) → docs/_cross/ → serve_local(8000) → 브라우저.
# 8000 에 좀비·구버전 서버면 정리 후 재기동. 병합 실패해도 기존 _cross 페이지로 서빙 시도.
SUBPATH="_cross/"
cd "$(dirname "$0")" 2>/dev/null
[ -f pipeline/serve_local.py ] || cd "/Users/jehyunlee/Documents/내노트북/paper-curation" || exit 1
alive() { curl -fsS -m 5 -o /dev/null "http://localhost:8000/"; }
# 응답은 해도 예전 코드로 떠 있는 서버(체크박스·오프라인 검색이 안 되는)도 재기동 대상이다.
current() {
  local want have
  want=$(python3 pipeline/serve_local.py --code-version 2>/dev/null) || return 1
  have=$(curl -fsS -m 10 "http://localhost:8000/api/health" 2>/dev/null \
    | python3 -c 'import json,sys; print(json.load(sys.stdin).get("code_version",""))' 2>/dev/null)
  [ -n "$want" ] && [ "$want" = "$have" ]
}

# 최신 상태로 통합 인덱스 재생성 (모든 토픽 slug dedup 병합; 실패해도 계속 진행).
echo "통합 Deep Research 인덱스 병합 중... (모든 토픽 — 수 초 소요)"
python3 pipeline/build_cross_index.py || echo "경고: 병합 실패 — 기존 _cross 페이지로 서빙합니다."
# 병합이 _search_index.json 을 다시 쓰므로 오프라인 통합 색인도 따라 갱신한다 (새 chunk 만, 오프라인 색인을 쓰는 컴퓨터만).
python3 pipeline/build_offline_index.py --refresh --topic _cross \
  || echo "경고: 오프라인 통합 색인 갱신 실패 — Ollama 가 꺼져 있으면 게시 색인(Gemini)으로 검색합니다."

if lsof -nP -iTCP:8000 -sTCP:LISTEN >/dev/null 2>&1 && ! current; then
  echo "포트 8000 서버가 응답이 없거나 예전 코드로 떠 있음 — 정리 후 재기동합니다."
  lsof -nP -tiTCP:8000 -sTCP:LISTEN | xargs kill 2>/dev/null
  for i in $(seq 1 10); do lsof -nP -iTCP:8000 -sTCP:LISTEN >/dev/null 2>&1 || break; sleep 0.3; done
  lsof -nP -tiTCP:8000 -sTCP:LISTEN | xargs kill -9 2>/dev/null
  sleep 1
fi
if ! lsof -nP -iTCP:8000 -sTCP:LISTEN >/dev/null 2>&1; then
  python3 pipeline/serve_local.py --port 8000 &
  SERVER_PID=$!
  for i in $(seq 1 20); do alive && break; sleep 0.5; done
fi
open "http://localhost:8000/${SUBPATH}"
if [ -n "${SERVER_PID:-}" ]; then wait "$SERVER_PID"; fi
