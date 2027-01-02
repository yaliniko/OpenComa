"""OpenComa arayüzü: tek ekranlı sohbet düzeni. Konuşma yukarıda akar, giriş kutusu altta sabit durur.

VM'den gelen hiçbir metin işaretleme (markup) olarak yorumlanmaz: hep markup=False.
İzin sorusu akışta değil, giriş kutusunun yerinde çıkar; akıştaki metin oraya yazamaz."""
import json
import os
import queue
import re
import sys
import time
from pathlib import Path

from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.theme import Theme
from textual.widgets import OptionList, Static, TextArea

import kayit
from surec import Surec, temizle

KOK = Path(__file__).resolve().parent.parent
KOMUTLAR = {
    "dosya": r"Göreve dosya ekle: /dosya C:\veri.csv (yolu yapıştırman da yeter)",
    "gecmis": "Eski görevleri göster",
    "klasor": "Son görevin klasörünü aç",
    "ekran": "VM'in ekranını izle",
    "durum": "Anahtar, servis, kurallar ve limitler",
    "kurallar": "Kuralları Not Defteri'nde düzenle",
    "anahtar": "API anahtarını kaydet",
    "kur": "VM'i kur veya güncelle",
    "derle": "Servisi derle",
    "temizle": "Ekranı ve eklenen dosyaları temizle",
    "iptal": "Süren görevi iptal et",
    "yardim": "Tuşlar ve komutlar",
    "cik": "Çık",
}
YARDIM = "\n".join([
    "Enter gönderir, Ctrl+J yeni satır açar, ↑ önceki görevi getirir.",
    "Esc iki kez: görevi iptal et. Ctrl+O: uzun çıktıları aç/kapat. PageUp/PageDown: kaydır. Ctrl+Q: çık.",
    "Her görev temiz bir sayfadır; ajan önceki görevi hatırlamaz.", "",
    *(f"/{ad:<10} {aciklama}" for ad, aciklama in KOMUTLAR.items())])
CIKIS = re.compile(r"\n*\[çıkış kodu: (-?\d+)\]")
WINDOWS_YOLU = re.compile(r'"?[A-Za-z]:[\\/][^\n]*')
EN_COK_BLOK = 400
TEMA = Theme(name="coma", primary="#a78bfa", secondary="#7dd3fc", accent="#a78bfa", warning="#fbbf24", error="#f87171",
             success="#4ade80", foreground="#d4d4d8", background="#0e0e11", surface="#18181c", panel="#222228")


def duz(metin="", kimlik: str | None = None, sinif: str = "") -> Static:
    return Static(metin, id=kimlik, classes=sinif, markup=False)


def sure(saniye: float) -> str:
    return f"{int(saniye) // 60}:{int(saniye) % 60:02d}"


class Maskot(Static):
    """Komadaki bilgisayar. Yalnızca yüzü ve z'leri duruma göre değişir."""
    YUZLER = {"uyku": "-_-", "calisiyor": "o_o", "soru": "o_?", "tamam": "^_^", "hata": "x_x"}
    ZLER = (("  z", " z"), ("", ""), ("", " z"))

    def __init__(self):
        super().__init__(markup=False, classes="maskot")
        self.hal, self.kare = "uyku", 0

    def on_mount(self):
        self.ciz()
        self.set_interval(1, self.kipirda)

    def goster(self, hal: str):
        self.hal = hal
        self.ciz()

    def kipirda(self):
        self.kare = (self.kare + 1) % len(self.ZLER)
        if self.hal == "uyku":
            self.ciz()

    def ciz(self):
        ust, orta = self.ZLER[self.kare] if self.hal == "uyku" else ("", "")
        self.update(f"   ▄▄▄▄▄▄▄{ust}\n   █ {self.YUZLER[self.hal]} █{orta}\n   ▀▀▀▀▀▀▀\n     ▀▀▀")


def maskot_hali(kod: int | None) -> str:
    return "tamam" if kod == 0 else "uyku" if kod in (None, 6, 9) else "hata"


