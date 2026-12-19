extern crate std;
use super::*;
use std::vec::Vec;

struct Module {
    status: u8,
    flags: u16,
    length: u8,
    payload: [u8; 8],
    interrupt: bool,
    fail_on: Option<u8>,
    elapsed_ms: u32,
    resets: Vec<bool>,
    commands: Vec<Vec<u8>>,
}

impl Default for Module {
    fn default() -> Self {
        Module {
            status: 0x24,
            flags: RX_DONE,
            length: 8,
            payload: *MARKER,
            interrupt: true,
            fail_on: None,
            elapsed_ms: 0,
            resets: Vec::new(),
            commands: Vec::new(),
        }
    }
}

impl Link for Module {
    fn hold_reset(&mut self, held: bool) {
        self.resets.push(held);
    }
    fn delay_ms(&mut self, ms: u32) {
        self.elapsed_ms += ms;
    }
    fn irq(&mut self) -> bool {
        self.interrupt
    }
    fn exchange(&mut self, bytes: &mut [u8]) -> Result<(), Fault> {
        self.commands.push(bytes.to_vec());
        if Some(bytes[0]) == self.fail_on {
            return Err(Fault::Bus);
        }
        match bytes[0] {
            0xc0 => bytes[1] = self.status,
            0x1d => bytes[4] = 0x11,
            0x12 => bytes[2..].copy_from_slice(&self.flags.to_be_bytes()),
            0x13 => bytes[2..].copy_from_slice(&[self.length, 37]),
            0x1e => {
                assert_eq!(bytes[1..3], [37, 0]);
                bytes[3..].copy_from_slice(&self.payload);
            }
            _ => (),
        }
        Ok(())
    }
}

#[test]
fn fixed_receive_profile_and_reset_after_match() {
    let mut radio = Module::default();
    assert_eq!(receive(&mut radio, || true), Ok(Outcome::Match));
    assert_eq!(radio.resets, [true, false, true]);
    let commands: Vec<_> = radio.commands.iter().map(|v| v.as_slice()).collect();
    let expected: &[&[u8]] = &[
        &[0xc0, 0],
        &[0x8a, 1],
        &[0x9d, 1],
        &[0x98, 0xe1, 0xe9],
        &[0x86, 0x39, 0x30, 0, 0],
        &[0x8b, 7, 4, 1, 0],
        &[0x8c, 0, 8, 0, 8, 1, 0],
        &[0x1d, 7, 0x36, 0, 0],
        &[0x0d, 7, 0x36, 0x15],
        &[0x0d, 7, 0x40, 0x14, 0x24],
        &[0x08, 2, 0x62, 2, 0x62, 0, 0, 0, 0],
        &[0x02, 255, 255],
        &[0x82, 0, 0x3e, 0x80],
        &[0x12, 0, 0, 0],
        &[0x13, 0, 0, 0],
        &[0x1e, 37, 0, 0, 0, 0, 0, 0, 0, 0, 0],
    ];
    assert_eq!(commands, expected);
}

#[test]
fn invalid_or_unrelated_packet_is_never_returned() {
    for flags in [RX_DONE | CRC_ERR, HEADER_ERR, 0] {
        let mut radio = Module {
            flags,
            ..Default::default()
        };
        assert_eq!(receive(&mut radio, || true), Ok(Outcome::Miss));
        assert!(!radio.commands.iter().any(|cmd| cmd[0] == 0x1e));
    }
    let mut radio = Module {
        length: 9,
        ..Default::default()
    };
    assert_eq!(receive(&mut radio, || true), Ok(Outcome::Miss));
    assert!(!radio.commands.iter().any(|cmd| cmd[0] == 0x1e));
    let mut radio = Module {
        payload: *b"OTHERLAB",
        ..Default::default()
    };
    assert_eq!(receive(&mut radio, || true), Ok(Outcome::Miss));
}

#[test]
fn timeout_disconnect_and_missing_module_end_in_reset() {
    let mut radio = Module {
        flags: TIMEOUT,
        ..Default::default()
    };
    assert_eq!(receive(&mut radio, || true), Ok(Outcome::Timeout));
    for status in [0, 0xff] {
        let mut absent = Module {
            status,
            ..Default::default()
        };
        assert_eq!(receive(&mut absent, || true), Err(Fault::NotReady));
        assert_eq!(absent.commands.len(), 1);
        assert_eq!(absent.resets.last(), Some(&true));
    }
    radio.interrupt = false;
    assert_eq!(receive(&mut radio, || true), Err(Fault::NotReady));
    assert!(radio.elapsed_ms <= 310);
    assert_eq!(radio.resets.last(), Some(&true));
    assert_eq!(receive(&mut radio, || false), Err(Fault::Disconnected));
    assert_eq!(radio.resets.last(), Some(&true));
}

#[test]
fn bus_failure_after_entering_rx_also_resets() {
    let mut radio = Module {
        fail_on: Some(0x12),
        ..Default::default()
    };
    assert_eq!(receive(&mut radio, || true), Err(Fault::Bus));
    assert_eq!(radio.resets.last(), Some(&true));
}
