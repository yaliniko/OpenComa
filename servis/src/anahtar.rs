//! PowerShell'in ConvertFrom-SecureString ile yazdığı anahtarı çözer (DPAPI, UTF-16).
use std::io;
use windows_sys::Win32::Foundation::LocalFree;
use windows_sys::Win32::Security::Cryptography::{CRYPT_INTEGER_BLOB, CryptUnprotectData};

pub fn oku(yol: &str) -> io::Result<String> {
    let gecersiz = || io::Error::new(io::ErrorKind::InvalidData, "API anahtarı geçersiz, anahtar.ps1 ile yeniden kaydet");
    let metin = std::fs::read_to_string(yol)?;
    let mut sifreli = Vec::new();
    for cift in metin.trim().as_bytes().chunks(2) {
        let cift = std::str::from_utf8(cift).map_err(|_| gecersiz())?;
        sifreli.push(u8::from_str_radix(cift, 16).map_err(|_| gecersiz())?);
    }
    let giris = CRYPT_INTEGER_BLOB { cbData: sifreli.len() as u32, pbData: sifreli.as_mut_ptr() };
    let mut cikis = CRYPT_INTEGER_BLOB { cbData: 0, pbData: std::ptr::null_mut() };
    // SAFETY: Giriş çağrı boyunca yaşar; çıkışı Windows ayırır, kopyalayıp LocalFree ile bırakırız.
    let acik = unsafe {
        if CryptUnprotectData(&giris, std::ptr::null_mut(), std::ptr::null(), std::ptr::null(), std::ptr::null(), 0, &mut cikis) == 0 {
            return Err(io::Error::last_os_error());
        }
        let kopya = std::slice::from_raw_parts(cikis.pbData, cikis.cbData as usize).to_vec();
        LocalFree(cikis.pbData.cast());
        kopya
    };
    let birimler: Vec<u16> = acik.chunks_exact(2).map(|c| u16::from_le_bytes([c[0], c[1]])).collect();
    let anahtar = String::from_utf16(&birimler).map_err(|_| gecersiz())?;
    if anahtar.len() < 20 || !anahtar.bytes().all(|b| b.is_ascii_graphic()) {
        return Err(gecersiz());
    }
    Ok(anahtar)
}
