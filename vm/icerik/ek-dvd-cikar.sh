#!/bin/sh
# Bolumlemeden once calisir. Kurulum ISO'sunun isi onyuklemeyle biter; takili kalirsa
# apt-cdrom onu da paket diski sanip hata verir. Debian DVD'si (/cdrom) disindakileri cikarir.
debian=$(grep ' /cdrom ' /proc/mounts | cut -d' ' -f1)
case "$debian" in
    /dev/sr*) ;;
    *) logger -t ajan "Debian DVD'si bulunamadi: '$debian'"; exit 0 ;;
esac
for blok in /sys/block/sr*; do
    if [ "/dev/${blok##*/}" != "$debian" ]; then
        logger -t ajan "cikariliyor: $blok"
        echo 1 > "$blok/device/delete"
    fi
done
