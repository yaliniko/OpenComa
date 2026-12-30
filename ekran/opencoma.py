"""OpenComa arayüzü: görev ver, izle, izin sorularını cevapla.

VM'den gelen hiçbir metin işaretleme (markup) olarak yorumlanmaz: hep Text veya markup=False."""
import os
import queue
import sys
import time
from pathlib import Path

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, Footer, Input, Label, OptionList, RichLog, Static, TextArea

import kayit
from surec import Surec, temizle

KOK = Path(__file__).resolve().parent.parent
DUZELT = {"anahtar": "API anahtarını kaydet", "derle": "Servisi derle", "kurallar": "Kuralları düzenle"}


def dugme(etiket: str, kimlik: str, **kw) -> Button:
    return Button(etiket, id=kimlik, compact=True, **kw)


def duz(kimlik: str | None = None, metin="") -> Static:
    return Static(metin, id=kimlik, markup=False)


def calistir(ekran: Screen, islem, *args):
    """Dış program açar; açılamazsa uygulama kapanmaz."""
    try:
        islem(*args)
    except (OSError, AttributeError) as e:
        ekran.notify(str(e), severity="error", markup=False)


class Maskot(Static):
    """Komadaki bilgisayar. Yalnızca yüzü ve z'leri duruma göre değişir."""
    YUZLER = {"uyku": "-_-", "calisiyor": "o_o", "soru": "o_?", "tamam": "^_^", "hata": "x_x"}
    ZLER = (("  z", " z"), ("", ""), ("", " z"))

    def __init__(self, hal: str = "uyku"):
        super().__init__(markup=False, classes="maskot")
        self.hal, self.kare = hal, 0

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
        self.update(f" ▄▄▄▄▄▄▄{ust}\n █ {self.YUZLER[self.hal]} █{orta}\n ▀▀▀▀▀▀▀\n   ▀▀▀")


def maskot_hali(kod: int | None) -> str:
    return "tamam" if kod == 0 else "uyku" if kod in (None, 6, 9) else "hata"


class Onay(ModalScreen[bool]):
    AUTO_FOCUS = "#hayir"
    BINDINGS = [Binding("escape", "dismiss(False)", "Vazgeç"),
                Binding("left", "app.focus_previous", show=False), Binding("right", "app.focus_next", show=False)]

    def __init__(self, soru: str):
        super().__init__()
        self.soru = soru

    def compose(self) -> ComposeResult:
        with Vertical(classes="kutu"):
            yield duz(metin=self.soru)
            with Horizontal(classes="dugmeler"):
                yield dugme("Hayır", "hayir")
                yield dugme("Evet", "evet", variant="warning")

    def on_button_pressed(self, olay: Button.Pressed):
        self.dismiss(olay.button.id == "evet")


class IzinSorusu(ModalScreen[None]):
    # Hiçbir düğme kendiliğinden seçili değil: başka iş için basılan Enter izin veremez.
    AUTO_FOCUS = ""
    BINDINGS = [Binding("tab", "app.focus_next", "Seç"), Binding("enter", "", "Onayla", key_display="Enter"),
                Binding("0", "cevapla('reddet')", "Reddet"), Binding("ctrl+x", "gorevi_iptal", "Görevi iptal et"),
                Binding("left", "app.focus_previous", show=False), Binding("right", "app.focus_next", show=False)]

    def __init__(self, ekran: "Calisiyor", no: int, site: str, her_zaman: bool, sure_sn: int):
        super().__init__()
        self.ekran, self.no, self.site, self.her_zaman = ekran, no, site, her_zaman
        self.bitis = time.monotonic() + sure_sn

    def compose(self) -> ComposeResult:
        with Vertical(classes="kutu"):
            yield Label("İZİN: Ajan şu siteye bağlanmak istiyor")
            yield duz("site", temizle(self.site))
            yield duz("kalan")
            with Horizontal(classes="dugmeler"):
                yield dugme("Bir kez", "bir_kez")
                yield dugme("Bu görev boyunca", "gorev")
                if self.her_zaman:
                    yield dugme("Her zaman", "her_zaman")
                yield dugme("Reddet", "reddet", variant="error")
        yield Footer()

    def on_mount(self):
        self.say()
        self.set_interval(1, self.say)

    def say(self):
        kalan = max(0, round(self.bitis - time.monotonic()))
        self.query_one("#kalan", Static).update(f"Kalan süre: {kalan // 60}:{kalan % 60:02d} (dolarsa reddedilir)")

    def on_button_pressed(self, olay: Button.Pressed):
        self.action_cevapla(olay.button.id)

    def action_cevapla(self, cevap: str):
        if self.is_current:
            self.ekran.surec.cevapla(self.no, cevap)
            self.dismiss()

    def action_gorevi_iptal(self):
        self.ekran.action_iptal()


