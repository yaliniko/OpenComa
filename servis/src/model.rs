//! Model API çağrısı ve limitler. VM yalnızca messages ve tools gönderir.
use crate::gunluk::{Gunluk, kisalt};
use serde_json::{Value, json};
use std::collections::VecDeque;
use std::time::{Duration, Instant};

pub struct Ayar {
    pub url: String,
    pub model: String,
    pub giris_usd_1m: f64,
    pub cikis_usd_1m: f64,
    pub cevap_token: u64,
    pub istek_dk: usize,
    pub sure: Duration,
    pub adim: u64,
    pub harcama_usd: f64,
    pub cikti_bayt: u64,
    pub bekleme: Vec<Duration>,
}

impl Ayar {
    pub fn coz(v: &Value) -> Result<Self, String> {
        let metin = |ad: &str| v[ad].as_str().ok_or(format!("ayar.json: '{ad}' eksik"));
        let sayi = |v: &Value, ad: &str| v[ad].as_f64().filter(|s| *s >= 0.0).ok_or(format!("ayar.json: '{ad}' eksik veya geçersiz"));
        let l = &v["limitler"];
        let url = format!("{}/chat/completions", metin("adres")?.trim_end_matches('/'));
        // Düz http yalnızca bu bilgisayardaki test sunucusu için.
        if !url.starts_with("https://") && !url.starts_with("http://localhost:") {
            return Err("ayar.json: 'adres' https olmalı".into());
        }
        Ok(Ayar {
            url,
            model: metin("model")?.into(),
            giris_usd_1m: sayi(v, "giris_usd_1m")?,
            cikis_usd_1m: sayi(v, "cikis_usd_1m")?,
            cevap_token: sayi(v, "cevap_token")? as u64,
            istek_dk: (sayi(v, "istek_dk")? as usize).max(1),
            sure: Duration::from_secs_f64(sayi(l, "sure_dk")? * 60.0),
            adim: sayi(l, "adim")? as u64,
            harcama_usd: sayi(l, "harcama_usd")?,
            cikti_bayt: sayi(l, "cikti_mb")? as u64 * 1024 * 1024,
            bekleme: [5, 15, 30].map(Duration::from_secs).into(),
        })
    }
}

pub struct Model {
    ayar: Ayar,
    anahtar: String,
    http: ureq::Agent,
    bitis: Instant,
    istekler: VecDeque<Instant>,
    pub adim: u64,
    pub harcama: f64,
    pub limit_doldu: bool,
}

impl Model {
    pub fn yeni(ayar: Ayar, anahtar: String) -> Self {
        // Yönlendirme izlenmez: anahtar başka bir adrese taşınamaz.
        let http = ureq::Agent::config_builder().max_redirects(0).max_redirects_will_error(false).http_status_as_error(false).proxy(None).build().into();
        let bitis = Instant::now() + ayar.sure;
        Model { ayar, anahtar, http, bitis, istekler: VecDeque::new(), adim: 0, harcama: 0.0, limit_doldu: false }
    }

    fn ucret(&self, giris: u64, cikis: u64) -> f64 {
        (giris as f64 * self.ayar.giris_usd_1m + cikis as f64 * self.ayar.cikis_usd_1m) / 1e6
    }

    fn limit(&mut self, ad: &str, g: &Gunluk) -> Value {
        self.limit_doldu = true;
        g.yaz(&format!("! {ad} limiti doldu."));
        json!({"tamam": false, "kod": 7, "hata": format!("{ad} limiti doldu")})
    }

    /// Süre yetiyorsa bekler, yetmiyorsa false döner.
    fn bekle(&self, sure: Duration) -> bool {
        let yeter = Instant::now() + sure < self.bitis;
        if yeter {
            std::thread::sleep(sure);
        }
        yeter
    }

    pub fn cagir(&mut self, mesaj: &Value, g: &Gunluk) -> Value {
        let (Some(mesajlar), Some(araclar)) = (mesaj["messages"].as_array(), mesaj["tools"].as_array()) else {
            return json!({"tamam": false, "kod": 5, "hata": "messages ve tools dizi olmalı"});
        };
        let govde = json!({"model": self.ayar.model, "messages": mesajlar, "tools": araclar, "max_tokens": self.ayar.cevap_token, "stream": false}).to_string();

        // Çağrıdan önce en kötü durumu hesapla ki limit aşılmasın (3 bayt ~ 1 token, bol pay).
        let tahmin = govde.len() as u64 / 3;
        if self.adim >= self.ayar.adim {
            return self.limit("adım", g);
        }
        if self.harcama + self.ucret(tahmin, self.ayar.cevap_token) > self.ayar.harcama_usd {
            return self.limit("harcama", g);
        }
        self.adim += 1;

        let mut deneme = 0;
        loop {
            if self.istekler.len() >= self.ayar.istek_dk {
                let en_eski = self.istekler.pop_front().unwrap();
                if !self.bekle(Duration::from_secs(60).saturating_sub(en_eski.elapsed())) {
                    return self.limit("süre", g);
                }
            }
            self.istekler.push_back(Instant::now());

            let kalan = self.bitis.saturating_duration_since(Instant::now());
            if kalan.is_zero() {
                return self.limit("süre", g);
            }
            let sonuc = self
                .http
                .post(&self.ayar.url)
                .header("Authorization", format!("Bearer {}", self.anahtar))
                .header("Content-Type", "application/json")
                .config()
                .timeout_global(Some(kalan))
                .build()
                .send(govde.as_bytes())
                .and_then(|mut c| Ok((c.status().as_u16(), c.body_mut().with_config().limit(8 << 20).read_to_string()?)));
            let hata = match sonuc {
                Ok((200, metin)) => return self.cevap(&metin, tahmin),
                Ok((durum, metin)) => {
                    g.yaz(&format!("! Model API hatası {durum}: {}", kisalt(&metin, 300)));
                    let hata = format!("Model API hatası {durum}");
                    if !matches!(durum, 408 | 429 | 500..) {
                        return json!({"tamam": false, "kod": 5, "hata": hata});
                    }
                    hata
                }
                Err(_) if Instant::now() >= self.bitis => return self.limit("süre", g),
                Err(e) => {
                    g.yaz(&format!("! Model API'sine ulaşılamadı: {e}"));
                    "Model API'sine ulaşılamadı".into()
                }
            };
            let Some(sure) = self.ayar.bekleme.get(deneme).copied() else {
                return json!({"tamam": false, "kod": 5, "hata": hata});
            };
            deneme += 1;
            if !self.bekle(sure) {
                return self.limit("süre", g);
            }
        }
    }

    fn cevap(&mut self, metin: &str, tahmin: u64) -> Value {
        let c: Value = serde_json::from_str(metin).unwrap_or_default();
        let k = &c["usage"];
        self.harcama += self.ucret(k["prompt_tokens"].as_u64().unwrap_or(tahmin), k["completion_tokens"].as_u64().unwrap_or(self.ayar.cevap_token));
        let secim = &c["choices"][0];
        if !secim["message"].is_object() {
            return json!({"tamam": false, "kod": 5, "hata": "Model cevabı anlaşılamadı"});
        }
        json!({"tamam": true, "icerik": secim["message"]["content"], "araclar": secim["message"]["tool_calls"], "bitis": secim["finish_reason"]})
    }
}
