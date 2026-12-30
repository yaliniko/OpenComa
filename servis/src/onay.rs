//! Kuralı "sor" olan siteler için kullanıcıdan izin alır ve verilen izinleri tutar.
use crate::ag;
use crate::gunluk::{Gunluk, konsol, olay};
use crate::kural::{self, Karar, Kurallar};
use serde_json::{Value, json};
use std::collections::HashMap;
use std::io::BufRead;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{Receiver, RecvTimeoutError, Sender, channel};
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
    /// Sorular olay olarak gider, cevaplar soru numaralı JSON satırı olarak gelir.
    pub json: bool,
}

/// JSON cevabını konsoldaki numarasına çevirir. Açık soruya ait değilse None.
fn json_cevap(satir: &str, no: usize) -> Option<&'static str> {
    let v: Value = serde_json::from_str(satir).ok()?;
    if v["no"].as_u64() != Some(no as u64) {
        return None;
    }
    match v["cevap"].as_str()? {
        "bir_kez" => Some("1"),
        "gorev" => Some("2"),
        "her_zaman" => Some("3"),
        "reddet" => Some("0"),
        _ => None,
    }
}

/// Klavyeyi ayrı iş parçacığında okur: soru süresi dolunca okuma beklenmez.
/// `iptal` verilirse (JSON modu) iptal satırı veya girişin kapanması (arayüz öldü) görevi kod 9 ile bitirir.
pub fn klavye(iptal: Option<Sender<(i32, String)>>) -> Receiver<String> {
    let (gonder, al) = channel();
    std::thread::spawn(move || {
        let mut giris = std::io::stdin().lock();
        let mut satir = Vec::new();
        while giris.read_until(b'\n', &mut satir).is_ok_and(|n| n > 0) {
            let metin = String::from_utf8_lossy(&satir).trim().to_string();
            if iptal.is_some() && serde_json::from_str::<Value>(&metin).is_ok_and(|v| v["iptal"] == true) {
                break;
            }
            if gonder.send(metin).is_err() {
                break;
            }
            satir.clear();
        }
        if let Some(iptal) = iptal {
            let _ = iptal.send((9, "Görev iptal edildi.".into()));
            // `gonder` bırakılırsa açık soru "cevap gelmedi" diye sonuçlanır.
            loop {
                std::thread::park();
            }
        }
    });
    al
}

