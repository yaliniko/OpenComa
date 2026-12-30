# OpenComa

```text
 ▄▄▄▄▄▄▄  z
 █ -_- █ z
 ▀▀▀▀▀▀▀
   ▀▀▀
```

Kullanıcının bilgisayarında, ağ kartı olmayan bir Hyper-V VM'inde çalışan ajan. VM'in dış dünyayla tek bağlantısı host'taki Rust servisidir.

```text
ajan.py (VM) --hvsocket--> servis (host) --> model API
                                        --> internet (ev ağı hariç)
                                        --> gorevler/<no>/ girdi, cikti
```

## Kullanım

`opencoma.cmd` dosyasına çift tıkla. Yönetici izni ister, sonra sohbet düzeninde tek ekran açılır: görevi alttaki kutuya yaz, Enter'a bas; ajanın yaptıkları yukarıda akar. Her görev bağımsızdır, ajan öncekini hatırlamaz.

Python 3.12 veya yenisi gerekir ([python.org](https://www.python.org/downloads/)). İlk açılışta paketler `ekran/.venv` içine kurulur (internet ister); sonraki açılışlar internetsizdir.

| Tuş | İşi |
| --- | --- |
| Enter | Gönder |
| Ctrl+J | Yeni satır |
| `/` | Komut menüsü (`/dosya`, `/gecmis`, `/klasor`, `/ekran`, `/durum`, `/kurallar`, `/yardim`...) |
| ↑ | Önceki görevi getir |
| Ctrl+O | Uzun çıktıları aç veya kapat |
| PageUp, PageDown | Kaydır |
| Esc (iki kez) | Süren görevi iptal et |
| Ctrl+Q | Çık (görev sürüyorsa iki kez; görev iptal edilir) |

Dosya eklemek için yolunu kutuya yapıştırmak yeter. İzin sorusu, giriş kutusunun yerinde çıkar. Başta hiçbir seçenek seçili değildir: ok veya numarayla seçip Enter'a bas, Esc reddeder.

Komutla çalıştırmak da olur (yönetici PowerShell):

```powershell
.\calistir.ps1 -Gorev "Bu tabloyu özetle" -Dosya C:\veri.csv
```

## Dosyalar

| Yol | İçerik |
| --- | --- |
| `opencoma.cmd` | Arayüzü açar (yönetici izni ister) |
| `ekran/` | Arayüz (Python, Textual). Test: `ekran` klasöründe, paketler kuruluyken `python -m unittest test_ekran` |
| `calistir.ps1` | Bir görevi çalıştırır (yönetici) |
| `servis/` | Rust servisi: model çağrısı, limitler, internet geçidi, dosya aktarımı |
| `servis/ayar.json` | Model ve fiyatı |
| `kurallar.json` | İnternet kuralları, limitler, izin süresi |
| `ajan/ajan.py` | VM'deki ajan; her görevde host'tan gider |
| `gorevler/<no>/` | Görev metni, `girdi/`, `cikti/`, `gunluk.txt`, `ag.txt`, `sonuc.txt` |
| `vm/kur.ps1` | Debian 13, XFCE ve Chrome kurulu `opencoma` VM’ini kurar (yönetici) |
| `vm/kaldir.ps1` | VM’i ve diskini siler (yönetici) |
| `anahtar.ps1` | API anahtarını şifreleyip `gizli/` klasörüne kaydeder |
| `deneme/02-ajan` | İlk ajan denemesi; artık kullanılmıyor |

## Kurulum

1. [Debian 13.8 netinst ISO](https://cdimage.debian.org/cdimage/archive/13.8.0/amd64/iso-cd/) dosyasını proje klasörüne koy.
2. `servis` klasöründe `cargo build --release` çalıştır.
3. `anahtar.ps1` ile API anahtarını kaydet.
4. Yönetici PowerShell’de `vm/kur.ps1` çalıştır.

Kurulum üç aşamadır: internetsiz Debian, host üzerinden XFCE ve Chrome, sonra deneme. Model kullanılmaz. İkinci veya üçüncü aşama yarıda kalırsa aynı komut kaldığı aşamadan sürer. VM: 4 çekirdek, 6 GB RAM, en fazla 40 GB disk. Canlı izlemek için `vmconnect localhost opencoma`.

VM’de parola yoktur: otomatik giriş ve parolasız `sudo` açıktır.

## İnternet kuralları

Kodda sabit olanlar değiştirilemez:

- Yalnızca 80 ve 443 portları, yalnızca IPv4.
- Ev ağı, `localhost` ve host'un kendi adresi engellidir. Karar, adın çözüldüğü IP'ye göre verilir ve o IP'ye bağlanılır.

Gerisi `kurallar.json` dosyasındadır. Her kuralın kararı `izin`, `sor` veya `yasak` olur. Birden çok kural uyarsa yasak > sor > izin; hiçbiri uymazsa `varsayilan` geçerlidir.

| `kosul` | Kapsadığı |
| --- | --- |
| yok | Her site |
| `"alan_adi": ["site.com"]` | `site.com` ve alt alan adları |
| `"tam_alan_adi": ["site.com"]` | Yalnızca `site.com` |
| `"paket": ["apt", "pip", "npm"]` | O paket yöneticisinin depoları |

- **Sıkı mod:** `internet` kuralını sil. İzin vermediğin her site sorulur.
- **Sorma:** Ajan izin isteyince soru arayüzde (komutla çalıştırdıysan `calistir.ps1` penceresinde) çıkar. Cevap `onay.sure_dk` içinde gelmezse istek reddedilir; iş onsuz bitemiyorsa görev kod 6 ile biter. Beklerken görev süresi işlemeye devam eder.
- **Bozuk dosya:** Tanınmayan bir alan veya değer varsa görev başlamaz.
- Her karar, onu veren kuralın kimliğiyle `ag.txt` dosyasına yazılır.

Site yasağı ada bakar: genel `izin` açıkken ajan aynı içeriğe başka bir adresten ulaşabilir. Kesin sınır istiyorsan sıkı modu kullan.

## Çıkış kodları

| Kod | Anlamı |
| --- | --- |
| 0 | Bitti |
| 5 | Başarısız |
| 6 | İzin sorusuna cevap gelmedi |
| 7 | Süre, adım veya harcama limiti doldu |
| 8 | VM veya ajan çöktü |
| 9 | Kullanıcı iptal etti |

## Sınırlar

Bu proje bilgisayarınızı ve kişisel dosyalarınızı ajandan ayırır. Ajana verdiğiniz dosyaların veya VM'de açtığınız hesapların internete sızmayacağını garanti etmez.
