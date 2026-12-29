# OpenComa

Kullanıcının bilgisayarında, ağ kartı olmayan bir Hyper-V VM'inde çalışan ajan. VM'in dış dünyayla tek bağlantısı host'taki Rust servisidir.

```text
ajan.py (VM) --hvsocket--> servis (host) --> model API
                                        --> internet (ev ağı hariç)
                                        --> gorevler/<no>/ girdi, cikti
```

| Yol | İçerik |
| --- | --- |
| `calistir.ps1` | Bir görevi çalıştırır (yönetici) |
| `servis/` | Rust servisi: model çağrısı, limitler, internet geçidi, dosya aktarımı |
| `servis/ayar.json` | Model, fiyat ve limitler |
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

- Yalnızca 80 ve 443 portları, yalnızca IPv4.
- Ev ağı, `localhost` ve host'un kendi adresi kodda sabit olarak engellidir. Karar, adın çözüldüğü IP'ye göre verilir ve o IP'ye bağlanılır.
- Her karar `ag.txt` dosyasına yazılır.

## Sınırlar

Bu proje bilgisayarınızı ve kişisel dosyalarınızı ajandan ayırır. Ajana verdiğiniz dosyaların veya VM'de açtığınız hesapların internete sızmayacağını garanti etmez.
