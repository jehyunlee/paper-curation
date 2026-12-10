#!/bin/bash
# Serve docs/ at http://localhost:8000 (/api/embed Gemini proxy + 로컬 키 즉석주입) → ai4s-neurips2026 열기.
# 8000 에 서버가 떠 있어도 응답하는지, 지금 체크아웃 코드인지(/api/health code_version) 확인 — 아니면 kill 후 재기동.
SUBPATH="ai4s-neurips2026/"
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
