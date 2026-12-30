//! VM'in internete tek çıkışı: HTTP vekili (CONNECT ve düz http://).
//! Ev ağı ve host engeli kodda sabittir ve alan adına değil, bağlanılan IP'ye bakar.
use crate::gunluk::Gunluk;
use crate::kural::Karar;
use crate::onay::Denetim;
use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::{Ipv4Addr, Shutdown, SocketAddr, TcpStream, ToSocketAddrs, UdpSocket};
use std::time::Duration;

const PORTLAR: [u16; 2] = [80, 443];
const EN_FAZLA_BASLIK: u64 = 64 * 1024;

pub fn genel_mi(ip: Ipv4Addr) -> bool {
    let [a, b, c, _] = ip.octets();
    !(matches!(a, 0 | 10 | 127 | 224..=255)
        || (a == 100 && (64..128).contains(&b))
        || (a == 169 && b == 254)
        || (a == 172 && (16..32).contains(&b))
        || (a == 192 && b == 168)
        || (a == 192 && b == 0 && (c == 0 || c == 2))
        || (a == 192 && b == 88 && c == 99)
        || (a == 198 && (b == 18 || b == 19))
        || (a == 198 && b == 51 && c == 100)
        || (a == 203 && b == 0 && c == 113))
}

/// Hedef, host'un kendi adresi mi? (Host'un doğrudan genel IP'si olabilir.) UDP connect paket göndermez.
fn host_mu(ip: Ipv4Addr) -> bool {
    UdpSocket::bind("0.0.0.0:0")
        .and_then(|s| s.connect((ip, 9)).and_then(|_| s.local_addr()))
        .is_ok_and(|yerel| yerel.ip() == ip)
}

/// Bağlanılabilecek adresleri ya da engel nedenini döndürür. Yalnızca IPv4: ev ağındaki
/// cihazların genel IPv6 adresi olabilir, IP'ye bakarak ayırt edilemezler.
fn coz(ad: &str, port: u16) -> Result<Vec<SocketAddr>, &'static str> {
    if !PORTLAR.contains(&port) {
        return Err("port yasak");
    }
    let adresler: Vec<SocketAddr> = (ad, port).to_socket_addrs().map_err(|_| "ad çözülemedi")?.filter(|a| a.is_ipv4()).collect();
    if adresler.is_empty() {
        return Err("IPv4 adresi yok");
    }
    let yasak = |a: &SocketAddr| matches!(a, SocketAddr::V4(v) if !genel_mi(*v.ip()) || host_mu(*v.ip()));
    if adresler.iter().any(yasak) {
        return Err("ev ağı veya host adresi");
    }
    Ok(adresler)
}

