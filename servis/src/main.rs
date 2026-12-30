//! Bir görevi yürütür: ajana görevi verir, model ve internet isteklerini denetler, dosyaları taşır.
//! Kullanım: servis <vm-guid> <ayar.json> <kurallar.json> <anahtar.txt> <ajan.py> <görev klasörü>
//! Yalnızca kural dosyasını denetler: servis <kurallar.json>
//! OPENCOMA_JSON=1: çıktı ve sorular arayüz için JSON satırlarıdır (bkz. gunluk.rs, onay.rs).
mod ag;
mod anahtar;
mod dosya;
mod gunluk;
mod hv;
mod kural;
mod model;
mod onay;

use gunluk::{Gunluk, json_mu, kisalt, konsol, olay, son_olay, temizle};
use serde_json::{Value, json};
use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::mpsc::{Sender, channel};
use std::sync::{Arc, Mutex};

const PORT: u32 = 5001; // VM'deki baslat.py ve ajan.py ile aynı olmalı
const EN_FAZLA_SATIR: u64 = 4 << 20;
const EN_FAZLA_BAGLANTI: usize = 128;

struct Gorev {
    metin: String,
    ajan: String,
    klasor: PathBuf,
    cikti_bayt: u64,
    model: Mutex<model::Model>,
    gunluk: Gunluk,
    denetim: onay::Denetim,
    bitti: Sender<(i32, String)>,
}

impl Gorev {
    fn isle(&self, vm: &TcpStream) -> io::Result<()> {
        let gecersiz = |m: &str| io::Error::new(io::ErrorKind::InvalidData, m.to_string());
        let mut okuyucu = BufReader::new(vm);
        let mut satir = Vec::new();
        (&mut okuyucu).take(EN_FAZLA_SATIR).read_until(b'\n', &mut satir)?;
        if satir.last() != Some(&b'\n') {
            return Err(gecersiz("mesaj yarım veya çok büyük"));
        }
        let mesaj: Value = serde_json::from_slice(&satir)?;
        let mut cikis = vm;
        let cevap = match mesaj["tur"].as_str().unwrap_or_default() {
            "ag" => return ag::isle(okuyucu, vm, &self.denetim, &self.gunluk),
            "girdi" => return dosya::gonder(&self.klasor.join("girdi"), vm),
            "gorev_al" => json!({"gorev": self.metin, "ajan": self.ajan}),
            "gunluk" => {
                self.gunluk.yaz(&kisalt(mesaj["metin"].as_str().unwrap_or_default(), 2000));
                json!({"alindi": true})
            }
            "model" => {
                let mut model = self.model.lock().unwrap();
                let cevap = model.cagir(&mesaj, &self.gunluk);
                olay(json!({"olay": "durum", "adim": model.adim, "harcama": model.harcama}));
                cevap
            }
            "izin" => self.denetim.iste(mesaj["site"].as_str().unwrap_or_default(), &self.gunluk),
            "cikti" => {
                let atlanan = dosya::al(&self.klasor.join("cikti"), &mesaj["dosyalar"], &mut okuyucu, self.cikti_bayt)?;
                json!({"alindi": true, "atlanan": atlanan})
            }
            "bitti" => {
                let kod = mesaj["kod"].as_i64().filter(|k| [0, 5, 6, 8].contains(k)).ok_or_else(|| gecersiz("geçersiz kod"))?;
                let kod = if kod == 6 && !self.denetim.cevapsiz.load(Ordering::SeqCst) { 5 } else { kod };
                writeln!(cikis, "{}", json!({"alindi": true}))?;
                let _ = self.bitti.send((kod as i32, temizle(mesaj["sonuc"].as_str().unwrap_or_default())));
                return Ok(());
            }
            _ => return Err(gecersiz("bilinmeyen mesaj türü")),
        };
        writeln!(cikis, "{cevap}")
    }
}

