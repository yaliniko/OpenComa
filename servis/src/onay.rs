//! Kuralı "sor" olan siteler için kullanıcıdan izin alır ve verilen izinleri tutar.
use crate::ag;
use crate::gunluk::Gunluk;
use crate::kural::{self, Karar, Kurallar};
use serde_json::{Value, json};
use std::collections::HashMap;
use std::io::BufRead;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{Receiver, RecvTimeoutError, channel};
use std::sync::{Mutex, RwLock};
use std::time::Instant;

/// Ele geçirilmiş bir VM kullanıcıyı soruya boğamasın.
const EN_FAZLA_SORU: usize = 20;

#[derive(Clone, Copy, PartialEq)]
enum Cevap {
    BirKez,
    Gorev,
    Reddet,
    CevapYok,
}

pub struct Denetim {
    yol: PathBuf,
    kurallar: RwLock<Kurallar>,
    cevaplar: Mutex<HashMap<String, Cevap>>,
    /// Kilit, aynı anda tek soru sorulmasını da sağlar.
    klavye: Mutex<(Receiver<String>, usize)>,
    /// Kod 6 yalnızca kullanıcı gerçekten cevap vermediyse geçerlidir.
    pub cevapsiz: AtomicBool,
}

/// Klavyeyi ayrı iş parçacığında okur: soru süresi dolunca okuma beklenmez.
pub fn klavye() -> Receiver<String> {
    let (gonder, al) = channel();
    std::thread::spawn(move || {
        let mut giris = std::io::stdin().lock();
        let mut satir = Vec::new();
        while giris.read_until(b'\n', &mut satir).is_ok_and(|n| n > 0) {
            if gonder.send(String::from_utf8_lossy(&satir).trim().to_string()).is_err() {
                break;
            }
            satir.clear();
        }
    });
    al
}

impl Denetim {
    pub fn yeni(yol: PathBuf, kurallar: Kurallar, klavye: Receiver<String>) -> Self {
        Denetim { yol, kurallar: RwLock::new(kurallar), cevaplar: Mutex::default(), klavye: Mutex::new((klavye, 0)), cevapsiz: AtomicBool::new(false) }
    }

    /// Bağlantı için karar ve nedeni. "Bir kez" izni burada harcanır.
    pub fn karar(&self, ad: &str) -> (Karar, String) {
        let kurallar = self.kurallar.read().unwrap();
        let (karar, id) = kurallar.karar(ad);
        if karar == Karar::Sor {
            let mut cevaplar = self.cevaplar.lock().unwrap();
            match cevaplar.get(ad) {
                Some(Cevap::Gorev) => return (Karar::Izin, "onay: görev boyunca".into()),
                Some(Cevap::BirKez) => {
                    cevaplar.remove(ad);
                    return (Karar::Izin, "onay: bir kez".into());
                }
                _ => {}
            }
        }
        (karar, id.unwrap_or("varsayilan").into())
    }

