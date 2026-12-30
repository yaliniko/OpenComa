#!/usr/bin/env python3
"""VM içinde çalışan ajan: model döngüsü, internet yönlendirici ve dosya alışverişi.

Her görevde host'tan gelir, değişince VM'i yeniden kurmak gerekmez."""
import json
import os
import platform
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import urllib.parse

PORT = 5001
VEKIL_PORT = 3128
VEKIL = f"http://127.0.0.1:{VEKIL_PORT}"
CIKTI_SINIRI = 12000

TALIMAT = """Sen kullanıcının bilgisayarındaki yalıtılmış bir Debian 13 (XFCE masaüstü) sanal makinesinde çalışan bir ajansın.
- Görevi `terminal` aracıyla yap. Parolasız sudo kullanabilirsin.
- İnternet yalnızca HTTP vekilinden açık (http_proxy ayarlı). apt, pip, curl ve git https çalışır; ping, ssh ve ev ağı çalışmaz.
- Komut sonucunda "[host: ...]" notu varsa bağlantıyı host geri çevirmiştir. "izin gerekiyor" diyorsa önce `izin_iste` aracını çağır, izin gelince komutu yeniden çalıştır; izin gelmezse başka yol dene. "yasak" diyorsa dolanmaya çalışma.
- curl, git, jq, ripgrep, python3-venv ve Google Chrome kurulu. Başka paket gerekirse `sudo apt-get install -y paket` ile kur. pip için sanal ortam kullan.
- Kullanıcının verdiği dosyalar `girdi/` klasöründe. Kullanıcıya teslim edeceğin dosyaları `cikti/` klasörüne koy; yalnızca orası ona ulaşır.
- Etkileşimli program açma. Site izni dışında soru soramazsın, makul olanı seçip devam et.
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
        "name": "izin_iste",
        "description": "Vekilin 428 verdiği site için kullanıcıdan izin ister. Cevap dakikalar sürebilir.",
        "parameters": {"type": "object", "required": ["site"], "properties": {
            "site": {"type": "string", "description": "Yalnızca alan adı, örnek: api.site.com"}}}}},
    {"type": "function", "function": {
        "name": "bitir",
        "description": "Görevi sonlandırır.",
        "parameters": {"type": "object", "required": ["basarili", "sonuc"], "properties": {
            "basarili": {"type": "boolean"},
            "izin_gerekli": {"type": "boolean", "description": "Kullanıcı izin sorusuna cevap vermediği için iş yarım kaldıysa true"},
            "sonuc": {"type": "string", "description": "Kullanıcıya gösterilecek kısa sonuç"}}}}},
]


def baglan():
    s = socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM)
    try:
        s.connect((socket.VMADDR_CID_HOST, PORT))
    except OSError:
        s.close()
        raise
    return s


def satir_oku(f):
    satir = f.readline()
    if not satir:
        raise ConnectionError("Host mesajı reddetti.")
    return json.loads(satir)


def host(mesaj):
    with baglan() as s, s.makefile("rb") as f:
        s.sendall(json.dumps(mesaj).encode() + b"\n")
        return satir_oku(f)


def girdi_al():
    with baglan() as s, s.makefile("rb") as f:
        s.sendall(b'{"tur": "girdi"}\n')
        for d in satir_oku(f)["dosyalar"]:
            yol = os.path.join("girdi", d["ad"])
            os.makedirs(os.path.dirname(yol), exist_ok=True)
            kalan = d["boyut"]
            with open(yol, "wb") as hedef:
                while kalan:
                    parca = f.read(min(kalan, 1 << 20))
                    if not parca:
                        raise ConnectionError(f"{d['ad']} yarım geldi")
                    hedef.write(parca)
                    kalan -= len(parca)


def cikti_gonder():
    """Teslim edilemeyen dosyalar için kullanıcıya gösterilecek notu döndürür."""
    dosyalar = []
    for klasor, _, adlar in os.walk("cikti"):
        for ad in adlar:
            yol = os.path.join(klasor, ad)
            if os.path.isfile(yol) and not os.path.islink(yol):
                dosyalar.append((yol, os.path.getsize(yol)))
    if not dosyalar:
        return ""
    liste = [{"ad": os.path.relpath(y, "cikti"), "boyut": b} for y, b in dosyalar]
    with baglan() as s, s.makefile("rb") as f:
        s.sendall(json.dumps({"tur": "cikti", "dosyalar": liste}).encode() + b"\n")
        for yol, boyut in dosyalar:
            with open(yol, "rb") as kaynak:
                if boyut and s.sendfile(kaynak, count=boyut) != boyut:
                    raise OSError(f"{yol} gönderilirken değişti")
        atlanan = satir_oku(f)["atlanan"]
    return f"\n\nAdı Windows'ta geçersiz olduğu için alınmayan dosyalar: {', '.join(atlanan)}" if atlanan else ""


ENGEL = re.compile(rb"HTTP/1\.1 4\d\d [^\r]*\r\nX-OpenComa: (sor|yasak) ([\w.-]+)\r\n")
engeller = {}  # son komut sırasında host'un geri çevirdiği adlar: ad → karar


def aktar(kaynak, hedef, hosttan=False):
    try:
        while parca := kaynak.recv(65536):
            if hosttan:
                hosttan = False
                if (m := ENGEL.match(parca)) and len(engeller) < 20:
                    engeller[m[2].decode()] = m[1].decode()
            hedef.sendall(parca)
        hedef.shutdown(socket.SHUT_WR)
    except OSError:
        for s in (kaynak, hedef):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def vekil_baglantisi(istemci):
    try:
        with istemci, baglan() as h:
            h.sendall(b'{"tur": "ag"}\n')
            t = threading.Thread(target=aktar, args=(istemci, h), daemon=True)
            t.start()
            aktar(h, istemci, hosttan=True)
            t.join()
    except OSError:
        pass


def vekil_baslat():
    """127.0.0.1:3128'deki HTTP vekili; her bağlantıyı olduğu gibi host'a taşır, kararı host verir."""
    dinleyici = socket.create_server(("127.0.0.1", VEKIL_PORT), backlog=64)

    def dongu():
        while True:
            istemci, _ = dinleyici.accept()
            threading.Thread(target=vekil_baglantisi, args=(istemci,), daemon=True).start()

    threading.Thread(target=dongu, daemon=True).start()
    for ad in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
        os.environ[ad] = VEKIL
    os.environ["no_proxy"] = os.environ["NO_PROXY"] = "localhost,127.0.0.1"


def sistemi_hazirla():
    """apt kaynaklarını ve sudo altında vekil ayarını yazar. Yalnızca ajanın kendi VM'inde çalışır."""
    if socket.gethostname() != "ajan-vm":
        return
    depo = "http://deb.debian.org"
    surum = platform.freedesktop_os_release()["VERSION_CODENAME"]
    dosyalar = {
        "/etc/apt/apt.conf.d/90ajan": f'Acquire::http::Proxy "{VEKIL}";\nAcquire::https::Proxy "{VEKIL}";\n'
                                      'Acquire::http::Pipeline-Depth "0";\nAPT::Get::Assume-Yes "true";\n',
        "/etc/apt/sources.list": f"deb {depo}/debian {surum} main\ndeb {depo}/debian {surum}-updates main\n"
                                 f"deb {depo}/debian-security {surum}-security main\n",
        "/etc/sudoers.d/ajan-vekil": 'Defaults env_keep += "http_proxy https_proxy HTTP_PROXY HTTPS_PROXY no_proxy NO_PROXY"\n',
    }
    for yol, icerik in dosyalar.items():
        subprocess.run(["sudo", "tee", yol], input=icerik, text=True, stdout=subprocess.DEVNULL, check=True)
    os.environ["DEBIAN_FRONTEND"] = "noninteractive"


