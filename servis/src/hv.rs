//! Hyper-V soketi (AF_HYPERV). VirtualBox desteği geldiğinde yalnızca bu katman değişir.
use std::io;
use std::net::TcpStream;
use std::os::windows::io::{FromRawSocket, RawSocket};
use windows_sys::Win32::Networking::WinSock::*;
use windows_sys::core::GUID;

const AILE: u16 = 34; // AF_HYPERV
const PROTOKOL: i32 = 1; // HV_PROTOCOL_RAW

#[repr(C)]
#[derive(Clone, Copy)]
struct Adres {
    aile: u16,
    ayrilmis: u16,
    vm: GUID,
    servis: GUID,
}

pub fn guid(metin: &str) -> Option<GUID> {
    let onaltilik: String = metin.trim_matches(['{', '}']).replace('-', "");
    if onaltilik.len() != 32 {
        return None;
    }
    u128::from_str_radix(&onaltilik, 16).ok().map(GUID::from_u128)
}

fn sayi(g: &GUID) -> (u32, u16, u16, [u8; 8]) {
    (g.data1, g.data2, g.data3, g.data4)
}

pub struct Dinleyici {
    soket: SOCKET,
    vm: GUID,
}

impl Dinleyici {
    pub fn ac(vm: GUID, port: u32) -> io::Result<Self> {
        // Linux'taki vsock portu, Windows'ta bu GUID kalıbına karşılık gelir.
        let servis = GUID { data1: port, ..GUID::from_u128(0x00000000_facb_11e6_bd58_64006a7986d3) };
        let adres = Adres { aile: AILE, ayrilmis: 0, vm, servis };
        // SAFETY: Yapılar bu fonksiyon boyunca yaşar, boyutları doğru verilir.
        unsafe {
            let mut veri = std::mem::zeroed();
            let hata = WSAStartup(0x0202, &mut veri);
            if hata != 0 {
                return Err(io::Error::from_raw_os_error(hata));
            }
            let soket = socket(AILE as i32, SOCK_STREAM, PROTOKOL);
            if soket == INVALID_SOCKET {
                return Err(son_hata());
            }
            let d = Dinleyici { soket, vm };
            if bind(soket, (&raw const adres).cast(), size_of::<Adres>() as i32) != 0 || listen(soket, 64) != 0 {
                return Err(son_hata());
            }
            Ok(d)
        }
    }

    /// Yalnızca beklenen VM'den gelen bağlantıyı döndürür.
    pub fn kabul(&self) -> io::Result<TcpStream> {
        loop {
            // SAFETY: accept en fazla `boy` bayt yazar. Dönen soketin tek sahibi TcpStream olur;
            // TcpStream'in okuma, yazma ve kapatma işlemleri her akış soketinde çalışır.
            unsafe {
                let mut adres: Adres = std::mem::zeroed();
                let mut boy = size_of::<Adres>() as i32;
                let s = accept(self.soket, (&raw mut adres).cast(), &mut boy);
                if s == INVALID_SOCKET {
                    return Err(son_hata());
                }
                let baglanti = TcpStream::from_raw_socket(s as RawSocket);
                if sayi(&adres.vm) == sayi(&self.vm) {
                    return Ok(baglanti);
                }
            }
        }
    }
}

impl Drop for Dinleyici {
    fn drop(&mut self) {
        // SAFETY: Soket bu yapıya aittir ve bir kez kapatılır.
        unsafe { closesocket(self.soket) };
    }
}

fn son_hata() -> io::Error {
    // SAFETY: Ön koşulu yoktur.
    io::Error::from_raw_os_error(unsafe { WSAGetLastError() })
}
