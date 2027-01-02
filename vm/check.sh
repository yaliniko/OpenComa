# Runs in the VM: does the desktop open, does Chrome show a site through the host?
set -uo pipefail
wait_for() { local end=$((SECONDS + $1)); shift; until "$@"; do [ $SECONDS -lt $end ] || return 1; sleep 1; done; }
fail() { echo "$1"; ps -eo user,args | grep -E 'Xorg|lightdm|xfce|chrome' | grep -v grep | cut -c1-150 | tail -8; exit 1; }

wait_for 120 pgrep -u agent -x xfce4-panel >/dev/null || fail "The desktop did not open."
echo "== Desktop is open: $(DISPLAY=:0 xrandr 2>/dev/null | grep -o 'current [0-9]* x [0-9]*')"

profile=$(mktemp -d)
google-chrome --user-data-dir="$profile" --no-first-run --remote-debugging-port=9222 --start-maximized https://example.com >"$profile/log" 2>&1 &
page_open() { curl -s http://127.0.0.1:9222/json | jq -e '.[] | select(.title == "Example Domain")' >/dev/null; }
wait_for 60 page_open || { tail -3 "$profile/log"; fail "Chrome could not open the page."; }
echo "== Chrome opened the page"
sleep 3
scrot -o output/screen.png || fail "Could not take a screenshot."
kill %1; wait %1 2>/dev/null
rm -rf "$profile"
