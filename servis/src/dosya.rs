//! Görev dosyaları: girdi/ VM'e gider, VM'in çıktısı cikti/ içine alınır.
//! Aktarım: bir JSON satırında ad ve boyutlar, ardından dosya içerikleri art arda.
use serde_json::{Value, json};
use std::fs::{self, File};
use std::io::{self, BufRead, Read, Write};
use std::path::{Path, PathBuf};

const EN_FAZLA_DOSYA: usize = 10_000;

/// VM'in verdiği adı, kök klasörün dışına çıkamayan ve Windows'ta geçerli bir yola çevirir.
fn guvenli_yol(ad: &str) -> Option<PathBuf> {
    if ad.is_empty() || ad.len() > 200 {
        return None;
    }
    let mut yol = PathBuf::new();
    for parca in ad.split('/') {
        let govde = parca.split('.').next()?.trim_end().to_ascii_uppercase();
        let ayrilmis = matches!(govde.as_str(), "CON" | "PRN" | "AUX" | "NUL" | "CONIN$" | "CONOUT$")
            || ((govde.starts_with("COM") || govde.starts_with("LPT")) && govde.chars().count() == 4);
        if parca.is_empty() || ayrilmis || parca.ends_with(['.', ' ']) || parca.contains(|c: char| c.is_control() || "\\:<>\"|?*".contains(c)) {
            return None;
        }
        yol.push(parca);
    }
    Some(yol)
}

fn listele(kok: &Path, klasor: &Path, liste: &mut Vec<(String, u64)>) -> io::Result<()> {
    for giris in fs::read_dir(klasor)? {
        let giris = giris?;
        let tur = giris.file_type()?;
        if tur.is_dir() {
            listele(kok, &giris.path(), liste)?;
        } else if tur.is_file() {
            let ad = giris.path().strip_prefix(kok).unwrap().to_string_lossy().replace('\\', "/");
            liste.push((ad, giris.metadata()?.len()));
        }
    }
    Ok(())
}

pub fn gonder(kok: &Path, mut vm: impl Write) -> io::Result<()> {
    let mut liste = Vec::new();
    if kok.is_dir() {
        listele(kok, kok, &mut liste)?;
    }
    let dosyalar: Vec<Value> = liste.iter().map(|(ad, boyut)| json!({"ad": ad, "boyut": boyut})).collect();
    writeln!(vm, "{}", json!({"dosyalar": dosyalar}))?;
    for (ad, boyut) in &liste {
        if io::copy(&mut File::open(kok.join(ad))?.take(*boyut), &mut vm)? != *boyut {
            return Err(io::Error::other(format!("{ad} gönderilirken değişti")));
        }
    }
    Ok(())
}

/// Atlanan dosyaların adlarını döndürür.
pub fn al(kok: &Path, liste: &Value, okuyucu: &mut impl BufRead, sinir: u64) -> io::Result<Vec<String>> {
    let gecersiz = |m: &str| io::Error::new(io::ErrorKind::InvalidData, m.to_string());
    let liste = liste.as_array().filter(|l| l.len() <= EN_FAZLA_DOSYA).ok_or_else(|| gecersiz("çıktı listesi geçersiz veya çok uzun"))?;
    let mut dosyalar = Vec::new();
    let mut toplam = 0u64;
    for d in liste {
        let (Some(ad), Some(boyut)) = (d["ad"].as_str(), d["boyut"].as_u64()) else {
            return Err(gecersiz("çıktı listesi geçersiz"));
        };
        toplam = toplam.saturating_add(boyut);
        dosyalar.push((ad, boyut));
    }
    if toplam > sinir {
        return Err(gecersiz("çıktı boyutu sınırı aşıyor"));
    }
    let mut atlanan = Vec::new();
    for (ad, boyut) in dosyalar {
        let mut icerik = okuyucu.take(boyut);
        // create_new: aynı ada iki kez yazılamaz (Windows büyük/küçük harf ayırmaz).
        let hedef = guvenli_yol(ad).and_then(|y| {
            let y = kok.join(y);
            fs::create_dir_all(y.parent()?).ok()?;
            File::create_new(y).ok()
        });
        let okunan = match hedef {
            Some(mut f) => io::copy(&mut icerik, &mut f)?,
            None => {
                atlanan.push(ad.to_string());
                io::copy(&mut icerik, &mut io::sink())?
            }
        };
        if okunan != boyut {
            return Err(gecersiz("çıktı yarım kaldı"));
        }
    }
    Ok(atlanan)
}

#[cfg(test)]
mod testler {
    use super::*;

    #[test]
    fn yollar() {
        for iyi in ["a.txt", "alt/klasör/ğüş.md", ".gizli", "CONSOLE.txt", "a b.txt"] {
            assert!(guvenli_yol(iyi).is_some(), "{iyi}");
        }
        for kotu in ["", "/etc/passwd", "../a", "a/../../b", "a//b", "C:/x", "a\\..\\b", "a:gizli", "nul", "Con.txt", "alt/COM1.log", "com¹", "a.", "a ", "a\nb", "./a"] {
            assert!(guvenli_yol(kotu).is_none(), "{kotu:?}");
        }
    }

    #[test]
    fn alma() {
        let kok = std::env::temp_dir().join(format!("ajan-dosya-{}", std::process::id()));
        let liste = json!([{"ad": "alt/a.txt", "boyut": 3}, {"ad": "../kacak", "boyut": 2}, {"ad": "ALT/A.TXT", "boyut": 1}, {"ad": "b", "boyut": 0}]);
        assert_eq!(al(&kok, &liste, &mut &b"abcXXz"[..], 10).unwrap(), ["../kacak", "ALT/A.TXT"]);
        assert_eq!(fs::read(kok.join("alt/a.txt")).unwrap(), b"abc");
        assert!(!kok.parent().unwrap().join("kacak").exists());
        assert!(al(&kok, &json!([{"ad": "c", "boyut": 11}]), &mut &b""[..], 10).is_err());
        assert!(al(&kok, &json!([{"ad": "d", "boyut": 5}]), &mut &b"ab"[..], 10).is_err());
        let mut giden = Vec::new();
        gonder(&kok.join("alt"), &mut giden).unwrap();
        assert_eq!(giden, b"{\"dosyalar\":[{\"ad\":\"a.txt\",\"boyut\":3}]}\nabc");
        fs::remove_dir_all(kok).unwrap();
    }
}
