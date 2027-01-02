//! The VM's only way to the internet: an HTTP proxy (CONNECT and plain http://).
//! The home network and host block is fixed in code and looks at the connected IP, not the domain name.
use crate::approval::Approvals;
use crate::log::Log;
use crate::rules::Decision;
use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::{Ipv4Addr, Shutdown, SocketAddr, TcpStream, ToSocketAddrs, UdpSocket};
use std::time::Duration;

const PORTS: [u16; 2] = [80, 443];
const MAX_HEADER: u64 = 64 * 1024;

pub fn is_public(ip: Ipv4Addr) -> bool {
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

/// Is the target the host's own address? (The host may have a public IP directly.) UDP connect sends no packets.
fn is_host(ip: Ipv4Addr) -> bool {
    UdpSocket::bind("0.0.0.0:0")
        .and_then(|s| s.connect((ip, 9)).and_then(|_| s.local_addr()))
        .is_ok_and(|local| local.ip() == ip)
}

const NOT_RESOLVED: &str = "name could not be resolved";
const NO_IPV4: &str = "no IPv4 address";

/// Returns the addresses that may be connected to, or the reason for the block. IPv4 only: devices on the
/// home network may have public IPv6 addresses, which cannot be told apart by looking at the IP.
fn resolve(name: &str, port: u16) -> Result<Vec<SocketAddr>, &'static str> {
    if !PORTS.contains(&port) {
        return Err("port not allowed");
    }
    let addresses: Vec<SocketAddr> = (name, port).to_socket_addrs().map_err(|_| NOT_RESOLVED)?.filter(|a| a.is_ipv4()).collect();
    if addresses.is_empty() {
        return Err(NO_IPV4);
    }
    let forbidden = |a: &SocketAddr| matches!(a, SocketAddr::V4(v) if !is_public(*v.ip()) || is_host(*v.ip()));
    if addresses.iter().any(forbidden) {
        return Err("home network or host address");
    }
    Ok(addresses)
}

