#!/bin/sh
# Runs in the installer at the end of the Debian installation. The new system is under /target.
set -e
install_dir=/target/opt/agent
mkdir -p "$install_dir"
cp /agent/start.py "$install_dir/start.py"
cp /agent/agent-start.service /target/etc/systemd/system/agent-start.service

echo hv_sock > /target/etc/modules-load.d/agent.conf
echo agent-vm > /target/etc/hostname
printf '127.0.0.1\tlocalhost\n127.0.1.1\tagent-vm\n' > /target/etc/hosts

# No password: automatic login on the screen, passwordless sudo. The VM is considered untrusted anyway.
echo 'agent ALL=(ALL) NOPASSWD: ALL' > /target/etc/sudoers.d/agent
chmod 440 /target/etc/sudoers.d/agent
mkdir -p /target/etc/systemd/system/getty@tty1.service.d
cat > /target/etc/systemd/system/getty@tty1.service.d/autologin.conf <<'UNIT'
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin agent --noclear %I $TERM
UNIT

in-target systemctl enable agent-start.service
