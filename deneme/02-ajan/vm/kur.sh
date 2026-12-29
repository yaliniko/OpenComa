#!/bin/sh
# Debian kurulumunun sonunda, kurulum ortaminda calisir. Yeni sistem /target altindadir.
set -e
install_dir=/target/opt/ajan
mkdir -p "$install_dir"
cp /ajan/baslat.py "$install_dir/baslat.py"
cp /ajan/ajan-baslat.service /target/etc/systemd/system/ajan-baslat.service

echo hv_sock > /target/etc/modules-load.d/ajan.conf
echo ajan-vm > /target/etc/hostname
printf '127.0.0.1\tlocalhost\n127.0.1.1\tajan-vm\n' > /target/etc/hosts

# Parola yok: ekrandan otomatik giris, parolasiz sudo. VM zaten guvenilmez sayilir.
echo 'ajan ALL=(ALL) NOPASSWD: ALL' > /target/etc/sudoers.d/ajan
chmod 440 /target/etc/sudoers.d/ajan
mkdir -p /target/etc/systemd/system/getty@tty1.service.d
cat > /target/etc/systemd/system/getty@tty1.service.d/otomatik.conf <<'EOF'
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin ajan --noclear %I $TERM
EOF

in-target systemctl enable ajan-baslat.service
