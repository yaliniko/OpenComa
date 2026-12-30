//! Ekrana ve görev klasörüne yazılan kayıtlar.
use std::collections::HashSet;
use std::fs::{File, OpenOptions};
use std::io::{self, Write};
use std::path::Path;
use std::sync::Mutex;
use std::time::Instant;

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
        println!("{satir}");
        let _ = writeln!(self.ana.lock().unwrap(), "[{:.1}s] {satir}", self.basla.elapsed().as_secs_f32());
    }

    /// Ağ kararları çok sık olduğundan yalnızca engeller, onlar da birer kez ekrana yazılır.
    pub fn ag(&self, satir: &str) {
        let mut gosterilen = self.gosterilen.lock().unwrap();
        if !satir.starts_with("izin") && gosterilen.len() < 200 && gosterilen.insert(satir.into()) {
            println!("! ağ: {satir}");
        }
        drop(gosterilen);
        let _ = writeln!(self.ag.lock().unwrap(), "[{:.1}s] {satir}", self.basla.elapsed().as_secs_f32());
    }
}
