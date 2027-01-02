# OpenComa: ayrıntılı sohbet özeti

```text
 ▄▄▄▄▄▄▄  z
 █ -_- █ z
 ▀▀▀▀▀▀▀
   ▀▀▀
```

- **Kapsam:** 30 Aralık 2026 01:34 ile 2 Ocak 2027 arası (Türkiye saati)
- **Kaynak:** Bu sohbetin kayıtları, sohbetin kopyalarında (fork) ve 2 Ocak'taki ayrı oturumda yapılanlar, Git geçmişi
- **Rol dağılımı:** Mimari ve gerçek VM denemeleri Yalın'da, kod ve testler Claude'da

## 1. Proje ne?

Kullanıcının kendi bilgisayarında, **ağ kartı olmayan** bir Hyper-V sanal makinesinde çalışan yapay zekâ ajanı. Dış dünyaya tek yolu Windows'taki Rust servisi.

```text
ajan.py (VM) --hvsocket--> servis (Windows) --> model API
                                            --> internet (ev ağı hariç)
                                            --> gorevler/<no>/ girdi, cikti
```

**Amaç:** Bilgisayarı, kişisel dosyaları ve API anahtarını ajandan korumak. Ajana verilen dosyaların internete sızmayacağı garanti edilmiyor; bu, bilerek kabul edilen bir risk.

## 2. Son durum (2 Ocak 2027)

| Adım | Durum |
| --- | --- |
| 1. VM ile Windows bağlantısı (hvsocket) | ✅ Gerçek VM'de çalıştı |
| 2. Ajan döngüsü | ✅ Gerçek modelle çalıştı |
| 3. Rust servisi | ✅ Gerçek VM'de çalıştı |
| 4. Debian 13, XFCE, Chrome | ✅ Gerçek VM'de çalıştı |
| 5. Limitler, kurallar, izin sorma | ✅ Gerçek VM'de çalıştı |
| 6. Chrome aracı (Playwright) | Sırada |
| 7. Hafıza, skill'ler, uzun görevler | Bekliyor |
| 8. Terminal ekranı (öne alındı) | Yazıldı, 12 testi geçiyor; gerçek VM'de yalnızca "selam" gibi kısa mesajlarla denendi |
| 9. Windows servisi, yedek, watchdog, yetki ayrımı | Bekliyor |
| 10. Dayanıklılık testi | Bekliyor |

Proje GitHub'da: `yaliniko/OpenComa`, lisans Apache 2.0. Son kayıt `ade7b1b`.

## 3. Kararlar

| Konu | Karar | Neden |
| --- | --- | --- |
| İnternet | Varsayılan açık | Her siteyi sormak tarayıcıyı kullanılamaz hâle getirirdi |
| Ev ağı ve `localhost` | Kodda sabit yasak | Ajan modeme veya yerel servislere ulaşmasın |
| API | OpenAI uyumlu `/chat/completions` | Tek sağlayıcıya bağlı kalmamak |
| Model | `nvidia/nemotron-3.5-super-vl-120b-a12b` (NVIDIA API) | Yalın seçti; sınır dakikada 40 istek |
| Adım sırası | Rust servisi, masaüstünden önce | VM'in interneti olmadan paketler inemezdi |
| VM sistemi | Debian 13 | Debian 12 bir önceki sürüm olmuştu, VM zaten sıfırdan kurulacaktı |
| Masaüstü | XFCE, X11 | Hafif; ekran kartı istemiyor, otomasyonu kolay |
| Tarayıcı aracı | Playwright kütüphanesi + VM'deki Chrome | Beklemeyi ve sayfayı listeye çevirmeyi kendisi yapıyor |
| İzin sorma | Bağlantı beklemez; ajan `izin_iste` aracını çağırır | Bekletilen `curl` ve `apt` zaman aşımına uğrardı |
| Ekran | Python + Textual | Her görev için uzun komut yapıştırmak yorucuydu |
| Testler | WSL'de yalnızca `Ubuntu-Deneme` | `Ubuntu-24.04` ana geliştirme ortamı |
| Lisans | Apache 2.0 | Yalın seçti |

## 4. Sohbetin akışı

### 4.1 Plan (30 Aralık, 01:34)
- Yalın planı yapıştırıp "hayalci mi, olabilir mi" diye sordu. Cevap: yapılabilir, ama kapsam tek kişi için geniş.
- Bulunan boşluklar: izin yağmuru, dosya alışverişi, onay süresi dolunca ne olacağı, uyku ve boşta algılama, yerel ağın engellenmesi.
- Yeni varsayılanlar ve boşlukların çözümü Claude Docs'taki plana işlendi.