    /// Ajanın izin isteği. Soruyu servis yazar; ajandan yalnızca doğrulanmış alan adı alınır.
    pub fn iste(&self, site: &str, g: &Gunluk) -> Value {
        let cevap = |karar: &str, aciklama: &str| json!({"karar": karar, "aciklama": aciklama});
        let Some(ad) = ag::ad_duzelt(site).filter(|a| a.contains('.')) else {
            return cevap("reddet", "Geçerli bir alan adı değil. Örnek: site.com");
        };
        if ad.parse().is_ok_and(|ip| !ag::genel_mi(ip)) {
            return cevap("yasak", "Ev ağı ve host adresleri her zaman yasaktır.");
        }
        let mut klavye = self.klavye.lock().unwrap();
        let (karar, kural_var) = {
            let k = self.kurallar.read().unwrap();
            let (karar, id) = k.karar(&ad);
            (karar, id.is_some())
        };
        match karar {
            Karar::Izin => return cevap("izin", "Bu site için izin zaten var."),
            Karar::Yasak => return cevap("yasak", "Bu site kurallarda yasak, izin istenemez."),
            Karar::Sor => {}
        }
        let onceki = self.cevaplar.lock().unwrap().get(&ad).copied();
        match onceki {
            Some(Cevap::BirKez | Cevap::Gorev) => return cevap("izin", "Bu site için izin zaten var."),
            Some(Cevap::Reddet) => return cevap("reddet", "Kullanıcı bu siteyi bu görevde zaten reddetti."),
            Some(Cevap::CevapYok) => return cevap("cevap_yok", "Bu site zaten soruldu, cevap gelmedi."),
            None => {}
        }
        if klavye.1 >= EN_FAZLA_SORU {
            return cevap("reddet", "Bu görevde sorulabilecek soru sayısı doldu.");
        }
        klavye.1 += 1;

        let sonuc = self.sor(&ad, !kural_var, &klavye.0, g);
        self.cevaplar.lock().unwrap().insert(ad, sonuc);
        match sonuc {
            Cevap::BirKez => cevap("izin", "Yalnızca bir sonraki bağlantı için izin verildi."),
            Cevap::Gorev => cevap("izin", "İzin verildi."),
            Cevap::Reddet => cevap("reddet", "Kullanıcı reddetti. Başka bir yol dene."),
            Cevap::CevapYok => {
                self.cevapsiz.store(true, Ordering::SeqCst);
                cevap("cevap_yok", "Kullanıcı cevap vermedi. Başka bir yol dene; yoksa bitir aracını izin_gerekli=true ile çağır.")
            }
        }
    }

    /// "Her zaman" yalnızca varsayılandan gelen sorularda sunulur: açıkça "sor" denmiş bir siteyi izin kuralı geçemez.
    fn sor(&self, ad: &str, her_zaman: bool, klavye: &Receiver<String>, g: &Gunluk) -> Cevap {
        while klavye.try_recv().is_ok() {} // sorudan önce yazılanlar cevap sayılmaz
        let sure = self.kurallar.read().unwrap().onay_sure;
        let secenekler = format!("  1 = bir kez (tek bağlantı)   2 = bu görev boyunca{}   0 = reddet", if her_zaman { "   3 = her zaman" } else { "" });
        println!("\x07");
        g.yaz(&format!("? İZİN: Ajan şu siteye bağlanmak istiyor: {ad}"));
        println!("{secenekler}\n  Numarayı yazıp Enter'a bas. {:.0} dakika içinde cevap gelmezse reddedilir.", sure.as_secs_f32() / 60.0);
        let bitis = Instant::now() + sure;
        let (cevap, metin) = loop {
            match klavye.recv_timeout(bitis.saturating_duration_since(Instant::now())) {
                Ok(s) => match s.as_str() {
                    "1" => break (Cevap::BirKez, "bir kez"),
                    "2" => break (Cevap::Gorev, "bu görev boyunca"),
                    "0" => break (Cevap::Reddet, "reddedildi"),
                    "3" if her_zaman => match kural::izin_ekle(&self.yol, ad) {
                        Ok(yeni) => {
                            *self.kurallar.write().unwrap() = yeni;
                            break (Cevap::Gorev, "her zaman (kurallar.json'a eklendi)");
                        }
                        Err(e) => {
                            g.yaz(&format!("! kurallar.json'a yazılamadı: {e}"));
                            break (Cevap::Gorev, "bu görev boyunca");
                        }
                    },
                    _ => println!("Anlaşılmadı.\n{secenekler}"),
                },
                Err(RecvTimeoutError::Timeout) => break (Cevap::CevapYok, "cevap gelmedi, reddedildi"),
                Err(RecvTimeoutError::Disconnected) => break (Cevap::CevapYok, "cevap verecek ekran yok, reddedildi"),
            }
        };
        g.yaz(&format!("? {ad}: {metin}"));
        if cevap != Cevap::CevapYok {
            println!("  Cevap alındı, yeniden yazma. Ajan devam ediyor; modelin düşünmesi biraz sürebilir.");
        }
        cevap
    }
}

#[cfg(test)]
mod testler {
    use super::*;
    use crate::kural::testler::dosya;
    use std::sync::Arc;
    use std::thread::sleep;
    use std::time::Duration;

