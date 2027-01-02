//! Hyper-V socket (AF_HYPERV). When VirtualBox support arrives, only this layer changes.
use std::io;
use std::net::TcpStream;
use std::os::windows::io::{FromRawSocket, RawSocket};
use windows_sys::Win32::Networking::WinSock::*;
use windows_sys::core::GUID;

const FAMILY: u16 = 34; // AF_HYPERV
const PROTOCOL: i32 = 1; // HV_PROTOCOL_RAW

#[repr(C)]
#[derive(Clone, Copy)]
struct Address {
    family: u16,
    reserved: u16,
    vm: GUID,
    service: GUID,
}

pub fn guid(text: &str) -> Option<GUID> {
    let hex: String = text.trim_matches(['{', '}']).replace('-', "");
    if hex.len() != 32 {
        return None;
    }
    u128::from_str_radix(&hex, 16).ok().map(GUID::from_u128)
}

fn parts(g: &GUID) -> (u32, u16, u16, [u8; 8]) {
    (g.data1, g.data2, g.data3, g.data4)
}

pub struct Listener {
    socket: SOCKET,
    vm: GUID,
}

impl Listener {
    pub fn open(vm: GUID, port: u32) -> io::Result<Self> {
        // A vsock port on Linux corresponds to this GUID template on Windows.
        let service = GUID { data1: port, ..GUID::from_u128(0x00000000_facb_11e6_bd58_64006a7986d3) };
        let address = Address { family: FAMILY, reserved: 0, vm, service };
        // SAFETY: The structs live for the whole function and their sizes are passed correctly.
        unsafe {
            let mut data = std::mem::zeroed();
            let error = WSAStartup(0x0202, &mut data);
            if error != 0 {
                return Err(io::Error::from_raw_os_error(error));
            }
            let s = socket(FAMILY as i32, SOCK_STREAM, PROTOCOL);
            if s == INVALID_SOCKET {
                return Err(last_error());
            }
            let listener = Listener { socket: s, vm };
            if bind(s, (&raw const address).cast(), size_of::<Address>() as i32) != 0 || listen(s, 64) != 0 {
                return Err(last_error());
            }
            Ok(listener)
        }
    }

    /// Returns only connections that come from the expected VM.
    pub fn accept(&self) -> io::Result<TcpStream> {
        loop {
            // SAFETY: accept writes at most `length` bytes. TcpStream becomes the only owner of the returned
            // socket; its read, write and close operations work on any stream socket.
            unsafe {
                let mut address: Address = std::mem::zeroed();
                let mut length = size_of::<Address>() as i32;
                let s = accept(self.socket, (&raw mut address).cast(), &mut length);
                if s == INVALID_SOCKET {
                    return Err(last_error());
                }
                let connection = TcpStream::from_raw_socket(s as RawSocket);
                if parts(&address.vm) == parts(&self.vm) {
                    return Ok(connection);
                }
            }
        }
    }
}

impl Drop for Listener {
    fn drop(&mut self) {
        // SAFETY: The socket belongs to this struct and is closed once.
        unsafe { closesocket(self.socket) };
    }
}

fn last_error() -> io::Error {
    // SAFETY: It has no preconditions.
    io::Error::from_raw_os_error(unsafe { WSAGetLastError() })
}
