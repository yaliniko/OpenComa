//! Decrypts the key written by PowerShell's ConvertFrom-SecureString (DPAPI, UTF-16).
use std::io;
use windows_sys::Win32::Foundation::LocalFree;
use windows_sys::Win32::Security::Cryptography::{CRYPT_INTEGER_BLOB, CryptUnprotectData};

pub fn read(path: &str) -> io::Result<String> {
    let invalid = || io::Error::new(io::ErrorKind::InvalidData, "The API key is invalid, save it again with save-key.ps1");
    let text = std::fs::read_to_string(path)?;
    let mut encrypted = Vec::new();
    for pair in text.trim().as_bytes().chunks(2) {
        let pair = std::str::from_utf8(pair).map_err(|_| invalid())?;
        encrypted.push(u8::from_str_radix(pair, 16).map_err(|_| invalid())?);
    }
    let input = CRYPT_INTEGER_BLOB { cbData: encrypted.len() as u32, pbData: encrypted.as_mut_ptr() };
    let mut output = CRYPT_INTEGER_BLOB { cbData: 0, pbData: std::ptr::null_mut() };
    // SAFETY: The input lives for the whole call; Windows allocates the output, we copy it and release it with LocalFree.
    let decrypted = unsafe {
        if CryptUnprotectData(&input, std::ptr::null_mut(), std::ptr::null(), std::ptr::null(), std::ptr::null(), 0, &mut output) == 0 {
            return Err(io::Error::last_os_error());
        }
        let copy = std::slice::from_raw_parts(output.pbData, output.cbData as usize).to_vec();
        LocalFree(output.pbData.cast());
        copy
    };
    let units: Vec<u16> = decrypted.chunks_exact(2).map(|c| u16::from_le_bytes([c[0], c[1]])).collect();
    let key = String::from_utf16(&units).map_err(|_| invalid())?;
    if key.len() < 20 || !key.bytes().all(|b| b.is_ascii_graphic()) {
        return Err(invalid());
    }
    Ok(key)
}