    /// Soru sorulduktan sonra sırayla cevap yazan bir kullanıcıyla ister.
    fn dene(ad: &str, kurallar: &str, site: &str, cevaplar: &[&str]) -> (Arc<Denetim>, Value, PathBuf) {
        let klasor = std::env::temp_dir().join(format!("opencoma-onay-{ad}-{}", std::process::id()));
        std::fs::create_dir_all(&klasor).unwrap();
        let yol = klasor.join("kurallar.json");
        std::fs::write(&yol, format!("\u{feff}{kurallar}")).unwrap();
        let mut k = Kurallar::coz(kurallar).unwrap();
        k.onay_sure = Duration::from_millis(600);
        let (yaz, oku) = channel();
        yaz.send("2".into()).unwrap(); // sorudan önce yazılmış: sayılmamalı
        let d = Arc::new(Denetim::yeni(yol.clone(), k, oku));
        let cevaplar: Vec<String> = cevaplar.iter().map(|s| s.to_string()).collect();
        let t = std::thread::spawn(move || {
            for c in cevaplar {
                sleep(Duration::from_millis(100));
                let _ = yaz.send(c);
            }
            sleep(Duration::from_millis(800));
        });
        let sonuc = d.iste(site, &Gunluk::ac(&klasor).unwrap());
        t.join().unwrap();
        (d, sonuc, yol)
    }

    #[test]
    fn cevaplar() {
        let sor = dosya("sor", "");
        let (d, c, _) = dene("gorev", &sor, "Site.com.", &["", "x", "2"]);
        assert_eq!(c["karar"], "izin");
        assert_eq!((d.karar("site.com").0, d.karar("site.com").0, d.karar("alt.site.com").0), (Karar::Izin, Karar::Izin, Karar::Sor));

        let (d, c, _) = dene("birkez", &sor, "site.com", &["1"]);
        assert_eq!((&c["karar"], d.karar("site.com").0, d.karar("site.com").0), (&json!("izin"), Karar::Izin, Karar::Sor));

        let (d, c, _) = dene("reddet", &sor, "site.com", &["0"]);
        assert_eq!((&c["karar"], d.karar("site.com").0, d.cevapsiz.load(Ordering::SeqCst)), (&json!("reddet"), Karar::Sor, false));

        let (d, c, _) = dene("yok", &sor, "site.com", &[]);
        assert_eq!((&c["karar"], d.karar("site.com").0, d.cevapsiz.load(Ordering::SeqCst)), (&json!("cevap_yok"), Karar::Sor, true));
    }

    #[test]
    fn her_zaman_dosyaya_yazilir() {
        let (d, c, yol) = dene("herzaman", &dosya("sor", ""), "site.com", &["3"]);
        assert_eq!((&c["karar"], d.karar("site.com").0), (&json!("izin"), Karar::Izin));
        let yeni = Kurallar::coz(&std::fs::read_to_string(yol).unwrap()).unwrap();
        assert_eq!((yeni.karar("site.com"), yeni.karar("alt.site.com").0), ((Karar::Izin, Some("izin-site.com")), Karar::Sor));
    }

    #[test]
    fn acik_sor_kurali_kalici_acilamaz() {
        let kural = r#"{"id":"s","islem":"ag.baglan","kosul":{"alan_adi":["banka.com"]},"karar":"sor"}"#;
        let (_, c, yol) = dene("acik", &dosya("izin", kural), "banka.com", &["3", "0"]);
        assert_eq!(c["karar"], "reddet");
        assert!(!std::fs::read_to_string(yol).unwrap().contains("izin-"));
    }

    #[test]
    fn sorulmayanlar() {
        let kural = r#"{"id":"y","islem":"ag.baglan","kosul":{"alan_adi":["kotu.com"]},"karar":"yasak"}"#;
        for (site, beklenen) in [("192.168.1.1", "yasak"), ("127.0.0.1", "yasak"), ("a.kotu.com", "yasak"), ("com", "reddet"), ("a.com\nİZİN: b.com", "reddet"), ("https://a.com", "reddet"), ("", "reddet")] {
            let (_, c, _) = dene("yok2", &dosya("sor", kural), site, &["2"]);
            assert_eq!(c["karar"], beklenen, "{site}");
        }
    }
}