def gunluk(metin):
    host({"tur": "gunluk", "metin": metin})


def terminal(komut, sure_sn=60):
    sure = max(1, min(int(sure_sn), 600))
    engeller.clear()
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
    notlar = {"sor": "için kullanıcı izni gerekiyor. Bağlantı hatası değil; izin_iste aracını çağır, sonra komutu yinele",
              "yasak": "kurallarda yasak. Dolanmaya çalışma"}
    ekler = [f"\n[host: {ad} {notlar[karar]}.]" for ad, karar in list(engeller.items())]
    return f"{metin}\n[{durum}]{''.join(ekler)}"


def izin_iste(site):
    # Model bazen adresin tamamını verir.
    ad = urllib.parse.urlsplit(site if "//" in site else "//" + site).hostname
    return host({"tur": "izin", "site": ad or site})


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
                    kod = 0 if arg["basarili"] is True else 6 if arg.get("izin_gerekli") is True else 5
                    return kod, str(arg["sonuc"])
                if ad == "terminal":
                    gunluk("$ " + arg["komut"])
                    sonuc = terminal(**arg)
                    gunluk(sonuc[-1500:])
                elif ad == "izin_iste":
                    sonuc = json.dumps(izin_iste(**arg), ensure_ascii=False)
                else:
                    raise ValueError(f"bilinmeyen araç: {ad}")
            except (ValueError, TypeError, KeyError) as e:
                sonuc = f"Hatalı araç çağrısı: {e!r}"
                gunluk(sonuc)
            mesajlar.append({"role": "tool", "tool_call_id": cagri["id"], "content": sonuc})


def ana(isle):
    """isle(görev) → (kod, sonuç)"""
    gorev = sys.stdin.read()
    for klasor in ("girdi", "cikti"):  # önceki görevden kalanlar
        shutil.rmtree(klasor, ignore_errors=True)
        if os.path.exists(klasor):  # ajan sudo ile root dosyası bırakmış olabilir
            subprocess.run(["sudo", "-n", "rm", "-rf", klasor], check=True)
        os.makedirs(klasor)
    vekil_baslat()
    sistemi_hazirla()
    girdi_al()
    kod, sonuc = isle(gorev)
    try:
        sonuc += cikti_gonder()
    except (OSError, ValueError) as e:
        kod, sonuc = kod or 5, f"{sonuc}\n\nÇıktı dosyaları alınamadı: {e}"
    # 7'yi yalnızca host verir; limit dolduysa bu kodu zaten kendisi uygular.
    host({"tur": "bitti", "kod": 5 if kod == 7 else kod, "sonuc": sonuc})


if __name__ == "__main__":
    ana(calis)