class Calisiyor(Screen):
    AUTO_FOCUS = ""
    BINDINGS = [Binding("i", "izle", "Ekranı izle"), Binding("ctrl+x", "iptal", "İptal")]

    def __init__(self, surec):
        super().__init__()
        self.surec = surec
        self.basla = time.monotonic()
        self.adim, self.harcama = 0, 0.0
        self.engeller: dict[str, None] = {}
        self.bitti: dict | None = None
        self.iptal_ediliyor = False
        self.kayit: list[str] = []  # klasör açılmadan biten görevde sonuç ekranı bunu gösterir

    def compose(self) -> ComposeResult:
        with Horizontal(classes="ust"):
            yield Maskot("calisiyor")
            with Vertical():
                yield duz("sayac")
                yield duz("engeller")
        yield RichLog(id="kayit", wrap=True, min_width=1, max_lines=5000)
        with Horizontal(classes="dugmeler"):
            yield dugme("Ekranı izle", "izle")
            yield dugme("İptal", "iptal", variant="error")
        yield Footer()

    def on_mount(self):
        self.limit = kayit.limitler(self.app.kok)
        self.say()
        self.set_interval(1, self.say)
        self.set_interval(0.1, self.oku)

    def say(self):
        gecen = int(time.monotonic() - self.basla)
        l = self.limit
        metin = (f"Süre {gecen // 60}:{gecen % 60:02d} / {l.get('sure_dk', '?')} dk   "
                 f"Adım {self.adim} / {l.get('adim', '?')}   Harcama ${self.harcama:.4f} / ${l.get('harcama_usd', '?')}")
        if self.iptal_ediliyor:
            metin += "\nİptal ediliyor, VM kapatılıyor..."
        self.query_one("#sayac", Static).update(metin)

    def yaz(self, metin):
        metin = temizle(metin)
        self.kayit = [*self.kayit[-49:], metin]
        self.query_one("#kayit", RichLog).write(Text(metin))

    def oku(self):
        # Sınır: kayıt seli arayüzü kilitlemesin.
        for _ in range(500):
            try:
                tur, veri = self.surec.olaylar.get_nowait()
            except queue.Empty:
                return
            if tur == "metin":
                self.yaz(veri)
            elif tur == "son":
                self.sona_er(veri)
                return
            else:
                self.olay(veri)

    def olay(self, o: dict):
        ad = o["olay"]
        if ad == "hazir":
            self.yaz("Servis hazır, ajan bekleniyor.")
        elif ad == "gunluk":
            self.yaz(o.get("metin", ""))
        elif ad == "ag":
            metin = temizle(o.get("metin", ""))
            self.yaz(f"! ağ: {metin}")
            parca = metin.split()
            if len(parca) > 1 and parca[0] == "engel":
                self.engeller[parca[1]] = None
                self.query_one("#engeller", Static).update("Engellenen: " + ", ".join(list(self.engeller)[-5:]))
        elif ad == "durum":
            self.adim, self.harcama = o.get("adim", 0), float(o.get("harcama", 0))
            self.say()
        elif ad == "izin":
            self.modallari_kapat()
            self.query_one(Maskot).goster("soru")
            self.app.bell()
            self.app.push_screen(IzinSorusu(self, o["no"], o["site"], o.get("her_zaman") is True, o.get("sure_sn", 0)))
        elif ad == "izin_bitti":
            if any(isinstance(e, IzinSorusu) and e.no == o.get("no") for e in self.app.screen_stack):
                self.modallari_kapat()
        elif ad == "bitti":
            self.bitti = o
        elif ad == "hata":
            self.yaz(f"HATA: {o.get('metin', '')}")

    def on_screen_resume(self):
        for maskot in self.query(Maskot):
            maskot.goster("calisiyor")

    def modallari_kapat(self):
        while isinstance(self.app.screen, ModalScreen):
            self.app.pop_screen()

    def sona_er(self, kod: int):
        self.modallari_kapat()
        if self.app.cikilacak:
            self.app.exit()
            return
        klasor = self.surec.klasor()
        yedek = None
        if not klasor or not (klasor / "sonuc.txt").is_file():
            b = self.bitti or {}
            yedek = kayit.Sonuc(temizle(b.get("sonuc") or "\n".join(self.kayit)), kod)
        self.app.surec_bitti()
        self.app.switch_screen(SonucEkrani(klasor, yedek))

    def on_button_pressed(self, olay: Button.Pressed):
        if olay.button.id == "izle":
            self.action_izle()
        else:
            self.action_iptal()

    def action_izle(self):
        calistir(self, kayit.ekrani_izle)

    def action_iptal(self):
        if self.iptal_ediliyor or isinstance(self.app.screen, Onay):
            return
        self.app.push_screen(Onay("Görev iptal edilsin mi?"), lambda evet: evet and self.iptal_et())

    def iptal_et(self):
        self.iptal_ediliyor = True
        self.surec.iptal()
        self.say()


