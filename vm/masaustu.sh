# VM'de çalışır (ajan kullanıcısı, internet host'tan). Yeniden çalıştırılabilir.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
yaz() { sudo mkdir -p "$(dirname "$1")"; sudo tee "$1" >/dev/null; }
kur() { sudo -E apt-get install -y --no-install-recommends -o Dpkg::Options::=--force-confold "$@"; }

echo "== Paket listesi ve güncellemeler"
sudo dpkg --configure -a
sudo apt-get update
sudo -E apt-get full-upgrade -y

echo "== XFCE masaüstü"
kur xserver-xorg xserver-xorg-input-libinput xfce4 xfce4-terminal xfce4-notifyd lightdm lightdm-gtk-greeter \
    dbus-user-session dbus-x11 polkitd at-spi2-core adwaita-icon-theme fonts-dejavu-core fonts-noto-core fonts-noto-cjk fonts-noto-color-emoji scrot

echo "== Araçlar"
kur ca-certificates curl git jq ripgrep unzip gnupg python3-venv python3-pip

echo "== Google Chrome"
gecici=$(mktemp -d); trap 'rm -rf "$gecici"' EXIT
curl -fsS --retry 3 https://dl.google.com/linux/linux_signing_key.pub -o "$gecici/chrome.asc"
# Google'ın yayımladığı ana anahtar; alt anahtarlar zamanla değişir, bu değişmez.
anahtarlar=$(gpg --homedir "$gecici" --show-keys --with-colons "$gecici/chrome.asc" | awk -F: '/^pub/{p=1;next} p&&/^fpr/{print $10;p=0}')
if [ "$anahtarlar" != EB4C1BFD4F042F6DDDCCEC917721F63BD38B4796 ]; then
    echo "Chrome deposunun anahtarı beklenen değil: $anahtarlar"; exit 1
fi
sudo install -D -m 644 "$gecici/chrome.asc" /etc/apt/keyrings/ajan-chrome.asc
echo 'deb [arch=amd64 signed-by=/etc/apt/keyrings/ajan-chrome.asc] https://dl.google.com/linux/chrome/deb/ stable main' | yaz /etc/apt/sources.list.d/ajan-chrome.list
printf 'repo_add_once="false"\nrepo_reenable_on_distupgrade="false"\n' | yaz /etc/default/google-chrome   # paket kendi depo kaydını eklemesin
sudo apt-get update
kur google-chrome-stable

echo "== Ayarlar"
# Adres, ajan.py'deki VEKIL ile aynı olmalı.
yaz /etc/opt/chrome/policies/managed/ajan.json <<'J'
{
  "ProxySettings": {"ProxyMode": "fixed_servers", "ProxyServer": "http://127.0.0.1:3128", "ProxyBypassList": "localhost;127.0.0.1"},
  "QuicAllowed": false,
  "DefaultBrowserSettingEnabled": false,
  "MetricsReportingEnabled": false,
  "PromotionsEnabled": false
}
J
yaz /etc/lightdm/lightdm.conf.d/50-ajan.conf <<'J'
[Seat:*]
autologin-user=ajan
autologin-user-timeout=0
user-session=xfce
J
# Ekran kararırsa canlı izleme ve ekran görüntüsü boş kalır.
yaz /etc/X11/xorg.conf.d/50-ajan.conf <<'J'
Section "ServerFlags"
    Option "BlankTime" "0"
    Option "StandbyTime" "0"
    Option "SuspendTime" "0"
    Option "OffTime" "0"
EndSection
J
printf 'XKBMODEL="pc105"\nXKBLAYOUT="tr"\nXKBVARIANT=""\nXKBOPTIONS=""\nBACKSPACE="guess"\n' | yaz /etc/default/keyboard
sudo systemctl set-default graphical.target
sudo apt-get clean
echo "== Kuruldu: $(google-chrome --version)"