/// Validates a domain name and makes it comparable. A trailing dot is another spelling of the same name.
pub fn normalize(name: &str) -> Option<String> {
    let name = name.strip_suffix('.').unwrap_or(name);
    let valid = name.len() <= 253 && name.split('.').all(|p| !p.is_empty() && p.bytes().all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_')));
    valid.then(|| name.to_ascii_lowercase())
}

fn name_and_port(target: &str, default: Option<u16>) -> Option<(String, u16)> {
    let (name, port) = match target.rsplit_once(':') {
        Some((name, port)) => (name, port.parse().ok()?),
        None => (target, default?),
    };
    Some((normalize(name)?, port))
}

struct Request {
    name: String,
    port: u16,
    /// The new header to send to the target for plain HTTP, None for CONNECT.
    header: Option<String>,
}

fn parse_request(header: &str) -> Option<Request> {
    let mut lines = header.split("\r\n");
    let mut first = lines.next()?.split(' ');
    let (method, target, _version) = (first.next()?, first.next()?, first.next()?);
    if method == "CONNECT" {
        let (name, port) = name_and_port(target, None)?;
        return Some(Request { name, port, header: None });
    }
    let rest = target.strip_prefix("http://")?;
    let (server, path) = rest.split_at(rest.find('/').unwrap_or(rest.len()));
    let (name, port) = name_and_port(server, Some(80))?;
    let mut new = format!("{method} {} HTTP/1.1\r\nHost: {server}\r\nConnection: close\r\n", if path.is_empty() { "/" } else { path });
    for line in lines.filter(|l| !l.is_empty()) {
        let field = line.split(':').next().unwrap_or("").trim().to_ascii_lowercase();
        if !matches!(field.as_str(), "host" | "connection" | "proxy-connection" | "proxy-authorization" | "keep-alive") {
            new.push_str(line);
            new.push_str("\r\n");
        }
    }
    new.push_str("\r\n");
    Some(Request { name, port, header: Some(new) })
}

fn read_header(reader: &mut impl BufRead) -> io::Result<String> {
    let mut header = Vec::new();
    let mut limited = reader.take(MAX_HEADER);
    while !header.ends_with(b"\r\n\r\n") {
        if limited.read_until(b'\n', &mut header)? == 0 {
            return Err(io::Error::new(io::ErrorKind::InvalidData, "the HTTP header is incomplete or too long"));
        }
    }
    String::from_utf8(header).map_err(|_| io::Error::new(io::ErrorKind::InvalidData, "the HTTP header is not text"))
}

/// `info` is the "decision name" line that agent.py adds to the command result: tools like `curl -s` may hide the status.
fn refuse(mut vm: &TcpStream, status: &str, info: &str, reason: &str) -> io::Result<()> {
    let response = format!("HTTP/1.1 {status}\r\nX-OpenComa: {info}\r\nContent-Type: text/plain; charset=utf-8\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{reason}", reason.len());
    vm.write_all(response.as_bytes())?; // in one piece: the agent sees the header in its first read
    vm.shutdown(Shutdown::Write)
}

pub fn handle(mut reader: BufReader<&TcpStream>, vm: &TcpStream, approvals: &Approvals, log: &Log) -> io::Result<()> {
    let Some(request) = parse_request(&read_header(&mut reader)?) else {
        return refuse(vm, "400 Bad Request", "error", "Invalid proxy request");
    };
    let target = format!("{}:{}", request.name, request.port);
    // The rule is checked before the name is resolved: a name without permission does not even reach DNS.
    let (decision, rule) = approvals.decide(&request.name);
    match decision {
        Decision::Allow => {}
        Decision::Ask => {
            log.net(&format!("ask   {target} [{rule}]"));
            return refuse(vm, "428 Precondition Required", &format!("ask {}", request.name), &format!("Permission needed: ask for {} with the request_permission tool", request.name));
        }
        Decision::Deny => {
            log.net(&format!("block {target} (denied site) [{rule}]"));
            return refuse(vm, "403 Forbidden", &format!("deny {}", request.name), "Blocked by the host: denied site");
        }
    }
    let addresses = match resolve(&request.name, request.port) {
        Ok(a) => a,
        Err(reason) => {
            log.net(&format!("block {target} ({reason})"));
            let info = if matches!(reason, NOT_RESOLVED | NO_IPV4) { "error" } else { "deny" };
            return refuse(vm, "403 Forbidden", &format!("{info} {}", request.name), &format!("Blocked by the host: {reason}"));
        }
    };
    // The name is not resolved again: the connection goes to the very IP that was checked.
    let Some(server) = addresses.iter().find_map(|a| TcpStream::connect_timeout(a, Duration::from_secs(10)).ok()) else {
        log.net(&format!("error {target} (could not connect)"));
        return refuse(vm, "502 Bad Gateway", "error", "Could not connect to the server");
    };
    log.net(&format!("allow {target} [{rule}]"));
    match &request.header {
        Some(h) => (&server).write_all(h.as_bytes())?,
        None => (&*vm).write_all(b"HTTP/1.1 200 Connection established\r\n\r\n")?,
    }
    std::thread::scope(|s| {
        s.spawn(|| {
            let _ = io::copy(&mut reader, &mut &server);
            let _ = server.shutdown(Shutdown::Write);
        });
        let _ = io::copy(&mut &server, &mut &*vm);
        let _ = vm.shutdown(Shutdown::Both);
        let _ = server.shutdown(Shutdown::Both);
    });
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn private_addresses_are_blocked() {
        for ip in ["127.0.0.1", "10.1.2.3", "172.16.0.1", "172.31.255.255", "192.168.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.1", "255.255.255.255", "198.18.0.1"] {
            assert!(!is_public(ip.parse().unwrap()), "{ip}");
        }
        for ip in ["1.1.1.1", "8.8.8.8", "172.32.0.1", "172.15.0.1", "192.169.0.1", "100.128.0.1", "151.101.0.204"] {
            assert!(is_public(ip.parse().unwrap()), "{ip}");
        }
    }

    #[test]
    fn resolve_catches_local_spellings() {
        // All are different spellings of 127.0.0.1; one that cannot be resolved is blocked too.
        for name in ["localhost", "127.0.0.1", "127.1", "2130706433", "0x7f.0.0.1", "0177.0.0.1"] {
            assert!(resolve(name, 80).is_err(), "{name}");
        }
        assert_eq!(resolve("1.1.1.1", 25), Err("port not allowed"));
        assert!(resolve("1.1.1.1", 443).is_ok());
    }

    #[test]
    fn request_parsing() {
        let r = parse_request("CONNECT PyPI.org:443 HTTP/1.1\r\nHost: x\r\n\r\n").unwrap();
        assert_eq!((r.name.as_str(), r.port, r.header), ("pypi.org", 443, None));
        assert_eq!(parse_request("CONNECT Evil.com.:443 HTTP/1.1\r\n\r\n").unwrap().name, "evil.com");
        let r = parse_request("GET http://deb.debian.org/a?b HTTP/1.1\r\nHost: other.com\r\nProxy-Connection: keep-alive\r\nRange: bytes=1-\r\n\r\n").unwrap();
        assert_eq!(r.header.unwrap(), "GET /a?b HTTP/1.1\r\nHost: deb.debian.org\r\nConnection: close\r\nRange: bytes=1-\r\n\r\n");
        for bad in ["GET /a HTTP/1.1\r\n\r\n", "CONNECT [::1]:443 HTTP/1.1\r\n\r\n", "CONNECT a.com HTTP/1.1\r\n\r\n", "GET http://k@a.com/ HTTP/1.1\r\n\r\n", "CONNECT a..com:443 HTTP/1.1\r\n\r\n", "GET ftp://a.com/ HTTP/1.1\r\n\r\n", "\r\n\r\n"] {
            assert!(parse_request(bad).is_none(), "{bad}");
        }
    }
}
