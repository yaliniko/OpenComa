//! kurallar.json: hangi siteye izin var, hangisi yasak, hangisi kullanıcıya sorulur.
//! Tanınmayan alan hata sayılır: yanlış yazılmış bir koşul, kuralı "her site" anlamına getirebilir.
use crate::ag;
use serde_json::{Map, Value, json};
use std::path::{Path, PathBuf};
use std::time::Duration;

#[derive(Clone, Copy, PartialEq, PartialOrd, Debug)]
pub enum Karar {
    // Sıra önceliktir: birden çok kural uyarsa en büyüğü geçerlidir.
    Izin,
    Sor,
    Yasak,
}

/// Birden çok kural yazmadan izin verilebilecek paket depoları.
const PAKETLER: [(&str, &[&str]); 3] = [
    ("apt", &["deb.debian.org", "security.debian.org"]),
    ("pip", &["pypi.org", "files.pythonhosted.org"]),
    ("npm", &["registry.npmjs.org"]),
];

const LIMITLER: [&str; 4] = ["sure_dk", "adim", "harcama_usd", "cikti_mb"];

#[derive(Debug)]
struct Kural {
    id: String,
    /// None: her site. Some: (kendisi ve alt alan adları, yalnızca kendisi).
    kosul: Option<(Vec<String>, Vec<String>)>,
    karar: Karar,
}

impl Kural {
    fn uyar(&self, ad: &str) -> bool {
        self.kosul.as_ref().is_none_or(|(alt, tam)| {
            tam.iter().any(|t| t == ad) || alt.iter().any(|a| ad.strip_suffix(a.as_str()).is_some_and(|on| on.is_empty() || on.ends_with('.')))
        })
    }
}

#[derive(Debug)]
pub struct Kurallar {
    varsayilan: Karar,
    liste: Vec<Kural>,
    pub limitler: Value,
    pub onay_sure: Duration,
}

fn nesne<'a>(v: &'a Value, yer: &str, alanlar: &[&str]) -> Result<&'a Map<String, Value>, String> {
    let n = v.as_object().ok_or(format!("{yer}: {{...}} olmalı"))?;
    match n.keys().find(|k| !alanlar.contains(&k.as_str())) {
        Some(k) => Err(format!("{yer}: bilinmeyen alan '{k}'")),
        None => Ok(n),
    }
}

fn karar_coz(v: &Value, yer: &str) -> Result<Karar, String> {
    match v.as_str() {
        Some("izin") => Ok(Karar::Izin),
        Some("sor") => Ok(Karar::Sor),
        Some("yasak") => Ok(Karar::Yasak),
        _ => Err(format!("{yer}: izin, sor veya yasak olmalı")),
    }
}

fn metinler<'a>(v: &'a Value, yer: &str) -> Result<Vec<&'a str>, String> {
    let liste: Option<Vec<&str>> = v.as_array().and_then(|d| d.iter().map(Value::as_str).collect());
    liste.filter(|l| !l.is_empty()).ok_or(format!("{yer}: boş olmayan bir metin listesi olmalı"))
}

fn kosul_coz(v: &Value, yer: &str) -> Result<(Vec<String>, Vec<String>), String> {
    let n = nesne(v, yer, &["alan_adi", "tam_alan_adi", "paket"])?;
    if n.is_empty() {
        return Err(format!("{yer}: kosul boş; her site için kosul alanını sil"));
    }
    let adlar = |alan: &str| -> Result<Vec<String>, String> {
        let Some(v) = n.get(alan) else { return Ok(vec![]) };
        let yer = format!("{yer}.{alan}");
        metinler(v, &yer)?.into_iter().map(|a| ag::ad_duzelt(a).ok_or(format!("{yer}: '{a}' alan adı değil (örnek: site.com)"))).collect()
    };
    let (alt, mut tam) = (adlar("alan_adi")?, adlar("tam_alan_adi")?);
    if let Some(v) = n.get("paket") {
        for p in metinler(v, &format!("{yer}.paket"))? {
            let (_, siteler) = PAKETLER.iter().find(|(ad, _)| *ad == p).ok_or(format!("{yer}.paket: '{p}' yok (apt, pip, npm)"))?;
            tam.extend(siteler.iter().map(|s| s.to_string()));
        }
    }
    Ok((alt, tam))
}