class SonucEkrani(Screen):
    AUTO_FOCUS = "#geri"
    BINDINGS = [Binding("escape", "app.pop_screen", "Geri"), Binding("o", "ac", "Klasörü aç")]

    def __init__(self, klasor: Path | None, yedek: "kayit.Sonuc | None" = None):
        super().__init__()
        self.klasor, self.yedek = klasor, yedek

    def compose(self) -> ComposeResult:
        s = self.yedek or kayit.sonuc_oku(self.klasor)
        baslik = f"{kayit.kod_anlami(s.kod).capitalize()}" + ("" if s.kod is None else f" (çıkış kodu {s.kod})")
        if s.adim:
            baslik += f" | adım: {s.adim} | harcama: ${s.harcama}"
        with Horizontal(classes="ust"):
            yield Maskot(maskot_hali(s.kod))
            yield duz("baslik", baslik)
        with VerticalScroll(id="govde"):
            if self.klasor:
                yield duz(metin=f"Görev ({kayit.tarih(self.klasor.name)}): {kayit.ilk_satir(self.klasor)}\n")
            yield duz("sonuc", s.metin[:100_000])
            if self.klasor:
                adlar = kayit.ciktilar(self.klasor)
                yield duz("ciktilar", "\nÇıktı dosyaları:\n" + "\n".join(f"  {a}" for a in adlar)
                          if adlar else "\nÇıktı dosyası yok.")
        with Horizontal(classes="dugmeler"):
            yield dugme("Geri", "geri")
            if self.klasor:
                yield dugme("Klasörü aç", "ac")
        yield Footer()

    def on_button_pressed(self, olay: Button.Pressed):
        if olay.button.id == "geri":
            self.app.pop_screen()
        else:
            self.action_ac()

    def action_ac(self):
        if self.klasor:
            calistir(self, kayit.klasoru_ac, self.klasor)


class Ayarlar(Screen):
    AUTO_FOCUS = "#duzenle"
    BINDINGS = [Binding("escape", "app.pop_screen", "Geri"), Binding("r", "yenile", "Yeniden denetle")]

    def compose(self) -> ComposeResult:
        yield duz("durum")
        with VerticalScroll(id="govde"):
            yield duz("kurallar")
        with Horizontal(classes="dugmeler"):
            yield dugme("Kuralları düzenle", "duzenle")
            yield dugme("Yeniden denetle", "yenile")
            yield dugme("Geri", "geri")
        with Horizontal(classes="dugmeler"):
            yield dugme("API anahtarını kaydet", "anahtar")
            yield dugme("VM'i kur/güncelle", "kur")
            yield dugme("Servisi derle", "derle")
        yield Footer()

    def on_mount(self):
        self.damga = None
        self.set_interval(1, self.degisti_mi)
        self.degisti_mi()

    def degisti_mi(self):
        """Notepad'de kaydedilince kurallar kendiliğinden yeniden denetlenir."""
        try:
            damga = (self.app.kok / "kurallar.json").stat().st_mtime_ns
        except OSError:
            damga = 0
        if damga != self.damga:
            self.damga = damga
            self.action_yenile()

    def action_yenile(self):
        kok = self.app.kok
        l = kayit.limitler(kok)
        self.query_one("#durum", Static).update(
            "\n".join(f"{ad}: {aciklama}" for ad, aciklama, _ in kayit.durum(kok))
            + f"\nLimitler: {l.get('sure_dk', '?')} dk, {l.get('adim', '?')} adım, ${l.get('harcama_usd', '?')}, "
              f"çıktı {l.get('cikti_mb', '?')} MB")
        self.query_one("#kurallar", Static).update(kayit.kurallar_metni(kok))

    def on_button_pressed(self, olay: Button.Pressed):
        kimlik = olay.button.id
        if kimlik == "geri":
            self.app.pop_screen()
        elif kimlik == "yenile":
            self.action_yenile()
        elif kimlik == "duzenle":
            calistir(self, kayit.kurallari_duzenle, self.app.kok)
        else:
            calistir(self, kayit.yeni_pencere, self.app.kok, kimlik)


