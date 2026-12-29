#!/usr/bin/env python3
"""VM açılınca host'tan görevi ve güncel ajan kodunu alır, çalıştırır. Ajan çökerse kod 8 bildirir."""
import json
import os
import socket
import subprocess
import sys
import time


def host(mesaj, sure=120):
    bitis = time.monotonic() + sure
    while True:
        try:
            with socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM) as s:
                s.settimeout(10)
                s.connect((socket.VMADDR_CID_HOST, 5001))
                s.sendall(json.dumps(mesaj).encode() + b"\n")
                with s.makefile("rb") as f:
                    return json.loads(f.readline())
        except (OSError, ValueError) as e:
            if time.monotonic() >= bitis:
                sys.exit(f"Host'a ulaşılamadı: {e}")
            time.sleep(1)


gelen = host({"tur": "gorev_al"})
klasor = os.path.expanduser("~/calisma")
os.makedirs(klasor, exist_ok=True)
p = subprocess.run([sys.executable, "-c", gelen["ajan"]], input=gelen["gorev"], text=True,
                   cwd=klasor, stderr=subprocess.PIPE, errors="replace")
if p.returncode:
    print(p.stderr, file=sys.stderr)
    host({"tur": "bitti", "kod": 8, "sonuc": "Ajan çöktü:\n" + p.stderr[-2000:]}, 10)
