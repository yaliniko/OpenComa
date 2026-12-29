#!/usr/bin/env python3
"""VM içinde çalışan ajan döngüsü. Her görevde host'tan gelir, VM'i yeniden kurmak gerekmez."""
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile

PORT = 5001
CIKTI_SINIRI = 12000

TALIMAT = """Sen kullanıcının bilgisayarındaki yalıtılmış bir Debian 12 sanal makinesinde çalışan bir ajansın.
- Görevi `terminal` aracıyla yap. Parolasız sudo kullanabilirsin.
- İnternet bağlantısı yok; paket indirmeyi veya siteye bağlanmayı deneme.
- Etkileşimli program açma. Soru soramazsın, makul olanı seçip devam et.
- Bitirmeden önce sonucu bir komutla doğrula.
- İş bitince ya da yapılamayacağı kesinleşince `bitir` aracını çağır. Doğrulamadığın bir işe başarılı deme."""

ARACLAR = [
    {"type": "function", "function": {
        "name": "terminal",
        "description": "Bash komutu çalıştırır; çıktıyı ve çıkış kodunu döndürür. Her çağrı yeni bir kabuktur.",
        "parameters": {"type": "object", "required": ["komut"], "properties": {
            "komut": {"type": "string"},
            "sure_sn": {"type": "integer", "description": "Zaman aşımı, varsayılan 60, en fazla 600"}}}}},
    {"type": "function", "function": {
        "name": "bitir",
        "description": "Görevi sonlandırır.",
        "parameters": {"type": "object", "required": ["basarili", "sonuc"], "properties": {
            "basarili": {"type": "boolean"},
            "sonuc": {"type": "string", "description": "Kullanıcıya gösterilecek kısa sonuç"}}}}},
]


def host(mesaj):
    with socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM) as s:
        s.connect((socket.VMADDR_CID_HOST, PORT))
        s.sendall(json.dumps(mesaj).encode() + b"\n")
        with s.makefile("rb") as f:
            satir = f.readline()
    if not satir:
        raise ConnectionError("Host mesajı reddetti.")
    return json.loads(satir)


def gunluk(metin):
    host({"tur": "gunluk", "metin": metin})


def terminal(komut, sure_sn=60):
    sure = max(1, min(int(sure_sn), 600))
    # Çıktı dosyaya gider: arka planda kalan bir süreç boruyu açık tutup ajanı kilitleyemez.
    with tempfile.TemporaryFile() as cikti:
        p = subprocess.Popen(["bash", "-c", komut], stdin=subprocess.DEVNULL, stdout=cikti,
                             stderr=subprocess.STDOUT, start_new_session=True)
        try:
            durum = f"çıkış kodu: {p.wait(sure)}"
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait()
            durum = f"{sure} saniyede bitmedi, durduruldu"
        boyut = cikti.seek(0, os.SEEK_END)
        cikti.seek(0)
        if boyut <= CIKTI_SINIRI:
            metin = cikti.read().decode(errors="replace")
        else:
            bas = cikti.read(CIKTI_SINIRI // 2).decode(errors="replace")
            cikti.seek(-(CIKTI_SINIRI // 2), os.SEEK_END)
            metin = f"{bas}\n... {boyut - CIKTI_SINIRI} bayt atlandı ...\n{cikti.read().decode(errors='replace')}"
    return f"{metin}\n[{durum}]"


def calis(gorev):
    """(kod, sonuç) döndürür."""
    mesajlar = [{"role": "system", "content": TALIMAT}, {"role": "user", "content": gorev}]
    aracsiz = 0
    while True:
        c = host({"tur": "model", "messages": mesajlar, "tools": ARACLAR})
        if not c["tamam"]:
            return c["kod"], c["hata"]
        icerik, cagrilar = c.get("icerik") or "", c.get("araclar") or []
        cevap = {"role": "assistant", "content": icerik}
        if cagrilar:
            cevap["tool_calls"] = cagrilar
        mesajlar.append(cevap)
        if icerik.strip():
            gunluk(icerik.strip())

        if not cagrilar:
            aracsiz += 1
            if aracsiz == 3:
                return 5, "Model araç çağırmadan durdu. Son cevabı: " + icerik
            mesajlar.append({"role": "user", "content": "Bir araç çağır. İş bittiyse `bitir` aracını kullan."})
            continue
        aracsiz = 0

        for cagri in cagrilar:
            ad = cagri["function"]["name"]
            try:
                arg = json.loads(cagri["function"]["arguments"] or "{}")
                if ad == "bitir":
                    return (0 if arg["basarili"] is True else 5), str(arg["sonuc"])
                if ad != "terminal":
                    raise ValueError(f"bilinmeyen araç: {ad}")
                gunluk("$ " + arg["komut"])
                sonuc = terminal(**arg)
                gunluk(sonuc[-1500:])
            except (ValueError, TypeError, KeyError) as e:
                sonuc = f"Hatalı araç çağrısı: {e!r}"
                gunluk(sonuc)
            mesajlar.append({"role": "tool", "tool_call_id": cagri["id"], "content": sonuc})


if __name__ == "__main__":
    kod, sonuc = calis(sys.stdin.read())
    # 7'yi yalnızca host verir; limit dolduysa bu kodu zaten kendisi uygular.
    host({"tur": "bitti", "kod": 5 if kod == 7 else kod, "sonuc": sonuc})
