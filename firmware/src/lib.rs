#![no_std]

#[derive(Debug, PartialEq)]
pub enum Command {
    Caps,
    Ping,
    ReceiveLabPacket,
    Invalid,
}

#[derive(Default)]
pub struct Line {
    bytes: [u8; 32],
    used: usize,
    invalid: bool,
}

impl Line {
    pub fn push(&mut self, byte: u8) -> Option<Command> {
        if byte == b'\n' {
            let bytes = &self.bytes[..self.used];
            let cmd = match bytes.strip_suffix(b"\r").unwrap_or(bytes) {
                _ if self.invalid => Command::Invalid,
                b"CAPS?" => Command::Caps,
                b"PING" => Command::Ping,
                b"LORA RX" => Command::ReceiveLabPacket,
                _ => Command::Invalid,
            };
            *self = Self::default();
            return Some(cmd);
        }
        if self.used == self.bytes.len() {
            self.invalid = true;
        } else {
            self.bytes[self.used] = byte;
            self.used += 1;
        }
        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_transmission_and_runtime_pin_overrides() {
        for text in [b"LORA TX\n".as_slice(), b"LORA RX NSS=D8\n", b"SPI RAW\n"] {
            let mut line = Line::default();
            assert_eq!(
                text.iter().filter_map(|&b| line.push(b)).last(),
                Some(Command::Invalid)
            );
        }
    }

    #[test]
    fn delimits_commands_and_discards_the_whole_invalid_line() {
        let mut line = Line::default();
        let mut input =
            b"CAPS?\r\nLORA RX\nTX\nPI\rNG\n000000000000000000000000000000000PING\nPING\n"
                .iter()
                .filter_map(|&byte| line.push(byte));
        for expected in [
            Command::Caps,
            Command::ReceiveLabPacket,
            Command::Invalid,
            Command::Invalid,
            Command::Invalid,
            Command::Ping,
        ] {
            assert_eq!(input.next(), Some(expected));
        }
        assert_eq!(input.next(), None);
    }
}

#[cfg(any(feature = "sx1262", test))]
pub mod lora;
#[cfg(feature = "sx1262")]
pub mod oled;
#[cfg(feature = "sx1262")]
pub mod screen;