### 4.2 Adım 1: hvsocket (01:39 - 01:59)
- Debian'ı soru sormadan kuran ikinci bir küçük ISO hazırlandı.
- İlk kurulum "apt configuration problem" ekranında kaldı. Debian, küçük ISO'yu da paket diski sanmıştı; ISO kurulumun başında çıkarılınca düzeldi.
- **Sonuç:** VM'den `{"kod": 0}` geldi, ağ kartı sayısı 0.

### 4.3 Adım 2: ajan döngüsü (02:00 - 02:17)
- Model isteğini host'taki geçici bir aracı iletti, anahtar VM'e girmedi.
- İlk denemede `400 Bad Request` alındı: anahtar yapıştırılırken tutmamış, birkaç karakter kaydedilmişti. `anahtar.ps1` artık kısa veya bozuk anahtarı reddediyor.
- **Sonuç:** 100'e kadar 25 asal sayı, 2 adım, yaklaşık 0,0004 dolar.

### 4.4 Adım 3: Rust servisi (02:18 - 02:29)
- Model çağrısı, limitler, internet geçidi, ev ağı engeli ve dosya aktarımı tek serviste toplandı.
- **Sonuç:** Ajan `jq` ve `curl` kurdu, `requests` paketinin sürümünü doğru buldu (2.34.2). 4 adım, yaklaşık 0,0020 dolar.

### 4.5 Mimariyi gözden geçirme ve Git (02:29 - 02:34)
- Plana eklenenler: yetki ayrımı, uzayan konuşmayı özetleme, yarım kalan göreve devam etme, `izin_iste` aracı, hafıza ve skill'ler, Debian 13.
- Git deposu açıldı. Yalın `01-hvsocket` klasörünü kendisi sildi.
- Kayıttan önceki taramada `deneme/.env` içinde açık API anahtarı bulundu. Git'e girmedi, ama tarama çıktısıyla sohbete yazıldı.

### 4.6 Adım 4: Debian 13, XFCE, Chrome (02:34 - 03:07)
- `vm/kur.ps1` üç aşamalı ve yeniden çalıştırılabilir yazıldı, önce WSL'de ayrı bir Debian'da denendi.
- Yalın testlerin ana ortamında yapılmamasını istedi, testler `Ubuntu-Deneme`'ye taşındı.
- Arada özel ISO'nun nasıl yapıldığı, XFCE ve X11'in geleceği konuşuldu.
- **Sonuç:** Gerçek VM ilk denemede 8,5 dakikada kuruldu.

### 4.7 Adım 5: kurallar ve izin sorma (03:11 - 03:22)
- `kurallar.json` eklendi: karar `izin`, `sor` veya `yasak`. Dosya bozuksa görev başlamıyor.
- **İlk gerçek denemede ajan izin istemedi:** `curl -s` hatayı gizlediği için engeli bağlantı hatası sandı. Artık host'un notu doğrudan komut sonucuna ekleniyor.
- "2 yazdım çalışmadı, 1 yazdım çalıştı": kayda göre 2 kabul edilmişti, ekranda belli olmuyordu. "Cevap alındı" satırı eklendi.
- **Sonuç:** `example.com` açıldı, `example.org` izinle açıldı, `example.net` yasak kaldı. 4 adım, yaklaşık 0,0015 dolar.

### 4.8 İlk terminal ekranı (03:23 - 03:55)
- Yalın isteyince iş bir Sonnet ajanına verildi, Claude kodu inceleyip testleri tekrarladı.
- Önce `uv` düşünüldü; Yalın Python'u kurunca vazgeçildi.
- Komadaki bilgisayar maskot oldu. Projenin adı da buradan geliyor: iş gelince uyanıyor.
- İzin soruları ayrı bir JSON kanalına taşındı; VM'den gelen metin sahte izin sorusu gösteremiyor.
- Görev iptali (kod 9) eklendi. Aynı saniyede başlayan iki görevin aynı klasöre yazması düzeltildi.
- **Yaşanan hata:** Sonnet ajanı başlatıcıyı denerken yanlışlıkla gerçek yönetici (UAC) soruları açtı. İkisi kabul edilmiş göründü; yönetici yetkisiyle yalnızca geçici test klasörüne kurulum yapıldı ve silindi.

### 4.9 Yeni ekran (03:58 - 04:09)
- İlk ekran beğenilmedi. Claude Code, OpenCode, Codex ve Toad incelenip ekran sohbet düzeninde baştan yazıldı.
- Giriş kutusu altta, konuşma üstte; komutlar `/` menüsünde, izin sorusu numaralı liste hâlinde.
- Tam ekrana uyarlandı, maskot açılışta ortaya kondu.
- Yalın test istemediği için Claude çalıştırmadan kaydetti (`bdfdb39`).
- Görev kayıtlarına göre Yalın ekranları gerçek VM'de kısa mesajlarla denedi:

