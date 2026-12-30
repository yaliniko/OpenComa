//! Ekrana ve görev klasörüne yazılan kayıtlar. stdout'a yazan tek yer burasıdır.
//!
//! OPENCOMA_JSON=1 ise stdout'a yalnızca satır başına bir JSON olay yazılır. Arayüz soruları yalnızca bu
//! olaylardan anlar; VM'in yazdığı metin bir olayın içinde kalır, soru gibi görünemez.
use serde_json::{Value, json};
use std::collections::HashSet;
use std::fmt::Display;
use std::fs::{File, OpenOptions};
use std::io::{self, Write};
use std::path::Path;
use std::sync::{LazyLock, Mutex};
use std::time::Instant;

pub fn json_mu() -> bool {
    static JSON: LazyLock<bool> = LazyLock::new(|| std::env::var_os("OPENCOMA_JSON").is_some_and(|v| v == "1"));
    *JSON
}

/// println! yerine: okuyan kapanmışsa panik olmaz.
fn bas(satir: impl Display) {
    let _ = writeln!(io::stdout().lock(), "{satir}");
}

/// Yalnızca JSON modunda yazılır.
pub fn olay(v: Value) {
    if json_mu() {
        bas(v);
    }
}

/// Yalnızca konsolda görünür.
pub fn konsol(metin: impl Display) {
    if !json_mu() {
        bas(metin);
    }
}

/// Son satır: başka bir iş parçacığı ardından yazamasın diye stdout kilitli bırakılır.
pub fn son_olay(v: Value) {
    olay(v);
    std::mem::forget(io::stdout().lock());
}

pub struct Gunluk {
    ana: Mutex<File>,
    ag: Mutex<File>,
    basla: Instant,
    gosterilen: Mutex<HashSet<String>>,
}

/// VM'den gelen metin terminali yönetemesin diye kontrol karakterlerini atar.
pub fn temizle(metin: &str) -> String {
    metin.chars().filter(|c| matches!(c, '\n' | '\t') || !c.is_control()).collect()
}

pub fn kisalt(metin: &str, uzunluk: usize) -> String {
    let temiz = temizle(metin);
    match temiz.char_indices().nth(uzunluk) {
        Some((i, _)) => format!("{} ...", &temiz[..i]),
        None => temiz,
    }
}

impl Gunluk {
    pub fn ac(klasor: &Path) -> io::Result<Self> {
        let dosya = |ad| OpenOptions::new().create(true).append(true).open(klasor.join(ad)).map(Mutex::new);
        Ok(Gunluk { ana: dosya("gunluk.txt")?, ag: dosya("ag.txt")?, basla: Instant::now(), gosterilen: Mutex::default() })
    }

    pub fn yaz(&self, satir: &str) {
        olay(json!({"olay": "gunluk", "metin": satir}));
        konsol(satir);
        let _ = writeln!(self.ana.lock().unwrap(), "[{:.1}s] {satir}", self.basla.elapsed().as_secs_f32());
    }

    /// Ağ kararları çok sık olduğundan yalnızca engeller, onlar da birer kez ekrana yazılır.
    pub fn ag(&self, satir: &str) {
        let mut gosterilen = self.gosterilen.lock().unwrap();
        if !satir.starts_with("izin") && gosterilen.len() < 200 && gosterilen.insert(satir.into()) {
            olay(json!({"olay": "ag", "metin": satir}));
            konsol(format_args!("! ağ: {satir}"));
        }
        drop(gosterilen);
        let _ = writeln!(self.ag.lock().unwrap(), "[{:.1}s] {satir}", self.basla.elapsed().as_secs_f32());
    }
}
