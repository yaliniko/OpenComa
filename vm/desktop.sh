# Runs in the VM (as the agent user, internet through the host). Can be run again.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
write() { sudo mkdir -p "$(dirname "$1")"; sudo tee "$1" >/dev/null; }
install_packages() { sudo -E apt-get install -y --no-install-recommends -o Dpkg::Options::=--force-confold "$@"; }

echo "== Package list and updates"
sudo dpkg --configure -a
sudo apt-get update
sudo -E apt-get full-upgrade -y

echo "== XFCE desktop"
install_packages xserver-xorg xserver-xorg-input-libinput xfce4 xfce4-terminal xfce4-notifyd lightdm lightdm-gtk-greeter \
    dbus-user-session dbus-x11 polkitd at-spi2-core adwaita-icon-theme fonts-dejavu-core fonts-noto-core fonts-noto-cjk fonts-noto-color-emoji scrot

echo "== Tools"
install_packages ca-certificates curl git jq ripgrep unzip gnupg python3-venv python3-pip

echo "== Google Chrome"
temporary=$(mktemp -d); trap 'rm -rf "$temporary"' EXIT
curl -fsS --retry 3 https://dl.google.com/linux/linux_signing_key.pub -o "$temporary/chrome.asc"
# The primary key Google publishes; its subkeys change over time, this one does not.
keys=$(gpg --homedir "$temporary" --show-keys --with-colons "$temporary/chrome.asc" | awk -F: '/^pub/{p=1;next} p&&/^fpr/{print $10;p=0}')
if [ "$keys" != EB4C1BFD4F042F6DDDCCEC917721F63BD38B4796 ]; then
    echo "The key of the Chrome repository is not the expected one: $keys"; exit 1
fi
sudo install -D -m 644 "$temporary/chrome.asc" /etc/apt/keyrings/agent-chrome.asc
echo 'deb [arch=amd64 signed-by=/etc/apt/keyrings/agent-chrome.asc] https://dl.google.com/linux/chrome/deb/ stable main' | write /etc/apt/sources.list.d/agent-chrome.list
printf 'repo_add_once="false"\nrepo_reenable_on_distupgrade="false"\n' | write /etc/default/google-chrome   # keep the package from adding its own repository entry
sudo apt-get update
install_packages google-chrome-stable

echo "== Settings"
# The address must match PROXY in agent.py.
write /etc/opt/chrome/policies/managed/agent.json <<'J'
{
  "ProxySettings": {"ProxyMode": "fixed_servers", "ProxyServer": "http://127.0.0.1:3128", "ProxyBypassList": "localhost;127.0.0.1"},
  "QuicAllowed": false,
  "DefaultBrowserSettingEnabled": false,
  "MetricsReportingEnabled": false,
  "PromotionsEnabled": false
}
J
write /etc/lightdm/lightdm.conf.d/50-agent.conf <<'J'
[Seat:*]
autologin-user=agent
autologin-user-timeout=0
user-session=xfce
J
# If the screen blanks, live viewing and screenshots stay empty.
write /etc/X11/xorg.conf.d/50-agent.conf <<'J'
Section "ServerFlags"
    Option "BlankTime" "0"
    Option "StandbyTime" "0"
    Option "SuspendTime" "0"
    Option "OffTime" "0"
EndSection
J
printf 'XKBMODEL="pc105"\nXKBLAYOUT="us"\nXKBVARIANT=""\nXKBOPTIONS=""\nBACKSPACE="guess"\n' | write /etc/default/keyboard
sudo systemctl set-default graphical.target
sudo apt-get clean
echo "== Installed: $(google-chrome --version)"