| Saat | Görev | Sonuç |
| --- | --- | --- |
| 03:56 | "selam" | İptal edildi (kod 9), iptal çalıştı |
| 04:04 | "selam" | Sonuç kaydı yok, yarıda kalmış |
| 04:05 | "selam" | Kod 5: model araç çağırmadan durdu |
| 04:07 | "slam" | Kod 0, 3 adım |
| 04:08 | "nasılsın" | Kod 0, 3 adım |

Saatlere göre 04:04 ve sonrası büyük olasılıkla yeni ekranla yapıldı. Ajan görev için tasarlandığından selamlaşmaya cevap vermek 3 adım sürüyor, bazen de "başarısız" sayılıyor.

### 4.10 GitHub (30 Aralık 04:07 - 04:22, kopya sohbet)
- Lisans olarak Apache 2.0 seçildi.
- GitHub şifreyle girişi kabul etmeyince bağlantı SSH'ye çevrildi.
- Proje 04:17'de gönderildi, `LICENSE` 04:22'de GitHub üzerinden eklendi.

### 4.11 Yeni ekranın düzeltilmesi (2 Ocak 03:16 - 03:27, ayrı oturum)
- Testler ilk kez çalıştırıldı, 11 testin 8'i hata verdi.
- Peş peşe gelen izin sorularında ve kapanışta ekranın çökmesi düzeltildi, yeni bir test eklendi. **12 testin hepsi geçti.**
- Test süresi 89 saniyeden yaklaşık 15 saniyeye indi.
- Bilgisayarda çalışan Python kalmamıştı; `python --version` komutu Python 3.15.3'ü kendiliğinden kurdu.
- Yalın düzeltmeyi kaydetti, GitHub'daki `LICENSE` kaydıyla birleştirip gönderdi (`ade7b1b`).

## 5. Ekranı kullanma

`opencoma.cmd` dosyasına çift tıkla, yönetici sorusuna **Evet** de.

| Tuş | İşi |
| --- | --- |
| Enter | Gönder |
| Ctrl+J | Yeni satır |
| `/` | Komut menüsü |
| ↑ | Önceki görev |
| Ctrl+O | Uzun çıktıları aç veya kapat |
| Esc (iki kez) | Görevi iptal et |
| Ctrl+Q | Çık |

| Çıkış kodu | Anlamı |
| --- | --- |
| 0 | Bitti |
| 1 | Başlatılamadı |
| 5 | Başarısız |
| 6 | İzin sorusuna cevap gelmedi |
| 7 | Süre, adım veya harcama limiti doldu |
| 8 | VM veya ajan çöktü |
| 9 | Kullanıcı iptal etti |

Şimdiki limitler: 30 dakika, 60 adım, 0,50 dolar, 1024 MB çıktı.

## 6. Git geçmişi

| Kayıt | İçerik |
| --- | --- |
| `9f4b8e8` | İlk kayıt: ağ kartsız VM'deki ajan ve Rust servisi |
| `cee1244` | Debian 13, XFCE ve Chrome kurulumu |
| `66b4952` | Kural dosyası ve izin sorma |
| `d2287e1` | Host engellerini ajana bildirme |
| `d13d4fe` | İzin cevabının alındığını gösterme |
| `c0ac133` | İlk Textual ekranı |
| `bdfdb39` | Sohbet düzeninde yeni ekran |
| `24d3483` | Apache 2.0 lisansı |
| `ade7b1b` | İzin sorusu ve kapanış çökmelerinin düzeltilmesi |

## 7. Açık işler

- [ ] Yeni ekranın düzeltilmiş hâlini gerçek VM'de gerçek bir görev ve izin sorusuyla dene
- [ ] Ajan sohbet mesajlarına tek adımda cevap verebilsin ("selam" şimdi 3 adım sürüyor)
- [ ] 04:04'teki görevin neden sonuçsuz kaldığına bak
- [ ] Sohbette görünen eski NVIDIA anahtarının iptal edildiğini doğrula
- [ ] Adım 6: Chrome aracı
- [ ] Plan belgesinde ekranın öne alındığını yaz, eski mimari çizimini güncelle
- [ ] Kullanılmayan `ajan-gorev` VM'ini ve `deneme/02-ajan` klasörünü kaldırmaya karar ver
- [ ] Proje klasöründeki boş `git` dosyasına bak; yanlışlıkla oluşmuş görünüyor

**Bilinen sınırlar**
- Servis, adım 9'daki yetki ayrımına kadar yönetici yetkisiyle çalışıyor. Öncesinde başkalarına kullandırmak için uygun değil.
- Limit dolunca dönen kod 7 ve ev ağı engeli WSL'de denendi, gerçek VM'de ayrıca denenmedi.
- Harcama sayacı yaklaşık; fiyatlar OpenRouter'dan alındı.
- Ajan her görevde sıfırdan başlıyor, önceki görevi hatırlamıyor.