class AnaEkran(Screen):
    AUTO_FOCUS = "#metin"
    BINDINGS = [Binding("f5", "baslat", "Başlat"), Binding("f2", "ayarlar", "Ayarlar"),
                Binding("f3", "yenile", "Yenile"), Binding("delete", "kaldir", "Dosyayı kaldır")]

    def __init__(self):
        super().__init__()
        self.dosyalar: list[str] = []
        self.klasorler: list[Path] = []
        self.hazir = False

    def compose(self) -> ComposeResult:
        with VerticalScroll():
            with Horizontal(classes="ust"):
                yield Maskot()
                with Vertical():
                    yield Label("OpenComa", id="ad")
                    yield duz("durum")
            with Horizontal(id="duzelt", classes="dugmeler"):
                for kimlik, etiket in DUZELT.items():
                    yield dugme(etiket, kimlik, variant="warning")
            yield Label("Görev:")
            yield TextArea(id="metin")
            with Horizontal(id="ekle_satiri"):
                yield Input(placeholder="Dosya veya klasör yolu", id="yol", compact=True)
                yield dugme("Dosya ekle", "ekle")
            yield OptionList(id="dosyalar", markup=False, compact=True)
            yield dugme("Başlat (F5)", "baslat", variant="success")
            yield Label("Geçmiş görevler (Enter: aç)")
            yield OptionList(id="gecmis", markup=False, compact=True)
        yield Footer()

    def on_screen_resume(self):
        self.action_yenile()

    def action_yenile(self):
        durum = kayit.durum(self.app.kok)
        eksik = {d for _, _, d in durum if d}
        self.hazir = not eksik
        metin = "\n".join(f"{'✓' if not d else '✗'} {ad}: {aciklama}" for ad, aciklama, d in durum)
        if eksik:
            metin += "\nEksik olanı aşağıdaki düğmeyle gider, sonra F3 ile yenile."
        self.query_one("#durum", Static).update(metin)
        self.query_one("#duzelt").display = bool(eksik)
        for kimlik in DUZELT:
            self.query_one(f"#{kimlik}").display = kimlik in eksik
        self.query_one("#baslat", Button).disabled = not self.hazir
        self.dosyalari_goster()

        liste = self.query_one("#gecmis", OptionList)
        secili = liste.highlighted
        self.klasorler = kayit.gecmis(self.app.kok)
        liste.clear_options()
        for k in self.klasorler:
            s = kayit.sonuc_oku(k)
            satir = f"{kayit.tarih(k.name)}  {kayit.kod_anlami(s.kod)}"
            if s.adim:
                satir += f"  {s.adim} adım ${s.harcama}"
            liste.add_option(Text(f"{satir}  {kayit.ilk_satir(k)}", no_wrap=True, overflow="ellipsis"))
        if self.klasorler:
            liste.highlighted = min(secili or 0, len(self.klasorler) - 1)

    def dosyalari_goster(self):
        liste = self.query_one("#dosyalar", OptionList)
        liste.clear_options()
        liste.add_options([Text(temizle(d), no_wrap=True, overflow="ellipsis") for d in self.dosyalar])
        liste.display = bool(self.dosyalar)
        if self.dosyalar:
            liste.highlighted = len(self.dosyalar) - 1

    def ekle(self):
        kutu = self.query_one("#yol", Input)
        yol = kutu.value.strip().strip('"')  # "Yol olarak kopyala" tırnak ekler
        if not yol:
            return
        if not os.path.exists(yol):
            self.notify(f"Bulunamadı: {temizle(yol)}", severity="error", markup=False)
            return
        yol = os.path.abspath(yol)
        if yol not in self.dosyalar:
            self.dosyalar.append(yol)
        kutu.clear()
        self.dosyalari_goster()

    def action_kaldir(self):
        liste = self.query_one("#dosyalar", OptionList)
        if self.dosyalar and liste.highlighted is not None:
            del self.dosyalar[liste.highlighted]
            self.dosyalari_goster()

    def on_input_submitted(self):
        self.ekle()

    def on_option_list_option_selected(self, olay: OptionList.OptionSelected):
        if olay.option_list.id == "gecmis":
            self.app.push_screen(SonucEkrani(self.klasorler[olay.option_index]))

    def on_button_pressed(self, olay: Button.Pressed):
        kimlik = olay.button.id
        if kimlik == "ekle":
            self.ekle()
        elif kimlik == "baslat":
            self.action_baslat()
        elif kimlik == "kurallar":
            calistir(self, kayit.kurallari_duzenle, self.app.kok)
        else:
            calistir(self, kayit.yeni_pencere, self.app.kok, kimlik)

    def action_ayarlar(self):
        self.app.push_screen(Ayarlar())

    def action_baslat(self):
        self.action_yenile()
        gorev = self.query_one("#metin", TextArea).text
        eksik_dosya = [d for d in self.dosyalar if not os.path.exists(d)]
        if not self.hazir:
            self.notify("Önce eksikleri gider.", severity="error")
        elif not gorev.strip():
            self.notify("Görev metni boş.", severity="error")
        elif eksik_dosya:
            self.notify(f"Bulunamadı: {temizle(eksik_dosya[0])}", severity="error", markup=False)
        else:
            self.app.baslat(gorev, list(self.dosyalar))


