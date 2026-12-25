#!/bin/zsh
# Run interactively on the Mac that owns the Zotero library.
set -u
cd "${0:A:h:h}" || exit 1
login_error() {
  print -u2 -- "$1"
  read -r "?Enter 키를 누르면 닫습니다. "
  exit 1
}
[[ -f .cache/auto-review/state.json ]] || login_error "Zotero 감시 초기 설정이 없습니다. README의 초기화 절차를 확인하세요."
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
review_python=""
for candidate in "${PAPER_CURATION_PY312:-}" "/opt/homebrew/Caskroom/miniconda/base/envs/py312/bin/python" \
  "$HOME/miniconda3/envs/py312/bin/python" "$HOME/miniforge3/envs/py312/bin/python" \
  "/opt/miniconda3/envs/py312/bin/python" "$(command -v python3.12 || true)"; do
  if [[ -x "$candidate" ]] && "$candidate" -I -B -c 'import sys; sys.exit(sys.version_info[:2] != (3,12))'; then
    review_python="$candidate"
    break
  fi
done
[[ -n "$review_python" ]] || login_error "Python 3.12를 찾을 수 없습니다."
command -v claude >/dev/null || login_error "Claude Code를 찾을 수 없습니다."
has_review_login() {
  "$review_python" -I -B -c 'import sys; sys.path.insert(0, "pipeline"); from lib.claude_subscription import available; sys.exit(not available())'
}
if ! has_review_login; then
  print -- "브라우저에서 Claude 개인 구독 계정으로 로그인하세요."
  # Claude Code stores the login under USER; the review, KG server and an
  # interactive `claude` must all use the same keychain entry.
  (cd "$HOME" && /usr/bin/env -i HOME="$HOME" USER="$(/usr/bin/id -un)" PATH="$PATH" LANG=en_US.UTF-8 claude auth login --claudeai) || login_error "Claude 로그인을 완료하지 못했습니다."
  has_review_login || login_error "Claude 개인 구독을 확인하지 못했습니다. 대기 중인 논문은 그대로 둡니다."
fi
print -- "구독을 확인했습니다. 이미 설정한 Zotero 감시를 다시 시작합니다."
"$review_python" -I -B scripts/auto_review_service.py restart || login_error "감시 프로세스를 다시 시작하지 못했습니다. 진행 중인 리뷰가 있으면 완료 후 다시 시도하세요."
"$review_python" -B pipeline/auto_review.py --status
print -- "자동 모드라면 대기 중인 논문부터 Sonnet 5.5로 처리합니다. API 키를 사용하지 않습니다."
read -r "?Enter 키를 누르면 닫습니다. "