class Blok(Vertical):
    """Akıştaki tek kayıt: görev, ajan sözü, komut ve çıktısı, uyarı veya sonuç. Tıklanınca açılır/kapanır."""

    def __init__(self, tur: str, metin: str, imge: str = "●", sinir: int = 0):
        super().__init__(classes=f"blok {tur}")
        self.metin, self.sinir = metin, sinir
        self.cikti: str | None = None
        self.acik = self.hazir = False
        self.govde, self.cikti_govde = duz(sinif="govde"), duz(sinif="govde")
        self.cikti_satiri = Horizontal(duz("└", sinif="imge"), self.cikti_govde, classes="cikti")
        self.imge = imge

    def compose(self) -> ComposeResult:
        yield Horizontal(duz(self.imge, sinif="imge"), self.govde)
        yield self.cikti_satiri

    def on_mount(self):
        self.hazir = True
        self.ciz()

    def kisalt(self, metin: str, sinir: int) -> str:
        satirlar = metin.split("\n")
        if self.acik or not sinir or (len(satirlar) <= sinir and all(len(s) <= 300 for s in satirlar)):
            return metin
        kisa = "\n".join(s if len(s) <= 300 else s[:300] + "…" for s in satirlar[:sinir])
        kalan = len(satirlar) - sinir
        return kisa + (f"\n… +{kalan} satır (Ctrl+O)" if kalan > 0 else "")

    def ciz(self):
        if self.hazir:
            self.govde.update(self.kisalt(self.metin, self.sinir))
            self.cikti_satiri.display = self.cikti is not None
            self.cikti_govde.update(self.kisalt(self.cikti or "", 4))

    def cikti_ver(self, metin: str):
        m = CIKIS.search(metin)
        if m:
            metin = metin[:m.start()] + ("" if m[1] == "0" else f"\nçıkış kodu {m[1]}") + metin[m.end():]
            self.add_class("oldu" if m[1] == "0" else "olmadi")
        self.cikti = metin.strip("\n") or "(çıktı yok)"
        self.ciz()

    def ac(self, acik: bool):
        self.acik = acik
        self.ciz()

    def on_click(self):
        if not self.screen.get_selected_text():  # metin seçerken açılıp kapanmasın
            self.ac(not self.acik)


class Istem(TextArea):
    """Giriş kutusu."""

    async def _on_key(self, olay: events.Key):
        app, tus = self.app, olay.key
        if tus == "enter":
            app.gir()
        elif tus in ("ctrl+j", "shift+enter", "ctrl+enter", "alt+enter"):
            self.insert("\n")
        elif tus in ("up", "down") and app.menu_turu:
            app.menu_gez(-1 if tus == "up" else 1)
        elif tus == "tab":
            app.menu_tamamla()
        elif tus == "up" and app.onceki and self.text in ("", app.onceki):
            self.yaz(app.onceki)
        else:
            return
        olay.stop()
        olay.prevent_default()

    async def _on_paste(self, olay: events.Paste):
        metin = olay.text.strip()
        if WINDOWS_YOLU.fullmatch(metin) and os.path.exists(metin.strip('"')):
            self.app.dosya_ekle(metin)
            olay.stop()
            olay.prevent_default()

    def yaz(self, metin: str):
        self.text = metin
        self.move_cursor(self.document.end)


class Secenek(Static):
    def __init__(self, sira: int, metin: str):
        super().__init__(markup=False, classes="secenek")
        self.sira, self.metin = sira, metin

    def on_click(self):
        self.app.panel.cevapla(self.sira)


