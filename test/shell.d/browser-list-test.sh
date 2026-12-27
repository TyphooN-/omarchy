#!/bin/bash

set -euo pipefail

source "$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)/base-test.sh"

test_tmp=$(mktemp -d)
trap 'rm -rf "$test_tmp"' EXIT

mock_bin="$test_tmp/bin"
user_data="$test_tmp/user/applications"
system_data="$test_tmp/system/applications"
mkdir -p "$mock_bin" "$user_data" "$system_data"

export HOME="$test_tmp/home"
export XDG_DATA_HOME="$test_tmp/user"
export XDG_DATA_DIRS="$test_tmp/system"
export PATH="$mock_bin:$ROOT/bin:$PATH"

for command in chromium firefox vivaldi-stable floorp; do
  printf '#!/bin/bash\n' >"$mock_bin/$command"
done
chmod +x "$mock_bin"/*

browser_entry() {
  cat >"$1" <<EOF
[Desktop Entry]
Name=$2
Exec=$3 %U
MimeType=x-scheme-handler/http;x-scheme-handler/https;
EOF
}

browser_entry "$user_data/chromium.desktop" "Chromium" chromium
browser_entry "$system_data/vivaldi-stable.desktop" "Vivaldi" vivaldi-stable

# A chat app that claims both schemes but declares no WebBrowser category is
# not a browser.
browser_entry "$system_data/org.telegram.desktop" "Telegram" chromium
cat >>"$system_data/org.telegram.desktop" <<'EOF'
Categories=Utility;Development;
EOF

# Omarchy's own routing entry must never appear as a choice.
browser_entry "$system_data/omarchy-browser.desktop" "Omarchy" chromium

# A hidden alias for a browser already listed must not add a duplicate row.
browser_entry "$system_data/com.vivaldi.Vivaldi.desktop" "Hidden Vivaldi" vivaldi-stable
echo "NoDisplay=true" >>"$system_data/com.vivaldi.Vivaldi.desktop"

# A handler whose Exec is gone is not installed.
cat >"$system_data/stale.desktop" <<'EOF'
[Desktop Entry]
Name=Stale
Exec=missing-browser %U
MimeType=x-scheme-handler/http;x-scheme-handler/https;
EOF

# A broken user entry shadows a working system entry of the same id: XDG
# resolution picks the user file, so offering the system one would name a
# browser that cannot actually be set as the default.
browser_entry "$user_data/firefox.desktop" "Broken Firefox" missing-browser
browser_entry "$system_data/firefox.desktop" "Firefox" firefox

# Both visibility keys are independent; the true one wins even when false
# comes first.
browser_entry "$system_data/com.example.Shadow.desktop" "Hidden Shadow" vivaldi-stable
cat >>"$system_data/com.example.Shadow.desktop" <<'EOF'
Hidden=false
NoDisplay=true
EOF

expected=$(printf 'Chromium\tchromium.desktop\nVivaldi\tvivaldi-stable.desktop\n')
[[ $(omarchy-browser-list) == "$expected" ]] ||
  fail "browser list shows installed browsers by name and desktop id" "$(omarchy-browser-list)"

pass "browser list finds installed browsers by their real desktop ids"

# A user entry shadows a system entry of the same id, as with XDG lookups.
browser_entry "$system_data/chromium.desktop" "System Chromium" chromium
[[ $(omarchy-browser-list) == "$expected" ]] ||
  fail "browser list does not duplicate a browser found in two data dirs" "$(omarchy-browser-list)"

pass "browser list deduplicates desktop entries across data dirs"

# A desktop action cannot supply missing fields for the application.
cat >"$system_data/action.desktop" <<'EOF'
[Desktop Entry]
Name=Not a browser
Exec=chromium
[Desktop Action Browse]
MimeType=x-scheme-handler/http;x-scheme-handler/https;
EOF
browser_entry "$system_data/wrapper.desktop" "Stale wrapper" chromium
echo "TryExec=missing-browser" >>"$system_data/wrapper.desktop"
browser_entry "$system_data/hidden.desktop" "Hidden" chromium
printf 'Hidden=true\r\n' >>"$system_data/hidden.desktop"
[[ $(omarchy-browser-list) == "$expected" ]] ||
  fail "browser list ignores actions, missing TryExec and hidden entries" "$(omarchy-browser-list)"
pass "browser list checks the main desktop entry and its availability"

export XDG_CONFIG_HOME="$HOME/.config" XDG_CONFIG_DIRS="$test_tmp/etc"
mkdir -p "$XDG_CONFIG_HOME"
browser_entry "$user_data/org.floorp.Floorp.desktop" "Floorp" floorp
printf 'Type=Application\nCategories=Network;WebBrowser;\nTryExec=floorp\n' >>"$user_data/org.floorp.Floorp.desktop"
printf '[Default Applications]\nx-scheme-handler/http=org.floorp.Floorp.desktop;\n' >"$XDG_CONFIG_HOME/mimeapps.list"

# Chromium already has a built-in row. Only extra browsers need provider rows.
expected=$'Floorp\torg.floorp.Floorp.desktop\torg.floorp.Floorp.desktop\nVivaldi\tvivaldi-stable.desktop\torg.floorp.Floorp.desktop'
[[ $(omarchy-default-browser --menu) == "$expected" ]] ||
  fail "browser provider lists only extra browsers and marks the actual default" "$(omarchy-default-browser --menu)"
rm "$system_data/vivaldi-stable.desktop"
[[ $(omarchy-default-browser --menu) == "${expected%%$'\n'*}" ]] ||
  fail "browser provider drops removed browsers on the next open"
pass "extra browser rows refresh without duplicating built-in choices"
