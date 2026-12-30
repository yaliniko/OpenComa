"""Arayüzün diskten okudukları (kurallar, geçmiş görevler) ve açtığı pencereler.

API anahtarı burada okunmaz; yalnızca dosyasının olup olmadığına bakılır."""
import json
import os
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from surec import PENCERESIZ, POWERSHELL, SYSTEM32, temizle

KODLAR = {0: "bitti", 1: "başlatılamadı", 5: "başarısız", 6: "izin cevabı gelmedi", 7: "limit doldu",
          8: "VM veya ajan çöktü", 9: "iptal edildi"}
SON_SATIR = re.compile(r"Çıkış kodu: (\d+) \| (?:adım: (\d+) \| harcama: \$([\d.]+)|.*)")


def kod_anlami(kod) -> str:
    return "tamamlanmadı" if kod is None else KODLAR.get(kod, "bilinmeyen hata")


def servis_yolu(kok: Path) -> Path:
    return kok / "servis" / "target" / "release" / "servis.exe"


def kural_hatasi(kok: Path) -> str | None:
    """Kuralları görevde kullanılacak programla denetler."""
    ortam = {k: v for k, v in os.environ.items() if k != "OPENCOMA_JSON"}
    try:
        s = subprocess.run([str(servis_yolu(kok)), str(kok / "kurallar.json")], capture_output=True,
                           env=ortam, timeout=20, creationflags=PENCERESIZ)
    except (OSError, subprocess.TimeoutExpired) as e:
        return temizle(e)
    return temizle(s.stderr.decode("utf-8", "replace").strip()) or f"kod {s.returncode}" if s.returncode else None


def durum(kok: Path) -> list[tuple[str, str, str | None]]:
    """(ad, açıklama, eksiği gideren düğme) listesi; her şey tamamsa düğmeler None."""
    anahtar = (kok / "gizli" / "anahtar.txt").is_file()
    derli = servis_yolu(kok).is_file()
    hata = kural_hatasi(kok) if derli else None
    return [
        ("API anahtarı", "kayıtlı" if anahtar else "kayıtlı değil", None if anahtar else "anahtar"),
        ("Servis", "derlenmiş" if derli else "derlenmemiş", None if derli else "derle"),
        ("Kurallar", hata or ("geçerli" if derli else "servis derlenince denetlenecek"), "kurallar" if hata else None),
    ]


def kurallar_metni(kok: Path) -> str:
    try:
        return temizle((kok / "kurallar.json").read_text("utf-8-sig", "replace"))
    except OSError as e:
        return temizle(e)


def limitler(kok: Path) -> dict:
    try:
        v = json.loads(kurallar_metni(kok))["limitler"]
        return v if isinstance(v, dict) else {}
    except (ValueError, KeyError, TypeError):
        return {}


@dataclass
class Sonuc:
    metin: str
    kod: int | None = None
    adim: str | None = None
    harcama: str | None = None


def sonuc_oku(klasor: Path) -> Sonuc:
    try:
        metin = (klasor / "sonuc.txt").read_text("utf-8-sig", "replace")
    except OSError:
        return Sonuc("Sonuç dosyası yok: görev yarıda kalmış veya hâlâ sürüyor.")
    # Sonuç metni VM'den gelir; yalnızca servisin yazdığı son satıra güvenilir.
    govde, _, son = metin.rstrip("\r\n").rpartition("\n")
    m = SON_SATIR.fullmatch(son.rstrip("\r"))
    if not m:
        return Sonuc(temizle(metin))
    return Sonuc(temizle(govde).rstrip("\n"), int(m[1]), m[2], m[3])


def ilk_satir(klasor: Path) -> str:
    try:
        with open(klasor / "gorev.txt", encoding="utf-8-sig", errors="replace") as f:
            metin = temizle(f.read(500)).strip()
    except OSError:
        return ""
    return metin.split("\n")[0]


def tarih(ad: str) -> str:
    try:
        return datetime.strptime(ad, "%Y%m%d-%H%M%S").strftime("%d.%m.%Y %H:%M")
    except ValueError:
        return temizle(ad)


def gecmis(kok: Path, en_fazla: int = 100) -> list[Path]:
    """Görev klasörleri, en yeni başta."""
    klasor = kok / "gorevler"
    if not klasor.is_dir():
        return []
    return sorted((y for y in klasor.iterdir() if y.is_dir()), reverse=True)[:en_fazla]


def ciktilar(klasor: Path, en_fazla: int = 200) -> list[str]:
    cikti = klasor / "cikti"
    adlar = []
    for ust, _, dosyalar in os.walk(cikti):
        for ad in dosyalar:
            adlar.append(temizle((Path(ust) / ad).relative_to(cikti).as_posix()))
            if len(adlar) == en_fazla:
                return sorted(adlar) + ["..."]
    return sorted(adlar)


def yeni_pencere(kok: Path, hangisi: str):
    """anahtar, kur veya derle: yeni bir PowerShell penceresinde."""
    def alinti(yol):
        return "'" + str(yol).replace("'", "''") + "'"

    komut = {"anahtar": f"& {alinti(kok / 'anahtar.ps1')}",
             "kur": f"& {alinti(kok / 'vm' / 'kur.ps1')}",
             "derle": f"Set-Location -LiteralPath {alinti(kok / 'servis')}; cargo build --release"}[hangisi]
    # -Command ile: script'teki `exit` pencereyi kapatmaz, çıktı okunabilir kalır.
    subprocess.Popen([POWERSHELL, "-NoProfile", "-NoExit", "-ExecutionPolicy", "Bypass", "-Command", komut],
                     creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))


def kurallari_duzenle(kok: Path):
    subprocess.Popen([str(SYSTEM32 / "notepad.exe"), str(kok / "kurallar.json")])


def ekrani_izle():
    subprocess.Popen([str(SYSTEM32 / "vmconnect.exe"), "localhost", "opencoma"])


def klasoru_ac(klasor: Path):
    os.startfile(klasor)