impl Denetim {
    pub fn yeni(yol: PathBuf, kurallar: Kurallar, klavye: Receiver<String>) -> Self {
        Denetim { yol, kurallar: RwLock::new(kurallar), cevaplar: Mutex::default(), klavye: Mutex::new((klavye, 0)), cevapsiz: AtomicBool::new(false), json: false }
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

        let sonuc = self.sor(klavye.1, &ad, !kural_var, &klavye.0, g);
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
    fn sor(&self, no: usize, ad: &str, her_zaman: bool, klavye: &Receiver<String>, g: &Gunluk) -> Cevap {
        while klavye.try_recv().is_ok() {} // sorudan önce yazılanlar cevap sayılmaz
        let sure = self.kurallar.read().unwrap().onay_sure;
        let secenekler = format!("  1 = bir kez (tek bağlantı)   2 = bu görev boyunca{}   0 = reddet", if her_zaman { "   3 = her zaman" } else { "" });
        konsol("\x07");
        g.yaz(&format!("? İZİN: Ajan şu siteye bağlanmak istiyor: {ad}"));
        konsol(format_args!("{secenekler}\n  Numarayı yazıp Enter'a bas. {:.0} dakika içinde cevap gelmezse reddedilir.", sure.as_secs_f32() / 60.0));
        if self.json {
            olay(json!({"olay": "izin", "no": no, "site": ad, "her_zaman": her_zaman, "sure_sn": sure.as_secs()}));
        }
        let bitis = Instant::now() + sure;
        let (cevap, metin) = loop {
            match klavye.recv_timeout(bitis.saturating_duration_since(Instant::now())) {
                Ok(s) => match if self.json { json_cevap(&s, no).unwrap_or_default() } else { s.as_str() } {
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
                    _ => konsol(format_args!("Anlaşılmadı.\n{secenekler}")),
                },
                Err(RecvTimeoutError::Timeout) => break (Cevap::CevapYok, "cevap gelmedi, reddedildi"),
                Err(RecvTimeoutError::Disconnected) => break (Cevap::CevapYok, "cevap verecek ekran yok, reddedildi"),
            }
        };
        g.yaz(&format!("? {ad}: {metin}"));
        if self.json {
            olay(json!({"olay": "izin_bitti", "no": no, "sonuc": metin}));
        }
        if cevap != Cevap::CevapYok {
            konsol("  Cevap alındı, yeniden yazma. Ajan devam ediyor; modelin düşünmesi biraz sürebilir.");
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
        dene_mod(false, "2", ad, kurallar, site, cevaplar)
    }

    fn dene_mod(json: bool, onceden: &str, ad: &str, kurallar: &str, site: &str, cevaplar: &[&str]) -> (Arc<Denetim>, Value, PathBuf) {
        let klasor = std::env::temp_dir().join(format!("opencoma-onay-{ad}-{}", std::process::id()));
        std::fs::create_dir_all(&klasor).unwrap();
        let yol = klasor.join("kurallar.json");
        std::fs::write(&yol, format!("\u{feff}{kurallar}")).unwrap();
        let mut k = Kurallar::coz(kurallar).unwrap();
        k.onay_sure = Duration::from_millis(600);
        let (yaz, oku) = channel();
        yaz.send(onceden.into()).unwrap(); // sorudan önce yazılmış: sayılmamalı
        let mut d = Denetim::yeni(yol.clone(), k, oku);
        d.json = json;
        let d = Arc::new(d);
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

    const BIR_KEZ: &str = r#"{"no":1,"cevap":"bir_kez"}"#;
    const HER_ZAMAN: &str = r#"{"no":1,"cevap":"her_zaman"}"#;
    const REDDET: &str = r#"{"no":1,"cevap":"reddet"}"#;

    #[test]
    fn json_yanlis_numara_sayilmaz() {
        let yanlis = [r#"{"no":2,"cevap":"gorev"}"#, r#"{"no":0,"cevap":"gorev"}"#, r#"{"no":"1","cevap":"gorev"}"#, r#"{"cevap":"gorev"}"#, "2", "{bozuk"];
        let (d, c, _) = dene_mod(true, "", "jyanlis", &dosya("sor", ""), "site.com", &yanlis);
        assert_eq!((&c["karar"], d.karar("site.com").0), (&json!("cevap_yok"), Karar::Sor));
        let (_, c, _) = dene_mod(true, "", "jdogru", &dosya("sor", ""), "site.com", &[yanlis[0], BIR_KEZ]);
        assert_eq!(c["karar"], "izin");
    }

    #[test]
    fn json_eski_cevap_sayilmaz() {
        let (d, c, _) = dene_mod(true, BIR_KEZ, "jeski", &dosya("sor", ""), "site.com", &[]);
        assert_eq!((&c["karar"], d.karar("site.com").0), (&json!("cevap_yok"), Karar::Sor));
    }

    #[test]
    fn json_sunulmayan_her_zaman_sayilmaz() {
        let kural = r#"{"id":"s","islem":"ag.baglan","kosul":{"alan_adi":["banka.com"]},"karar":"sor"}"#;
        let (_, c, yol) = dene_mod(true, "", "jacik", &dosya("izin", kural), "banka.com", &[HER_ZAMAN, REDDET]);
        assert_eq!(c["karar"], "reddet");
        assert!(!std::fs::read_to_string(yol).unwrap().contains("izin-"));
    }
}