/// Alan adını denetler ve karşılaştırılabilir hâle getirir. Sondaki nokta aynı adın başka yazımıdır.
pub fn ad_duzelt(ad: &str) -> Option<String> {
    let ad = ad.strip_suffix('.').unwrap_or(ad);
    let gecerli = ad.len() <= 253 && ad.split('.').all(|p| !p.is_empty() && p.bytes().all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_')));
    gecerli.then(|| ad.to_ascii_lowercase())
}

fn ad_ve_port(hedef: &str, varsayilan: Option<u16>) -> Option<(String, u16)> {
    let (ad, port) = match hedef.rsplit_once(':') {
        Some((ad, port)) => (ad, port.parse().ok()?),
        None => (hedef, varsayilan?),
    };
    Some((ad_duzelt(ad)?, port))
}

struct Istek {
    ad: String,
    port: u16,
    /// Düz HTTP'de hedefe gönderilecek yeni başlık, CONNECT'te None.
    baslik: Option<String>,
}

fn coz_istek(baslik: &str) -> Option<Istek> {
    let mut satirlar = baslik.split("\r\n");
    let mut ilk = satirlar.next()?.split(' ');
    let (yontem, hedef, _surum) = (ilk.next()?, ilk.next()?, ilk.next()?);
    if yontem == "CONNECT" {
        let (ad, port) = ad_ve_port(hedef, None)?;
        return Some(Istek { ad, port, baslik: None });
    }
    let kalan = hedef.strip_prefix("http://")?;
    let (sunucu, yol) = kalan.split_at(kalan.find('/').unwrap_or(kalan.len()));
    let (ad, port) = ad_ve_port(sunucu, Some(80))?;
    let mut yeni = format!("{yontem} {} HTTP/1.1\r\nHost: {sunucu}\r\nConnection: close\r\n", if yol.is_empty() { "/" } else { yol });
    for satir in satirlar.filter(|s| !s.is_empty()) {
        let isim = satir.split(':').next().unwrap_or("").trim().to_ascii_lowercase();
        if !matches!(isim.as_str(), "host" | "connection" | "proxy-connection" | "proxy-authorization" | "keep-alive") {
            yeni.push_str(satir);
            yeni.push_str("\r\n");
        }
    }
    yeni.push_str("\r\n");
    Some(Istek { ad, port, baslik: Some(yeni) })
}

fn baslik_oku(okuyucu: &mut impl BufRead) -> io::Result<String> {
    let mut baslik = Vec::new();
    let mut sinirli = okuyucu.take(EN_FAZLA_BASLIK);
    while !baslik.ends_with(b"\r\n\r\n") {
        if sinirli.read_until(b'\n', &mut baslik)? == 0 {
            return Err(io::Error::new(io::ErrorKind::InvalidData, "HTTP başlığı eksik veya çok uzun"));
        }
    }
    String::from_utf8(baslik).map_err(|_| io::Error::new(io::ErrorKind::InvalidData, "HTTP başlığı metin değil"))
}

/// `bilgi`, ajan.py'nin komut sonucuna eklediği "karar ad" satırıdır: `curl -s` gibi araçlar durumu gizleyebilir.
fn reddet(mut vm: &TcpStream, durum: &str, bilgi: &str, neden: &str) -> io::Result<()> {
    let cevap = format!("HTTP/1.1 {durum}\r\nX-OpenComa: {bilgi}\r\nContent-Type: text/plain; charset=utf-8\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{neden}", neden.len());
    vm.write_all(cevap.as_bytes())?; // tek parça: ajan ilk okumada başlığı görür
    vm.shutdown(Shutdown::Write)
}

pub fn isle(mut okuyucu: BufReader<&TcpStream>, vm: &TcpStream, denetim: &Denetim, gunluk: &Gunluk) -> io::Result<()> {
    let Some(istek) = coz_istek(&baslik_oku(&mut okuyucu)?) else {
        return reddet(vm, "400 Bad Request", "hata", "Geçersiz vekil isteği");
    };
    let hedef = format!("{}:{}", istek.ad, istek.port);
    // Kural, ad çözülmeden önce sorulur: izinsiz ad DNS'e bile gitmez.
    let (karar, kural) = denetim.karar(&istek.ad);
    match karar {
        Karar::Izin => {}
        Karar::Sor => {
            gunluk.ag(&format!("sor   {hedef} [{kural}]"));
            return reddet(vm, "428 Precondition Required", &format!("sor {}", istek.ad), &format!("İzin gerekiyor: izin_iste aracıyla {} için izin iste", istek.ad));
        }
        Karar::Yasak => {
            gunluk.ag(&format!("engel {hedef} (yasak site) [{kural}]"));
            return reddet(vm, "403 Forbidden", &format!("yasak {}", istek.ad), "Host engelledi: yasak site");
        }
    }
    let adresler = match coz(&istek.ad, istek.port) {
        Ok(a) => a,
        Err(neden) => {
            gunluk.ag(&format!("engel {hedef} ({neden})"));
            let bilgi = if matches!(neden, "ad çözülemedi" | "IPv4 adresi yok") { "hata" } else { "yasak" };
            return reddet(vm, "403 Forbidden", &format!("{bilgi} {}", istek.ad), &format!("Host engelledi: {neden}"));
        }
    };
    // Ad yeniden çözülmez: denetlenen IP'nin kendisine bağlanılır.
    let Some(sunucu) = adresler.iter().find_map(|a| TcpStream::connect_timeout(a, Duration::from_secs(10)).ok()) else {
        gunluk.ag(&format!("hata  {hedef} (bağlanılamadı)"));
        return reddet(vm, "502 Bad Gateway", "hata", "Sunucuya bağlanılamadı");
    };
    gunluk.ag(&format!("izin  {hedef} [{kural}]"));
    match &istek.baslik {
        Some(b) => (&sunucu).write_all(b.as_bytes())?,
        None => (&*vm).write_all(b"HTTP/1.1 200 Connection established\r\n\r\n")?,
    }
    std::thread::scope(|s| {
        s.spawn(|| {
            let _ = io::copy(&mut okuyucu, &mut &sunucu);
            let _ = sunucu.shutdown(Shutdown::Write);
        });
        let _ = io::copy(&mut &sunucu, &mut &*vm);
        let _ = vm.shutdown(Shutdown::Both);
        let _ = sunucu.shutdown(Shutdown::Both);
    });
    Ok(())
}

#[cfg(test)]
mod testler {
    use super::*;

    #[test]
    fn ozel_adresler_engelli() {
        for ip in ["127.0.0.1", "10.1.2.3", "172.16.0.1", "172.31.255.255", "192.168.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.1", "255.255.255.255", "198.18.0.1"] {
            assert!(!genel_mi(ip.parse().unwrap()), "{ip}");
        }
        for ip in ["1.1.1.1", "8.8.8.8", "172.32.0.1", "172.15.0.1", "192.169.0.1", "100.128.0.1", "151.101.0.204"] {
            assert!(genel_mi(ip.parse().unwrap()), "{ip}");
        }
    }

    #[test]
    fn coz_yerel_yazimlari_yakalar() {
        // Hepsi 127.0.0.1'in farklı yazımları; çözülemeyen de engellenmiş olur.
        for ad in ["localhost", "127.0.0.1", "127.1", "2130706433", "0x7f.0.0.1", "0177.0.0.1"] {
            assert!(coz(ad, 80).is_err(), "{ad}");
        }
        assert_eq!(coz("1.1.1.1", 25), Err("port yasak"));
        assert!(coz("1.1.1.1", 443).is_ok());
    }

    #[test]
    fn istek_cozme() {
        let i = coz_istek("CONNECT PyPI.org:443 HTTP/1.1\r\nHost: x\r\n\r\n").unwrap();
        assert_eq!((i.ad.as_str(), i.port, i.baslik), ("pypi.org", 443, None));
        assert_eq!(coz_istek("CONNECT Kotu.com.:443 HTTP/1.1\r\n\r\n").unwrap().ad, "kotu.com");
        let i = coz_istek("GET http://deb.debian.org/a?b HTTP/1.1\r\nHost: baska.com\r\nProxy-Connection: keep-alive\r\nRange: bytes=1-\r\n\r\n").unwrap();
        assert_eq!(i.baslik.unwrap(), "GET /a?b HTTP/1.1\r\nHost: deb.debian.org\r\nConnection: close\r\nRange: bytes=1-\r\n\r\n");
        for kotu in ["GET /a HTTP/1.1\r\n\r\n", "CONNECT [::1]:443 HTTP/1.1\r\n\r\n", "CONNECT a.com HTTP/1.1\r\n\r\n", "GET http://k@a.com/ HTTP/1.1\r\n\r\n", "CONNECT a..com:443 HTTP/1.1\r\n\r\n", "GET ftp://a.com/ HTTP/1.1\r\n\r\n", "\r\n\r\n"] {
            assert!(coz_istek(kotu).is_none(), "{kotu}");
        }
    }
}