impl Kurallar {
    pub fn coz(metin: &str) -> Result<Self, String> {
        let v: Value = serde_json::from_str(metin.trim_start_matches('\u{feff}')).map_err(|e| e.to_string())?;
        let n = nesne(&v, "dosya", &["surum", "varsayilan", "limitler", "kurallar", "onay"])?;
        if v["surum"] != 1 {
            return Err("surum: 1 olmalı".into());
        }
        let mut liste: Vec<Kural> = vec![];
        for (i, k) in v["kurallar"].as_array().ok_or("kurallar: liste olmalı")?.iter().enumerate() {
            let yer = format!("kurallar[{i}]");
            let alanlar = nesne(k, &yer, &["id", "islem", "kosul", "karar"])?;
            let id = k["id"].as_str().filter(|s| !s.is_empty()).ok_or(format!("{yer}: id eksik"))?;
            if liste.iter().any(|k| k.id == id) {
                return Err(format!("{yer}: '{id}' kimliği iki kez kullanılmış"));
            }
            if k["islem"] != "ag.baglan" {
                return Err(format!("{yer}: islem yalnızca 'ag.baglan' olabilir"));
            }
            let kosul = alanlar.get("kosul").map(|v| kosul_coz(v, &yer)).transpose()?;
            liste.push(Kural { id: id.into(), kosul, karar: karar_coz(&k["karar"], &format!("{yer}.karar"))? });
        }
        let limitler = nesne(n.get("limitler").unwrap_or(&Value::Null), "limitler", &LIMITLER)?;
        for ad in LIMITLER {
            limitler.get(ad).and_then(Value::as_f64).filter(|s| (0.0..=1e6).contains(s)).ok_or(format!("limitler.{ad}: eksik veya geçersiz sayı"))?;
        }
        nesne(n.get("onay").unwrap_or(&Value::Null), "onay", &["sure_dk", "cevap_yoksa"])?;
        if v["onay"]["cevap_yoksa"] != "reddet" {
            return Err("onay.cevap_yoksa: yalnızca 'reddet' olabilir".into());
        }
        let onay_dk = v["onay"]["sure_dk"].as_f64().filter(|s| (0.0..=1440.0).contains(s)).ok_or("onay.sure_dk: 0-1440 arası sayı olmalı")?;
        Ok(Kurallar {
            varsayilan: karar_coz(&v["varsayilan"], "varsayilan")?,
            liste,
            limitler: v["limitler"].clone(),
            onay_sure: Duration::from_secs_f64(onay_dk * 60.0),
        })
    }

    /// Kararı ve onu veren kuralın kimliğini döndürür. Hiçbiri uymazsa kimlik None'dır.
    pub fn karar(&self, ad: &str) -> (Karar, Option<&str>) {
        let mut sonuc = None;
        for k in self.liste.iter().filter(|k| k.uyar(ad)) {
            if sonuc.is_none_or(|(karar, _)| k.karar > karar) {
                sonuc = Some((k.karar, k.id.as_str()));
            }
        }
        sonuc.map_or((self.varsayilan, None), |(k, id)| (k, Some(id)))
    }
}

/// "Her zaman" cevabını dosyaya yazar. Dosya görev sırasında elle değişmiş olabilir, bu yüzden yeniden okunur.
pub fn izin_ekle(yol: &Path, ad: &str) -> Result<Kurallar, String> {
    let metin = std::fs::read_to_string(yol).map_err(|e| e.to_string())?;
    Kurallar::coz(&metin)?;
    let mut v: Value = serde_json::from_str(metin.trim_start_matches('\u{feff}')).map_err(|e| e.to_string())?;
    v["kurallar"].as_array_mut().unwrap().push(json!({"id": format!("izin-{ad}"), "islem": "ag.baglan", "kosul": {"tam_alan_adi": [ad]}, "karar": "izin"}));
    let yeni = serde_json::to_string_pretty(&v).unwrap() + "\n";
    let kurallar = Kurallar::coz(&yeni)?;
    let gecici = PathBuf::from(format!("{}.yeni", yol.display()));
    std::fs::write(&gecici, yeni).and_then(|_| std::fs::rename(&gecici, yol)).map_err(|e| e.to_string())?;
    Ok(kurallar)
}

