#!/bin/bash
# Все тесты akyl-core во временном HOME: настоящие ~/.akyl, LaunchAgents и Telegram не трогаются, в сеть ничего не уходит.
set -euo pipefail
cd "$(dirname "$0")/.."
export HOME="$(mktemp -d)"
PY=/usr/bin/python3; [ -x "$PY" ] || PY="$(command -v python3)"
"$PY" -B -m unittest discover -s tests -v
