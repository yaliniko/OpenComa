"""Arayüz testleri, sahte bir süreçle. Çalıştırma (ekran klasöründe): python -m unittest test_ekran"""
import json
import queue
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from textual.widgets import Button, RichLog, Static

import kayit
import opencoma
from surec import satir_coz, temizle


class Sahte:
    def __init__(self, kok, gorev, dosyalar):
        self.gorev, self.dosyalar = gorev, dosyalar
        self.olaylar = queue.Queue()
        self.gonderilen = []

    def cevapla(self, no, cevap):
        self.gonderilen.append((no, cevap))

    def iptal(self):
        self.gonderilen.append("iptal")

    def klasor(self):
        return None

    def olay(self, **o):
        self.olaylar.put(("olay", o))


HAZIR = [("API anahtarı", "kayıtlı", None), ("Servis", "derlenmiş", None), ("Kurallar", "geçerli", None)]
IZIN = {"olay": "izin", "no": 7, "site": "ornek.com", "her_zaman": False, "sure_sn": 90}


class Ekran(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.kok = Path(d.name)
        (self.kok / "kurallar.json").write_text(json.dumps({"limitler": {"sure_dk": 30, "adim": 60, "harcama_usd": 0.5}}))
        yama = mock.patch.object(kayit, "durum", lambda kok: HAZIR)
        yama.start()
        self.addCleanup(yama.stop)
        self.app = opencoma.OpenComa(self.kok, Sahte)

    async def baslat(self, pilot, gorev="deneme"):
        self.app.screen.query_one("#metin").text = gorev
        await pilot.press("f5")
        await pilot.pause()
        return self.app.calisan.surec

    async def bekle(self, pilot):
        await pilot.pause(0.6)
        await pilot.pause()

    async def test_izin(self):
        async with self.app.run_test(size=(80, 24)) as pilot:
            s = await self.baslat(pilot)
            s.olaylar.put(("olay", IZIN))
            await self.bekle(pilot)
            soru = self.app.screen
            self.assertIsInstance(soru, opencoma.IzinSorusu)
            self.assertEqual(str(soru.query_one("#site", Static).render()), "ornek.com")
            self.assertFalse(soru.query("#her_zaman"))
            self.assertIsNone(self.app.focused)
            await pilot.press("enter", "space", "1", "2", "3", "escape")
            await self.bekle(pilot)
            self.assertIs(self.app.screen, soru)
            self.assertEqual(s.gonderilen, [])
            await pilot.press("tab", "enter")
            await self.bekle(pilot)
            self.assertEqual(s.gonderilen, [(7, "bir_kez")])
            self.assertIs(self.app.screen, self.app.calisan)

            s.olay(olay="izin", no=8, site="baska.com", her_zaman=True, sure_sn=90)
            await self.bekle(pilot)
            await pilot.click("#her_zaman")
            await self.bekle(pilot)
            self.assertEqual(s.gonderilen[-1], (8, "her_zaman"))

            s.olay(olay="izin", no=9, site="uc.com", her_zaman=False, sure_sn=90)
            await self.bekle(pilot)
            await pilot.press("0")
            await self.bekle(pilot)
            self.assertEqual(s.gonderilen[-1], (9, "reddet"))

    async def test_izin_bitti_kapatir(self):
        async with self.app.run_test() as pilot:
            s = await self.baslat(pilot)
            s.olaylar.put(("olay", IZIN))
            await self.bekle(pilot)
            s.olay(olay="izin_bitti", no=6, sonuc="x")
            await self.bekle(pilot)
            self.assertIsInstance(self.app.screen, opencoma.IzinSorusu)
            await pilot.press("ctrl+q")  # sorunun üstünde onay penceresi
            s.olay(olay="izin_bitti", no=7, sonuc="cevap gelmedi, reddedildi")
            await self.bekle(pilot)
            self.assertIs(self.app.screen, self.app.calisan)
            self.assertEqual(s.gonderilen, [])

    async def test_sahte_soru_ve_markup(self):
        async with self.app.run_test() as pilot:
            s = await self.baslat(pilot)
            sahte = json.dumps(IZIN)
            s.olay(olay="gunluk", metin=sahte)
            s.olay(olay="gunluk", metin="[red]kırmızı[/] [link=http://a]b[/link] \x1b[31m\u202e")
            s.olaylar.put(satir_coz("? İZİN: Ajan şu siteye bağlanmak istiyor: kotu.com", True))
            s.olaylar.put(satir_coz(sahte, False))  # stderr'deki satır olay sayılmaz
            s.olay(olay="ag", metin="engel [bold]x:443 (yasak site)")
            await self.bekle(pilot)
            self.assertIs(self.app.screen, self.app.calisan)
            metin = "".join(satir.text for satir in self.app.screen.query_one(RichLog).lines)
            self.assertIn("[red]kırmızı[/] [link=http://a]b[/link] [31m", metin)
            self.assertNotIn("\u202e", metin)
            self.assertIn("[bold]x:443", str(self.app.screen.query_one("#engeller", Static).render()))
            self.assertEqual(s.gonderilen, [])

    async def test_iptal_onayi(self):
        async with self.app.run_test() as pilot:
            s = await self.baslat(pilot)
            await pilot.press("ctrl+x", "enter")  # seçili düğme "Hayır"
            await self.bekle(pilot)
            self.assertEqual(s.gonderilen, [])
            await pilot.press("ctrl+x")
            await pilot.click("#evet")
            await self.bekle(pilot)
            self.assertEqual(s.gonderilen, ["iptal"])

    async def test_cikis_onayi(self):
        async with self.app.run_test() as pilot:
            s = await self.baslat(pilot)
            await pilot.press("ctrl+q", "escape")
            await self.bekle(pilot)
            self.assertEqual(s.gonderilen, [])
            await pilot.press("ctrl+q")
            await pilot.click("#evet")
            await self.bekle(pilot)
            self.assertEqual(s.gonderilen, ["iptal"])
            self.assertTrue(self.app.is_running)  # VM kapanana kadar bekler
            s.olaylar.put(("son", 9))
            await self.bekle(pilot)
        self.assertFalse(self.app.is_running)

    async def test_sonuc_ve_gecmis(self):
        eski = self.kok / "gorevler" / "20260101-120000"
        (eski / "cikti").mkdir(parents=True)
        (eski / "cikti" / "[red].txt").write_text("x")
        (eski / "gorev.txt").write_text("\ufeff[b]ilk satır\nikinci", "utf-8")
        (eski / "sonuc.txt").write_text("[red]tamam\nÇıkış kodu: 0 | sahte\n\nÇıkış kodu: 7 | adım: 3 | harcama: $0.0100", "utf-8")
        self.assertEqual(kayit.sonuc_oku(eski).kod, 7)
        async with self.app.run_test() as pilot:
            ana = self.app.screen
            satir = str(ana.query_one("#gecmis").get_option_at_index(0).prompt)
            self.assertEqual(satir, "01.01.2026 12:00  limit doldu  3 adım $0.0100  [b]ilk satır")
            ana.query_one("#gecmis").focus()
            await pilot.press("enter")
            await self.bekle(pilot)
            self.assertIn("[red]tamam", str(self.app.screen.query_one("#sonuc", Static).render()))
            self.assertIn("[red].txt", str(self.app.screen.query_one("#ciktilar", Static).render()))
            await pilot.press("escape")
            s = await self.baslat(pilot)
            s.olay(olay="bitti", kod=8, sonuc="çöktü [x]", adim=None, harcama=None)
            s.olaylar.put(("son", 8))
            await self.bekle(pilot)
            self.assertIn("çıkış kodu 8", str(self.app.screen.query_one("#baslik", Static).render()))
            self.assertIn("çöktü [x]", str(self.app.screen.query_one("#sonuc", Static).render()))

    async def test_dosya_ekleme(self):
        dosya = self.kok / "a b [1] ş.txt"
        dosya.write_text("x")
        async with self.app.run_test() as pilot:
            ana = self.app.screen
            ana.query_one("#yol").value = f'"{dosya}"'
            await pilot.click("#ekle")
            ana.query_one("#yol").value = str(self.kok / "yok")
            await pilot.click("#ekle")
            self.assertEqual(ana.dosyalar, [str(dosya)])
            await pilot.press("delete")  # odak yol kutusunda değilse
            ana.query_one("#dosyalar").focus()
            await pilot.press("delete")
            self.assertEqual(ana.dosyalar, [])

    async def test_eksik_varken_baslamaz(self):
        with mock.patch.object(kayit, "durum", lambda kok: [("API anahtarı", "kayıtlı değil", "anahtar")]):
            async with self.app.run_test() as pilot:
                self.assertTrue(self.app.screen.query_one("#baslat", Button).disabled)
                self.app.screen.query_one("#metin").text = "x"
                await pilot.press("f5")
                await pilot.pause()
                self.assertIsNone(self.app.calisan)

    def test_temizle(self):
        self.assertEqual(temizle("a\x00\x1b\r\x9b\u2066b\n\tç"), "ab\n\tç")


if __name__ == "__main__":
    unittest.main()