#[cfg(test)]
pub mod testler {
    use super::*;

    pub fn dosya(varsayilan: &str, kurallar: &str) -> String {
        format!(r#"{{"surum":1,"varsayilan":"{varsayilan}","limitler":{{"sure_dk":1,"adim":1,"harcama_usd":1,"cikti_mb":1}},"kurallar":[{kurallar}],"onay":{{"sure_dk":15,"cevap_yoksa":"reddet"}}}}"#)
    }
    fn kural(id: &str, kosul: &str, karar: &str) -> String {
        format!(r#"{{"id":"{id}","islem":"ag.baglan"{kosul},"karar":"{karar}"}}"#)
    }

    #[test]
    fn oncelik_ve_eslesme() {
        let k = Kurallar::coz(&dosya("sor", &[kural("net", "", "izin"), kural("y", r#","kosul":{"alan_adi":["Kotu.com"]}"#, "yasak"), kural("s", r#","kosul":{"alan_adi":["a.kotu.com","banka.com"]}"#, "sor")].join(","))).unwrap();
        assert_eq!(k.karar("site.com"), (Karar::Izin, Some("net")));
        assert_eq!(k.karar("banka.com"), (Karar::Sor, Some("s")));
        for ad in ["kotu.com", "www.kotu.com", "a.kotu.com"] {
            assert_eq!(k.karar(ad), (Karar::Yasak, Some("y")), "{ad}");
        }
        assert_eq!(k.karar("cokkotu.com").0, Karar::Izin);
        assert_eq!(k.karar("kotu.com.tr").0, Karar::Izin);
    }

    #[test]
    fn siki_mod_ve_paketler() {
        let k = Kurallar::coz(&dosya("sor", &[kural("p", r#","kosul":{"paket":["apt","pip"]}"#, "izin"), kural("t", r#","kosul":{"tam_alan_adi":["github.io"]}"#, "izin")].join(","))).unwrap();
        assert_eq!(k.karar("pypi.org"), (Karar::Izin, Some("p")));
        assert_eq!(k.karar("github.io").0, Karar::Izin);
        for ad in ["registry.npmjs.org", "x.pypi.org", "saldirgan.github.io", "site.com"] {
            assert_eq!(k.karar(ad), (Karar::Sor, None), "{ad}");
        }
    }

    #[test]
    fn bozuk_dosya_reddedilir() {
        let k = |kosul: &str| dosya("sor", &kural("a", kosul, "izin"));
        for (metin, hata) in [
            ("{".into(), ""),
            (dosya("belki", ""), "varsayilan"),
            (k(r#","kosul":{"alan_ad":["a.com"]}"#), "alan_ad"),
            (k(r#","kosul":{}"#), "boş"),
            (k(r#","kosul":{"alan_adi":[]}"#), "alan_adi"),
            (k(r#","kosul":{"alan_adi":["https://a.com/"]}"#), "alan adı değil"),
            (k(r#","kosul":{"alan_adi":["*.a.com"]}"#), "alan adı değil"),
            (k(r#","kosul":{"paket":["cargo"]}"#), "cargo"),
            (k(r#","kosu":{}"#), "kosu"),
            (dosya("sor", &[kural("a", "", "izin"), kural("a", "", "yasak")].join(",")), "iki kez"),
            (dosya("sor", "").replace("\"surum\":1", "\"surum\":2"), "surum"),
            (dosya("sor", "").replace("reddet", "izin"), "cevap_yoksa"),
            (dosya("sor", "").replace("\"adim\":1", "\"adm\":1"), "adm"),
            (dosya("sor", "").replace("\"adim\":1", "\"adim\":-1"), "adim"),
        ] {
            let e = Kurallar::coz(&metin).expect_err(&metin);
            assert!(e.contains(hata), "{metin} → {e}");
        }
    }

    #[test]
    fn proje_dosyasi_gecerli() {
        let k = Kurallar::coz(include_str!("../../kurallar.json")).unwrap();
        assert_eq!(k.karar("pypi.org").0, Karar::Izin);
    }
}
