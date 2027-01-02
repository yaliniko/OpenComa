#!/bin/sh
# Runs before partitioning. The setup ISO is not needed after booting; if it stays attached,
# apt-cdrom takes it for a package disc and fails. Ejects everything except the Debian DVD (/cdrom).
debian=$(grep ' /cdrom ' /proc/mounts | cut -d' ' -f1)
case "$debian" in
    /dev/sr*) ;;
    *) logger -t agent "Debian DVD not found: '$debian'"; exit 0 ;;
esac
for block in /sys/block/sr*; do
    if [ "/dev/${block##*/}" != "$debian" ]; then
        logger -t agent "ejecting: $block"
        echo 1 > "$block/device/delete"
    fi
done
