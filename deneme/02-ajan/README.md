# Adım 2: Python ajan döngüsü

VM'deki ajan görevi host'tan alır, terminal aracıyla yapar ve sonucu geri gönderir. VM'in ağ kartı yoktur; model istekleri hvsocket üzerinden host'taki geçici aracıya gider.

```text
ajan.py (VM) --hvsocket--> Gecit.cs (host) --HTTPS--> model API
```

API adresi, model, anahtar ve limitler yalnızca host'tadır. Aracı, adım 3'te yerini Rust servisine bırakacak.

| Dosya | Görevi |
| --- | --- |
| `ayar.json` | Model, fiyat ve limitler |
| `anahtar.ps1` | API anahtarını şifreli kaydeder (DPAPI) |
| `kur.ps1` | `ajan-gorev` VM'ini kurar, bir kez (yönetici) |
| `calistir.ps1` | Bir görevi çalıştırır (yönetici) |
| `kaldir.ps1` | VM'i, görev kayıtlarını ve anahtarı siler (yönetici) |
| `Gecit.cs` | Host'taki aracı |
| `ajan.py` | Ajan döngüsü; her görevde host'tan gider, değişince VM'i yeniden kurmak gerekmez |
| `vm/` | VM'e kurulumda giren dosyalar |

`ayar.json` içindeki fiyat yalnızca harcama sayacı içindir; NVIDIA'nın deneme API'sinde gerçek bir ücret olmayabilir.

Henüz yok: kural sistemi, dosya alışverişi, yedek, yaşıyorum sinyali, kapanış geri sayımı.
