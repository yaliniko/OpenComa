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
| `deneme/02-ajan` | API anahtarı kaydı (`anahtar.ps1`) ve ilk ajan denemesi |

Hazırlık: `deneme/02-ajan/anahtar.ps1`, sonra `servis` klasöründe `cargo build --release`. VM kurulum script’leri Debian 13 için yeniden yazılacak; o zamana kadar kurulu `ajan-gorev` VM’i kullanılır.

## İnternet kuralları

- Yalnızca 80 ve 443 portları, yalnızca IPv4.
- Ev ağı, `localhost` ve host'un kendi adresi kodda sabit olarak engellidir. Karar, adın çözüldüğü IP'ye göre verilir ve o IP'ye bağlanılır.
- Her karar `ag.txt` dosyasına yazılır.

## Sınırlar

Bu proje bilgisayarınızı ve kişisel dosyalarınızı ajandan ayırır. Ajana verdiğiniz dosyaların veya VM'de açtığınız hesapların internete sızmayacağını garanti etmez.
