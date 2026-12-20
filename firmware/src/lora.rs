//! Fixed SX1262 lab receiver, for a 32 MHz crystal module with DIO2 RF switching.
//! All SPI transfers include the command byte and the required dummy cycles.
pub trait Link {
    fn hold_reset(&mut self, held: bool);
    fn delay_ms(&mut self, ms: u32);
    fn irq(&mut self) -> bool;
    /// Wait for BUSY with a deadline, then exchange one NSS-delimited transaction.
    fn exchange(&mut self, bytes: &mut [u8]) -> Result<(), Fault>;
}

#[derive(Debug, PartialEq)]
pub enum Fault {
    Bus,
    NotReady,
    Disconnected,
}

#[derive(Debug, PartialEq)]
pub enum Outcome {
    Match,
    Miss,
    Timeout,
}

const MARKER: &[u8; 8] = b"SIDEBAND";
const FREQUENCY_WORD: u32 = ((915_000_000_u64 << 25) / 32_000_000) as u32;
const RX_DONE: u16 = 1 << 1;
const HEADER_ERR: u16 = 1 << 5;
const CRC_ERR: u16 = 1 << 6;
const TIMEOUT: u16 = 1 << 9;

fn configure(link: &mut impl Link) -> Result<(), Fault> {
    let mut status = [0xc0, 0];
    link.exchange(&mut status)?;
    if status[1] & 0x70 != 0x20 {
        return Err(Fault::NotReady); // reset should leave the chip in STDBY_RC
    }
    link.exchange(&mut [0x8a, 1])?; // SetPacketType: LoRa
    link.exchange(&mut [0x9d, 1])?; // DIO2 controls the module RF switch
    link.exchange(&mut [0x98, 0xe1, 0xe9])?; // image calibration for 902–928 MHz
    let [a, b, c, d] = FREQUENCY_WORD.to_be_bytes();
    link.exchange(&mut [0x86, a, b, c, d])?;
    link.exchange(&mut [0x8b, 7, 4, 1, 0])?; // SF7, 125 kHz, CR 4/5, LDRO off
    link.exchange(&mut [0x8c, 0, 8, 0, 8, 1, 0])?; // explicit header, CRC, standard IQ
                                                   // Semtech erratum DS_SX1261-2 §15.4: set IQ polarity bit 2 for standard IQ.
    let mut polarity = [0x1d, 0x07, 0x36, 0, 0];
    link.exchange(&mut polarity)?;
    link.exchange(&mut [0x0d, 0x07, 0x36, polarity[4] | 4])?;
    link.exchange(&mut [0x0d, 0x07, 0x40, 0x14, 0x24])?; // private LoRa sync word
    let [hi, lo] = (RX_DONE | HEADER_ERR | CRC_ERR | TIMEOUT).to_be_bytes();
    link.exchange(&mut [0x08, hi, lo, hi, lo, 0, 0, 0, 0])?; // map RX events to DIO1
    link.exchange(&mut [0x02, 0xff, 0xff])?;
    link.exchange(&mut [0x82, 0, 0x3e, 0x80]) // one 250 ms RX window (16,000 ticks)
}

fn packet(link: &mut impl Link) -> Result<Outcome, Fault> {
    let mut irq = [0x12, 0, 0, 0];
    link.exchange(&mut irq)?;
    let flags = u16::from_be_bytes([irq[2], irq[3]]);
    if flags & TIMEOUT != 0 {
        return Ok(Outcome::Timeout);
    }
    if flags & (CRC_ERR | HEADER_ERR) != 0 || flags & RX_DONE == 0 {
        return Ok(Outcome::Miss);
    }
    let mut buffer = [0x13, 0, 0, 0]; // length and start offset
    link.exchange(&mut buffer)?;
    if buffer[2] as usize != MARKER.len() {
        return Ok(Outcome::Miss);
    }
    let mut data = [0; 3 + MARKER.len()];
    data[0] = 0x1e;
    data[1] = buffer[3];
    link.exchange(&mut data)?;
    Ok(if data[3..] == MARKER[..] {
        Outcome::Match
    } else {
        Outcome::Miss
    })
}

pub fn receive(
    link: &mut impl Link,
    mut connected: impl FnMut() -> bool,
) -> Result<Outcome, Fault> {
    link.hold_reset(true);
    link.delay_ms(1);
    link.hold_reset(false);
    link.delay_ms(3);
    let result = configure(link).and_then(|()| {
        for _ in 0..300 {
            if !connected() {
                return Err(Fault::Disconnected);
            }
            if link.irq() {
                return packet(link);
            }
            link.delay_ms(1);
        }
        // Host deadline also covers a disconnected interrupt wire.
        Err(Fault::NotReady)
    });
    link.hold_reset(true);
    result
}

#[cfg(test)]
mod tests;
