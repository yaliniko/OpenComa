# VM'de çalışır: masaüstü açılıyor mu, Chrome siteyi host üzerinden gösteriyor mu?
set -uo pipefail
bekle() { local son=$((SECONDS + $1)); shift; until "$@"; do [ $SECONDS -lt $son ] || return 1; sleep 1; done; }
dur() { echo "$1"; ps -eo user,args | grep -E 'Xorg|lightdm|xfce|chrome' | grep -v grep | cut -c1-150 | tail -8; exit 1; }

bekle 120 pgrep -u ajan -x xfce4-panel >/dev/null || dur "Masaüstü açılmadı."
echo "== Masaüstü açık: $(DISPLAY=:0 xrandr 2>/dev/null | grep -o 'current [0-9]* x [0-9]*')"

profil=$(mktemp -d)
google-chrome --user-data-dir="$profil" --no-first-run --remote-debugging-port=9222 --start-maximized https://example.com >"$profil/kayit" 2>&1 &
baslik() { curl -s http://127.0.0.1:9222/json | jq -e '.[] | select(.title == "Example Domain")' >/dev/null; }
bekle 60 baslik || { tail -3 "$profil/kayit"; dur "Chrome sayfayı açamadı."; }
echo "== Chrome sayfayı açtı"
sleep 3
scrot -o cikti/ekran.png || dur "Ekran görüntüsü alınamadı."
kill %1; wait %1 2>/dev/null
rm -rf "$profil"