class OpenComa(App):
    TITLE = "OpenComa"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [Binding("ctrl+q", "quit", "Çık", priority=True)]
    CSS = """
    Button { min-width: 0; margin-right: 2; }
    .ust, .ust > Vertical { height: auto; }
    .maskot { width: 13; height: 4; }
    .kisa .maskot { display: none; }
    #ad { text-style: bold; }
    .dugmeler { height: auto; }
    ModalScreen { align: center middle; }
    .kutu { width: 70; max-width: 100%; height: auto; border: thick $warning; background: $surface; padding: 0 1; }
    #site { text-style: bold; color: $warning; margin: 1 2; }
    #kalan { margin-bottom: 1; }
    #metin { height: 5; }
    #ekle_satiri { height: 1; margin: 1 0 0 0; }
    #yol { width: 1fr; margin-right: 1; }
    #dosyalar { height: auto; max-height: 3; text-wrap: nowrap; text-overflow: ellipsis; }
    #baslat { margin: 1 0; }
    #gecmis { height: auto; min-height: 3; text-wrap: nowrap; text-overflow: ellipsis; }
    #sayac, #baslik { text-style: bold; }
    #engeller { color: $error; height: auto; max-height: 2; }
    #kayit, #govde { height: 1fr; border: round $primary; }
    """

    def __init__(self, kok: Path = KOK, surec_yap=Surec):
        super().__init__()
        self.kok, self.surec_yap = kok, surec_yap
        self.calisan: Calisiyor | None = None
        self.cikilacak = False

    def get_default_screen(self) -> Screen:
        return AnaEkran()

    def baslat(self, gorev: str, dosyalar: list[str]):
        if self.calisan:
            return
        try:
            surec = self.surec_yap(self.kok, gorev, dosyalar)
        except OSError as e:
            self.notify(str(e), severity="error", markup=False)
            return
        self.calisan = Calisiyor(surec)
        self.push_screen(self.calisan)

    def on_resize(self, olay):
        # Kısa pencerede görev kutusu ve düğmeler maskottan önemli.
        self.set_class(olay.size.height < 22, "kisa")

    def surec_bitti(self):
        self.calisan = None

    async def action_quit(self):
        if not self.calisan:
            self.exit()
        elif not isinstance(self.screen, Onay):
            if self.cikilacak:
                self.push_screen(Onay("VM hâlâ kapanıyor. Beklemeden çıkılsın mı? (Kapanış arkada sürer.)"),
                                 lambda evet: evet and self.exit())
            else:
                self.push_screen(Onay("Görev sürüyor. İptal edilip çıkılsın mı?"), self.cik)

    def cik(self, evet: bool):
        if evet and self.calisan:
            self.cikilacak = True
            self.calisan.iptal_et()


if __name__ == "__main__":
    app = OpenComa()
    app.run()
    sys.exit(app.return_code or 0)