class IzinPaneli(Vertical, can_focus=True):
    """Giriş kutusunun yerine geçen soru. Başta hiçbir seçenek seçili değildir ve klavye bir saniye sessiz
    kalmadan tuşlar sayılmaz: o sırada yazmakta olan kullanıcı yanlışlıkla izin veremez."""

    def __init__(self, no: int, site: str, her_zaman: bool, sure_sn: int):
        super().__init__()  # kimliksiz: eskisi silinirken yenisi açılabilir
        self.no, self.site = no, temizle(site)
        self.bitis = time.monotonic() + sure_sn
        self.sessiz = time.monotonic() + 1
        self.secili: int | None = None
        self.kalan = duz(kimlik="kalan")
        self.secenekler = [("bir_kez", "1", "Evet, yalnızca bir kez"), ("gorev", "2", "Evet, bu görev boyunca")]
        if her_zaman:
            self.secenekler.append(("her_zaman", "3", "Evet, her zaman (kurallara eklenir)"))
        self.secenekler.append(("reddet", "0", "Hayır (Esc)"))

    def compose(self) -> ComposeResult:
        yield duz("Ajan şu siteye bağlanmak istiyor:", sinif="baslik")
        yield duz(self.site, "site")
        for i, (_, tus, metin) in enumerate(self.secenekler):
            yield Secenek(i, f"{tus}. {metin}")
        yield self.kalan

    def on_mount(self):
        self.ciz()
        self.say()
        self.set_interval(1, self.say)
        self.focus()

    def say(self):
        self.kalan.update(
            f"↑↓ veya numara: seç · Enter: onayla · {sure(max(0, self.bitis - time.monotonic()))} içinde cevap gelmezse reddedilir")

    def ciz(self):
        for s in self.query(Secenek):
            s.set_class(s.sira == self.secili, "secili")
            s.update(("› " if s.sira == self.secili else "  ") + s.metin)

    def _on_key(self, olay: events.Key):
        tus, simdi = olay.key, time.monotonic()
        if not (olay.is_printable or tus in ("enter", "escape", "up", "down", "tab", "backspace")):
            return
        olay.stop()
        olay.prevent_default()
        if simdi < self.sessiz:
            self.sessiz = simdi + 1
            return
        n = len(self.secenekler)
        if tus == "escape":
            self.cevapla(n - 1)
        elif tus == "enter":
            if self.secili is not None:
                self.cevapla(self.secili)
        elif tus in ("down", "tab"):
            self.secili = 0 if self.secili is None else (self.secili + 1) % n
        elif tus == "up":
            self.secili = n - 1 if self.secili is None else (self.secili - 1) % n
        else:
            self.secili = next((i for i, s in enumerate(self.secenekler) if s[1] == olay.character), None)
        self.ciz()

    def cevapla(self, sira: int):
        self.app.izin_cevabi(self.no, self.secenekler[sira][0])


