#!/bin/bash

set -euo pipefail
source "$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)/base-test.sh"

if command -v bwrap >/dev/null && [[ -x /usr/bin/qs ]] && /usr/bin/python3 -c 'import PIL' 2>/dev/null; then
  /usr/bin/python3 "$SHELL_TEST_DIR/fixtures/local-stats-qml.py"
  /usr/bin/python3 "$SHELL_TEST_DIR/fixtures/local-stats-standalone.py"
else
  skip "native Local offscreen rendering requires qs, bwrap and system Python Pillow"
fi