fn calistir() -> Result<i32, String> {
    let arg: Vec<String> = std::env::args().skip(1).collect();
    let oku = |yol: &str| std::fs::read_to_string(yol).map(|m| m.trim_start_matches('\u{feff}').to_string()).map_err(|e| format!("{yol}: {e}"));
    let kurallari_oku = |yol: &str| kural::Kurallar::coz(&oku(yol)?).map_err(|e| format!("{yol} geçersiz: {e}"));
    if let [kurallar] = arg.as_slice() {
        kurallari_oku(kurallar)?;
        return Ok(0);
    }
    let [vm, ayar, kural_yolu, anahtar, ajan, klasor] = arg.as_slice() else {
        return Err("Kullanım: servis <vm-guid> <ayar.json> <kurallar.json> <anahtar.txt> <ajan.py> <görev klasörü>".into());
    };
    let vm = hv::guid(vm).ok_or("VM kimliği geçersiz")?;
    let kurallar = kurallari_oku(kural_yolu)?;
    let ayar = model::Ayar::coz(&serde_json::from_str(&oku(ayar)?).map_err(|e| format!("ayar.json: {e}"))?, &kurallar.limitler)?;
    let klasor = PathBuf::from(klasor);
    let (sure, cikti_bayt) = (ayar.sure, ayar.cikti_bayt);
    let anahtar = anahtar::oku(anahtar).map_err(|e| e.to_string())?;
    let (bitti, bekle) = channel();
    let mut denetim = onay::Denetim::yeni(kural_yolu.into(), kurallar, onay::klavye(json_mu().then(|| bitti.clone())));
    denetim.json = json_mu();
    let gorev = Arc::new(Gorev {
        metin: oku(&klasor.join("gorev.txt").to_string_lossy())?,
        ajan: oku(ajan)?,
        gunluk: Gunluk::ac(&klasor).map_err(|e| e.to_string())?,
        model: Mutex::new(model::Model::yeni(ayar, anahtar)),
        denetim,
        klasor: klasor.clone(),
        cikti_bayt,
        bitti,
    });
    let dinleyici = hv::Dinleyici::ac(vm, PORT).map_err(|e| format!("VM dinlenemedi: {e}"))?;
    olay(json!({"olay": "hazir"}));
    konsol("Dinleniyor.");

    let paylasilan = gorev.clone();
    std::thread::spawn(move || {
        let acik = Arc::new(AtomicUsize::new(0));
        loop {
            let baglanti = match dinleyici.kabul() {
                Ok(b) => b,
                Err(e) => {
                    paylasilan.gunluk.yaz(&format!("! Bağlantı kabul edilemedi: {e}"));
                    std::thread::sleep(std::time::Duration::from_secs(1));
                    continue;
                }
            };
            if acik.fetch_add(1, Ordering::SeqCst) >= EN_FAZLA_BAGLANTI {
                acik.fetch_sub(1, Ordering::SeqCst);
                continue; // bağlantı burada kapanır
            }
            let (gorev, acik) = (paylasilan.clone(), acik.clone());
            std::thread::spawn(move || {
                if let Err(e) = gorev.isle(&baglanti) {
                    // Karşı tarafın bağlantıyı kesmesi olağandır, geçersiz mesaj değildir.
                    if e.kind() == io::ErrorKind::InvalidData {
                        gorev.gunluk.yaz(&format!("! Mesaj reddedildi: {e}"));
                    }
                }
                drop(baglanti);
                acik.fetch_sub(1, Ordering::SeqCst);
            });
        }
    });

    let (kod, sonuc) = bekle.recv_timeout(sure).unwrap_or_else(|_| {
        gorev.gunluk.yaz("! süre limiti doldu.");
        (7, "Süre limiti doldu.".into())
    });
    // Süre dolduğunda model çağrısı hâlâ sürüyor olabilir; kilidi bekleme.
    let (kod, adim, harcama) = match gorev.model.try_lock() {
        Ok(m) => (if m.limit_doldu && kod != 9 { 7 } else { kod }, Some(m.adim), Some(m.harcama)),
        Err(_) => (kod, None, None),
    };
    let kullanim = match (adim, harcama) {
        (Some(a), Some(h)) => format!("adım: {a} | harcama: ${h:.4}"),
        _ => "adım ve harcama bilinmiyor (çağrı sürüyordu)".into(),
    };
    let ozet = format!("{sonuc}\n\nÇıkış kodu: {kod} | {kullanim}");
    std::fs::write(klasor.join("sonuc.txt"), &ozet).map_err(|e| e.to_string())?;
    konsol(format_args!("\n--- Sonuç ---\n{ozet}"));
    son_olay(json!({"olay": "bitti", "kod": kod, "sonuc": sonuc, "adim": adim, "harcama": harcama}));
    Ok(kod)
}

fn main() {
    std::process::exit(calistir().unwrap_or_else(|e| {
        if json_mu() {
            son_olay(json!({"olay": "hata", "metin": e}));
        } else {
            eprintln!("HATA: {e}");
        }
        1
    }))
}