class OpenComa(App):
    TITLE = "OpenComa"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [Binding("ctrl+q", "quit", priority=True), Binding("ctrl+o", "ac_kapat", priority=True),
                Binding("escape", "vazgec"), Binding("pageup", "kaydir(-1)", priority=True),
                Binding("pagedown", "kaydir(1)", priority=True)]
    CSS = """
    Screen { background: $background; align: center top; }
    #sutun { width: 100%; max-width: 120; height: 100%; }
    .bos #akis { height: 45%; align: center bottom; }
    #akis { height: 1fr; padding: 1 2 0 2; scrollbar-size-vertical: 1; scrollbar-color: $panel;
            scrollbar-background: $background; }
    #karsilama { height: auto; margin-bottom: 1; align-horizontal: center; }
    .maskot { width: 13; height: 4; margin-bottom: 1; color: $primary; }  /* gövde tam ortada, z'ler sağda */
    #tanitim { width: 100%; height: auto; text-align: center; color: $text-muted; }
    .blok { height: auto; margin-bottom: 1; }
    .blok Horizontal { height: auto; }
    .imge { width: 2; color: $text-muted; }
    .govde { width: 1fr; height: auto; }
    .cikti, .cikti .imge { color: $text-muted; }
    .cikti { padding-left: 2; }
    .gorev { background: $surface; border-left: outer $primary; padding: 0 1; }
    .gorev .imge { color: $primary; }
    .komut > Horizontal > .govde { color: $secondary; }
    .oldu > Horizontal > .imge, .tamam .imge { color: $success; }
    .oldu > .cikti > .imge { color: $text-muted; }
    .olmadi > Horizontal > .imge, .hata .imge, .hata .govde { color: $error; }
    .uyari .imge, .uyari .govde { color: $warning; }
    .bilgi .govde { color: $text-muted; }
    #calisma { height: 1; margin: 0 2; color: $primary; display: none; }
    #menu { height: auto; max-height: 9; margin: 0 2; border: none; background: $surface; display: none;
            scrollbar-size-vertical: 1; }
    #kutu { height: auto; margin: 0 1; border: round $panel; padding: 0 1; }
    #kutu:focus-within { border: round $primary; }
    #isaret { width: 2; color: $primary; text-style: bold; }
    #istem { height: auto; min-height: 1; max-height: 8; border: none; padding: 0; background: $background; }
    #istem:focus { border: none; }
    #ekler { height: auto; margin: 0 2; color: $secondary; display: none; }
    #alt { height: 1; margin: 0 2; color: $text-muted; }
    #alt_sol { width: 1fr; height: 1; text-wrap: nowrap; text-overflow: ellipsis; }
    #alt_sag { width: auto; height: 1; }
    IzinPaneli { height: auto; margin: 0 1; border: round $warning; padding: 0 1; }
    IzinPaneli .baslik { text-style: bold; }
    #site { color: $warning; text-style: bold; margin: 0 0 1 2; }
    .secenek:hover { background: $panel; }
    .secili { color: $warning; text-style: bold; }
    #kalan { color: $text-muted; margin-top: 1; }
    """

    def __init__(self, kok: Path = KOK, surec_yap=Surec):
        super().__init__()
        self.kok, self.surec_yap = kok, surec_yap
        self.surec = None
        self.panel: IzinPaneli | None = None
        self.komut_blogu: Blok | None = None  # çıktısı beklenen komut
        self.bitti: dict | None = None
        self.son_klasor: Path | None = None
        self.dosyalar: list[str] = []
        self.onceki = ""
        self.menu_turu: str | None = None
        self.menu_veri: list = []
        self.asama, self.adim, self.harcama, self.basla, self.limit = "", 0, 0.0, 0.0, {}
        self.iptal_ediliyor = self.cikilacak = self.hepsi_acik = False
        self.son_basis = ("", 0.0)

    def compose(self) -> ComposeResult:
        # Geniş ekranda her şey ortadaki sütunda durur; konuşma yokken ("bos") giriş kutusu ekranın ortasındadır.
        with Vertical(id="sutun", classes="bos"):
            with VerticalScroll(id="akis", can_focus=False):
                with Vertical(id="karsilama"):
                    yield Maskot()
                    yield duz(kimlik="tanitim")
            yield duz(kimlik="calisma")
            yield duz(kimlik="ekler")
            with Horizontal(id="kutu"):
                yield duz("›", "isaret")
                yield Istem(id="istem", compact=True, highlight_cursor_line=False, placeholder="Ne yapayım?  ( / komutlar )")
            menu = OptionList(id="menu", markup=False, compact=True)
            menu.can_focus = False
            yield menu
            with Horizontal(id="alt"):
                yield duz(kimlik="alt_sol")
                yield duz("Ctrl+O aç/kapat · Ctrl+Q çık", "alt_sag")

    def on_mount(self):
        self.register_theme(TEMA)
        self.theme = "coma"
        self.istem = self.query_one(Istem)
        self.akis = self.query_one("#akis")
        self.akis.anchor()
        try:
            model = json.loads((self.kok / "servis" / "ayar.json").read_text("utf-8-sig"))["model"]
        except (OSError, ValueError, KeyError, TypeError):
            model = "model bilinmiyor"
        self.query_one("#alt_sol", Static).update(f"{temizle(model).split('/')[-1]} · ağ kartsız VM")
        self.karsila()
        self.istem.focus()
        self.set_interval(1, self.say)
        self.set_interval(0.1, self.oku)

    def on_click(self):
        (self.panel or self.istem).focus()

    # --- Akış ---

    def ekle(self, tur: str, metin, imge: str = "●", sinir: int = 0) -> Blok:
        blok = Blok(tur, temizle(metin), imge, sinir)
        blok.acik = self.hepsi_acik
        self.query_one("#sutun").remove_class("bos")
        self.akis.mount(blok)
        bloklar = self.akis.query(Blok)
        if len(bloklar) > EN_COK_BLOK:
            bloklar.first().remove()
        return blok

    def karsila(self):
        satirlar = [Content.styled("OpenComa", "bold $foreground"), Content("Komada bekliyor. Görev yaz, uyansın.")]
        for ad, aciklama, eksik in kayit.durum(self.kok):
            if eksik:
                satirlar.append(Content.styled(f"✗ {ad}: {temizle(aciklama)} → /{eksik}", "$warning"))
        self.query_one("#tanitim", Static).update(Content("\n").join(satirlar))

    def action_ac_kapat(self):
        self.hepsi_acik = not self.hepsi_acik
        for blok in self.query(Blok):
            blok.ac(self.hepsi_acik)

    def action_kaydir(self, yon: int):
        if yon < 0:
            self.akis.release_anchor()  # yeni satırlar okurken aşağı çekmesin
            self.akis.scroll_page_up(animate=False)
        else:
            self.akis.scroll_page_down(animate=False)

    # --- Giriş ve komut menüsü ---

    def on_text_area_changed(self):
        metin = self.istem.text
        if metin.startswith("/") and not re.search(r"\s", metin):
            self.menu_ac("komut", [(ad, f"/{ad:<10} {a}") for ad, a in KOMUTLAR.items() if ad.startswith(metin[1:].lower())])
        elif self.menu_turu == "komut" or metin:
            self.menu_kapat()

    def menu_ac(self, tur: str, ogeler: list[tuple]):
        if not ogeler:
            self.menu_kapat()
            return
        menu = self.query_one("#menu", OptionList)
        self.menu_turu, self.menu_veri = tur, [veri for veri, _ in ogeler]
        menu.clear_options()
        menu.add_options([Content(etiket) for _, etiket in ogeler])
        menu.highlighted = 0
        menu.display = True

    def menu_kapat(self):
        self.menu_turu = None
        self.query_one("#menu").display = False

    def menu_gez(self, yon: int):
        menu = self.query_one("#menu", OptionList)
        menu.highlighted = ((menu.highlighted or 0) + yon) % len(self.menu_veri)

    def menu_tamamla(self):
        if self.menu_turu == "komut":
            self.istem.yaz(f"/{self.menu_veri[self.query_one('#menu', OptionList).highlighted or 0]} ")

    def on_option_list_option_selected(self, olay: OptionList.OptionSelected):
        self.menu_sec(olay.option_index)

    def menu_sec(self, sira: int):
        tur, veri = self.menu_turu, self.menu_veri[sira]
        self.menu_kapat()
        if tur == "gecmis":
            self.gecmisi_goster(veri)
        elif veri == "dosya":
            self.istem.yaz("/dosya ")
        else:
            self.istem.yaz("")
            self.komut(veri)

    def gir(self):
        if self.menu_turu:
            self.menu_sec(self.query_one("#menu", OptionList).highlighted or 0)
            return
        metin = self.istem.text.strip()
        if not metin:
            return
        if metin.startswith("/"):
            ad, _, arg = metin[1:].partition(" ")
            if ad.lower() in KOMUTLAR:
                self.istem.yaz("")
                self.komut(ad.lower(), arg.strip())
            else:
                self.notify(f"Bilinmeyen komut: /{temizle(ad)[:40]}", severity="error", markup=False)
        elif self.surec:
            self.notify("Görev sürüyor. Bitince Enter'a yeniden bas.", severity="warning")
        else:
            self.baslat(metin)

    def komut(self, ad: str, arg: str = ""):
        try:
            if ad == "dosya":
                self.dosya_ekle(arg)
            elif ad == "gecmis":
                self.gecmisi_ac()
            elif ad == "klasor":
                if self.son_klasor:
                    kayit.klasoru_ac(self.son_klasor)
                else:
                    self.notify("Önce bir görev çalıştır veya /gecmis ile seç.")
            elif ad == "ekran":
                kayit.ekrani_izle()
            elif ad == "durum":
                self.durumu_goster()
            elif ad == "kurallar":
                kayit.kurallari_duzenle(self.kok)
                self.notify("Kaydettikten sonra /durum ile denetle.")
            elif ad in ("anahtar", "kur", "derle"):
                kayit.yeni_pencere(self.kok, ad)
                self.notify("Yeni pencerede açıldı.")
            elif ad == "temizle":
                self.akis.query(Blok).remove()
                self.query_one("#sutun").set_class(self.surec is None, "bos")
                if not self.surec:
                    self.query_one(Maskot).goster("uyku")
                self.komut_blogu = None
                self.dosyalar = []
                self.ekleri_goster()
                self.karsila()
            elif ad == "iptal":
                if self.surec:
                    self.iptal_et()
                else:
                    self.notify("Süren görev yok.")
            elif ad == "yardim":
                self.ekle("bilgi", YARDIM, "?")
            elif ad == "cik":
                self.action_quit_iste()
        except (OSError, AttributeError) as e:
            self.notify(str(e), severity="error", markup=False)

    def dosya_ekle(self, yol: str):
        yol = yol.strip().strip('"')
        if not yol:
            self.notify(r"Örnek: /dosya C:\veri.csv")
        elif not os.path.exists(yol):
            self.notify(f"Bulunamadı: {temizle(yol)}", severity="error", markup=False)
        else:
            yol = os.path.abspath(yol)
            if yol not in self.dosyalar:
                self.dosyalar.append(yol)
            self.ekleri_goster()

    def ekleri_goster(self):
        ekler = self.query_one("#ekler", Static)
        ekler.display = bool(self.dosyalar)
        ekler.update("Eklenen: " + ", ".join(temizle(Path(d).name or d) for d in self.dosyalar) + "  (/temizle kaldırır)")

    def durumu_goster(self):
        l = kayit.limitler(self.kok)
        satirlar = [f"{'✗' if d else '✓'} {ad}: {a}" + (f" → /{d}" if d else "") for ad, a, d in kayit.durum(self.kok)]
        self.ekle("bilgi", "\n".join(satirlar) + f"\nLimitler: {l.get('sure_dk', '?')} dk, {l.get('adim', '?')} adım, "
                  f"${l.get('harcama_usd', '?')}, çıktı {l.get('cikti_mb', '?')} MB")
        self.karsila()

    def gecmisi_ac(self):
        ogeler = []
        for k in kayit.gecmis(self.kok, 50):
            s = kayit.sonuc_oku(k)
            ogeler.append((k, f"{kayit.tarih(k.name)}  {kayit.kod_anlami(s.kod)}  {kayit.ilk_satir(k)[:80]}"))
        if ogeler:
            self.menu_ac("gecmis", ogeler)
        else:
            self.notify("Henüz görev yok.")

    def gecmisi_goster(self, klasor: Path):
        self.ekle("gorev", kayit.ilk_satir(klasor), "›")
        s = kayit.sonuc_oku(klasor)
        self.sonuc_yaz(klasor, s.kod, s.metin, f"{s.adim} adım · ${s.harcama}" if s.adim else "")

    # --- Görev ---

    def baslat(self, gorev: str):
        eksikler = [f"✗ {ad}: {a} → /{d}" for ad, a, d in kayit.durum(self.kok) if d]
        eksikler += [f"✗ Dosya bulunamadı: {d}" for d in self.dosyalar if not os.path.exists(d)]
        if eksikler:
            self.ekle("uyari", "Görev başlamadı:\n" + "\n".join(eksikler), "!")
            return
        try:
            self.surec = self.surec_yap(self.kok, gorev, list(self.dosyalar))
        except OSError as e:
            self.notify(str(e), severity="error", markup=False)
            return
        ekler = "".join(f"\n+ {Path(d).name or d}" for d in self.dosyalar)
        self.ekle("gorev", gorev + ekler, "›", sinir=12)
        self.onceki, self.dosyalar = gorev, []
        self.ekleri_goster()
        self.istem.yaz("")
        self.akis.anchor()
        self.asama, self.adim, self.harcama, self.basla = "VM uyanıyor", 0, 0.0, time.monotonic()
        self.limit = kayit.limitler(self.kok)
        self.bitti = self.komut_blogu = None
        self.iptal_ediliyor = False
        self.query_one(Maskot).goster("calisiyor")
        self.say()

    def say(self):
        if not self.is_running:  # kapanırken parçalar sökülür, zamanlayıcı bir kez daha çalışabilir
            return
        satir = self.query_one("#calisma", Static)
        satir.display = self.surec is not None
        if not self.surec:
            return
        gecen, l = time.monotonic() - self.basla, self.limit
        yuz = "o_?" if self.panel else "-_-" if int(gecen) % 5 == 4 else "o_o"
        asama = "İptal ediliyor, VM kapanıyor" if self.iptal_ediliyor else "İznini bekliyor" if self.panel else self.asama
        satir.update(f"{yuz} {asama}… {sure(gecen)}/{l.get('sure_dk', '?')} dk · adım {self.adim}/{l.get('adim', '?')} · "
                     f"${self.harcama:.4f}" + ("" if self.panel or self.iptal_ediliyor else " · Esc Esc: iptal"))

    def oku(self):
        if not self.surec or not self.is_running:
            return
        gelen = []
        while len(gelen) < 5000:
            try:
                gelen.append(self.surec.olaylar.get_nowait())
            except queue.Empty:
                break
        # Kayıt seli ekranı kilitlemesin: yalnızca son satırlar çizilir, sorular ve sonuç hep işlenir.
        yazilar = [i for i, (tur, v) in enumerate(gelen) if tur == "metin" or tur == "olay" and v["olay"] in ("gunluk", "ag")]
        atlanan = set(yazilar[:-60])
        if atlanan:
            self.ekle("bilgi", f"{len(atlanan)} satır atlandı; tamamı görev klasöründeki gunluk.txt dosyasında.", "…")
        for i, (tur, veri) in enumerate(gelen):
            if i in atlanan:
                continue
            if tur == "metin":
                if veri.strip():
                    self.ekle("bilgi", veri, " ")
            elif tur == "son":
                self.sona_er(veri)
                return
            else:
                self.olay(veri)

    def olay(self, o: dict):
        ad = o["olay"]
        if ad == "hazir":
            self.asama = "Çalışıyor"
        elif ad == "gunluk":
            self.gunluk(str(o.get("metin", "")))
        elif ad == "ag":
            parca = str(o.get("metin", "")).split(maxsplit=2)
            if len(parca) > 1 and parca[0] == "engel":
                self.ekle("uyari", f"Engellendi: {parca[1]} {parca[2] if len(parca) > 2 else ''}", "⊘")
        elif ad == "durum":
            self.adim, self.harcama = o.get("adim", 0), float(o.get("harcama", 0))
        elif ad == "izin":
            self.izin_kapat()
            self.menu_kapat()
            self.panel = IzinPaneli(o["no"], o["site"], o.get("her_zaman") is True, o.get("sure_sn", 0))
            self.query_one("#kutu").display = False
            self.query_one("#sutun").mount(self.panel, before="#kutu")
            self.query_one(Maskot).goster("soru")
            self.bell()
        elif ad == "izin_bitti":
            if self.panel and self.panel.no == o.get("no"):
                self.ekle("uyari", f"İzin · {self.panel.site}: {o.get('sonuc', '')}", "?")
                self.izin_kapat()
        elif ad == "bitti":
            self.bitti = o
        elif ad == "hata":
            self.ekle("hata", o.get("metin", ""), "✗")
        self.say()

    def gunluk(self, metin: str):
        # Servisin izin satırları ayrıca olay olarak da gelir; iki kez gösterilmez.
        if metin.startswith("? İZİN: ") or self.panel and metin.startswith(f"? {self.panel.site}: "):
            return
        if metin.startswith("$ "):
            self.komut_blogu = self.ekle("komut", metin[2:], sinir=3)
        elif self.komut_blogu:
            self.komut_blogu.cikti_ver(temizle(metin))
            self.komut_blogu = None
        elif metin.strip():
            self.ekle("ajan", metin.strip())

    def izin_cevabi(self, no: int, cevap: str):
        if self.panel and self.panel.no == no and self.surec:
            self.surec.cevapla(no, cevap)  # pencereyi servisin izin_bitti olayı kapatır

    def izin_kapat(self):
        if self.panel:
            self.panel.remove()
            self.panel = None
            self.query_one("#kutu").display = True
            self.istem.focus()
            self.query_one(Maskot).goster("calisiyor")

    def sona_er(self, kod: int):
        self.izin_kapat()
        if self.cikilacak:
            self.exit()
            return
        klasor, b = self.surec.klasor(), self.bitti or {}
        self.surec = self.komut_blogu = None
        ek = f"{self.adim} adım · ${self.harcama:.4f} · {sure(time.monotonic() - self.basla)}"
        self.sonuc_yaz(klasor, kod, str(b.get("sonuc") or ""), ek)
        self.query_one(Maskot).goster(maskot_hali(kod))
        self.say()
        self.bell()

    def sonuc_yaz(self, klasor: Path | None, kod: int | None, metin: str, ek: str):
        self.son_klasor = klasor or self.son_klasor
        if metin.strip():
            self.ekle("sonuc", metin.strip()[:100_000])
        ozet = kayit.kod_anlami(kod).capitalize() + (f" (kod {kod})" if kod else "") + (f" · {ek}" if ek else "")
        adlar = kayit.ciktilar(klasor) if klasor else []
        if adlar:
            ozet += "\nDosyalar: " + ", ".join(adlar) + "  → /klasor"
        self.ekle("tamam" if kod == 0 else "uyari" if kod in (None, 6, 9) else "hata", ozet, "✓" if kod == 0 else "✗", sinir=6)

    # --- İptal ve çıkış ---

    def iki_kez(self, is_adi: str, uyari: str) -> bool:
        """İlk basışta uyarır, üç saniye içindeki ikincisinde True döner."""
        simdi = time.monotonic()
        tamam = self.son_basis[0] == is_adi and simdi - self.son_basis[1] < 3
        self.son_basis = ("", 0.0) if tamam else (is_adi, simdi)
        if not tamam:
            self.notify(uyari, timeout=3)
        return tamam

    def iptal_et(self):
        if self.surec and not self.iptal_ediliyor:
            self.iptal_ediliyor = True
            self.surec.iptal()
            self.say()

    def action_vazgec(self):
        if self.menu_turu:
            self.menu_kapat()
        elif self.surec and not self.iptal_ediliyor and self.iki_kez("iptal", "Görevi iptal etmek için Esc'e bir daha bas."):
            self.iptal_et()

    def action_help_quit(self):
        """Ctrl+C: seçili metin varsa Textual kopyalar, yoksa buraya düşer."""
        if self.surec:
            if not self.iptal_ediliyor and self.iki_kez("iptal", "Görevi iptal etmek için Ctrl+C'ye bir daha bas."):
                self.iptal_et()
        elif self.iki_kez("cik", "Çıkmak için Ctrl+C'ye bir daha bas."):
            self.exit()

    async def action_quit(self):
        self.action_quit_iste()

    def action_quit_iste(self):
        if not self.surec:
            self.exit()
        elif self.cikilacak:
            if self.iki_kez("birak", "VM kapanıyor. Beklemeden çıkmak için bir daha bas."):
                self.exit()
        elif self.iki_kez("cik", "Görev sürüyor. İptal edip çıkmak için bir daha bas."):
            self.cikilacak = True
            self.iptal_et()


if __name__ == "__main__":
    app = OpenComa()
    app.run()
    sys.exit(app.return_code or 0)
