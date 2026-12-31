#!/bin/zsh
# The LaunchAgent opens this file without arguments once per GUI login.
set -eu
cd "${0:A:h:h}"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
for candidate in "${PAPER_CURATION_PY312:-}" "/opt/homebrew/Caskroom/miniconda/base/envs/py312/bin/python" \
  "$HOME/miniconda3/envs/py312/bin/python" "$HOME/miniforge3/envs/py312/bin/python" \
  "/opt/miniconda3/envs/py312/bin/python" "$(command -v python3.12 || true)"; do
  if [[ -x "$candidate" ]] && "$candidate" -I -B -c 'import sys; sys.exit(sys.version_info[:2] != (3,12))'; then
    exec "$candidate" -I -B scripts/login_services.py "${1:-start}"
  fi
done
print -u2 -- "Python 3.12를 찾을 수 없습니다."
exit 1
