"""calistir.ps1'i arka planda başlatır, olaylarını okur, cevap gönderir.

Yalnızca stdout'taki {"olay": ...} satırları olaydır; onları servis kendisi yazar. Geri kalan her
satır düz kayıt metnidir ve hiçbir işlem başlatmaz. VM'in metni yalnızca bir olayın içinde gelir."""
import json
import os
import queue
import subprocess
import tempfile
import threading
import unicodedata
from pathlib import Path

# Yönetici olarak çalışırken program adı arama yolundan çözülmesin diye tam yollar.
SYSTEM32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
POWERSHELL = str(SYSTEM32 / "WindowsPowerShell" / "v1.0" / "powershell.exe")
PENCERESIZ = getattr(subprocess, "CREATE_NO_WINDOW", 0)
YON_KARAKTERLERI = {0x061C, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A)}


def temizle(metin) -> str:
    """Ekranı yönetebilecek veya metnin okunuş yönünü değiştirebilecek karakterleri atar."""
    return "".join(c for c in str(metin)
                   if c in "\n\t" or (unicodedata.category(c) != "Cc" and ord(c) not in YON_KARAKTERLERI))


def satir_coz(satir: str, stdout: bool):
    """("olay", sözlük) veya ("metin", satır)."""
    if stdout and satir.startswith("{"):
        try:
            veri = json.loads(satir)
        except (ValueError, RecursionError):
            veri = None
        if isinstance(veri, dict) and isinstance(veri.get("olay"), str):
            return "olay", veri
    return "metin", satir


class Surec:
    """Tek bir görev. `olaylar` kuyruğuna ("olay", ...), ("metin", ...) ve en son ("son", çıkış kodu) düşer."""

    def __init__(self, kok: Path, gorev: str, dosyalar: list[str]):
        self.olaylar = queue.Queue()
        self.gorevler = kok / "gorevler"
        self.onceki = self._klasorler()
        self.gorev = gorev
        # Görev metni ve yollar komut satırından geçmez.
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".json", delete=False) as f:
            json.dump({"gorev": gorev, "dosyalar": dosyalar}, f, ensure_ascii=False)
        self.istek = f.name
        try:
            self.p = subprocess.Popen(
                [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                 "-File", str(kok / "calistir.ps1"), "-IstekDosyasi", self.istek],
                cwd=kok, env={**os.environ, "OPENCOMA_JSON": "1"}, creationflags=PENCERESIZ,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError:
            os.remove(self.istek)
            raise
        self.okuyucular = [threading.Thread(target=self._oku, args=a, daemon=True)
                           for a in ((self.p.stdout, True), (self.p.stderr, False))]
        for t in self.okuyucular:
            t.start()
        threading.Thread(target=self._bekle, daemon=True).start()

    def _oku(self, akis, stdout):
        for ham in iter(akis.readline, b""):
            satir = ham.decode("utf-8", "replace").rstrip("\r\n").lstrip("\ufeff")
            self.olaylar.put(satir_coz(satir, stdout))

    def _bekle(self):
        kod = self.p.wait()
        for t in self.okuyucular:
            t.join(2)
        try:
            self.p.stdin.close()  # gönderilemeyen cevap kapanışta hata basmasın
        except OSError:
            pass
        try:
            os.remove(self.istek)
        except OSError:
            pass
        self.olaylar.put(("son", kod))

    def _klasorler(self):
        return {y for y in self.gorevler.iterdir() if y.is_dir()} if self.gorevler.is_dir() else set()

    def klasor(self) -> Path | None:
        """Bu görev için açılan klasör."""
        for y in sorted(self._klasorler() - self.onceki, reverse=True):
            try:
                metin = (y / "gorev.txt").read_text("utf-8-sig", "replace")
            except OSError:
                continue
            if metin.split() == self.gorev.split():
                return y
        return None

    def _gonder(self, mesaj):
        try:
            self.p.stdin.write(json.dumps(mesaj).encode() + b"\n")
            self.p.stdin.flush()
        except (OSError, ValueError):
            pass  # süreç bitmiş

    def cevapla(self, no: int, cevap: str):
        self._gonder({"no": no, "cevap": cevap})

    def iptal(self):
        self._gonder({"iptal": True})
