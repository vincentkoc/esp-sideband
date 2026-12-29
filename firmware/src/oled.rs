//! SSD1306 128 x 64 display on two open-drain wires. Every step has a fixed length, so a missing or stuck
//! display cannot hold up USB.
use halfpane::{Area, Device, Plane};

pub trait Wires {
    fn data(&mut self, high: bool);
    fn clock(&mut self, high: bool);
    fn data_is_high(&mut self) -> bool;
    fn clock_is_high(&mut self) -> bool;
    fn pause(&mut self);
}

const ADDRESS: u8 = 0x3c << 1;
const COMMANDS: u8 = 0x00;
const PIXELS: u8 = 0x40;
const START: [u8; 24] = [
    0xae, 0xd5, 0x80, 0xa8, 0x3f, 0xd3, 0x00, 0x40, 0x8d, 0x14, 0x20, 0x00, 0xa0, 0xc0, 0xda, 0x12,
    0x81, 0xcf, 0xd9, 0xf1, 0xdb, 0x40, 0xa4, 0xa6,
];
const ON: [u8; 1] = [0xaf];

pub struct Oled<W> {
    wires: W,
    answers: bool,
}

impl<W: Wires> Oled<W> {
    pub fn find(wires: W) -> Option<Self> {
        let mut oled = Oled {
            wires,
            answers: false,
        };
        oled.set_up().then_some(oled)
    }

    pub fn set_up(&mut self) -> bool {
        self.answers = self.free_wires();
        self.send(COMMANDS, &START);
        self.answers
    }

    fn free_wires(&mut self) -> bool {
        self.wires.data(true);
        self.wires.clock(true);
        for _ in 0..8 {
            self.wires.pause();
        }
        if !self.wires.clock_is_high() {
            return false;
        }
        if !self.wires.data_is_high() {
            for _ in 0..9 {
                self.pulse(true);
            }
            self.stop();
        }
        self.wires.data_is_high()
    }

    pub fn turn_on(&mut self) {
        self.send(COMMANDS, &ON);
    }

    pub fn answers(&self) -> bool {
        self.answers
    }

    fn send(&mut self, kind: u8, bytes: &[u8]) {
        if !self.answers {
            return;
        }
        self.wires.data(false);
        self.wires.pause();
        self.answers = [ADDRESS, kind]
            .iter()
            .chain(bytes)
            .all(|&byte| self.byte(byte));
        self.stop();
    }

    fn stop(&mut self) {
        self.wires.clock(false);
        self.wires.data(false);
        self.wires.pause();
        self.wires.clock(true);
        self.wires.pause();
        self.wires.data(true);
        self.wires.pause();
    }

    fn byte(&mut self, byte: u8) -> bool {
        for bit in (0..8).rev() {
            self.pulse(byte >> bit & 1 == 1);
        }
        self.wires.clock(false);
        self.wires.data(true);
        self.wires.pause();
        self.wires.clock(true);
        self.wires.pause();
        !self.wires.data_is_high()
    }

    fn pulse(&mut self, high: bool) {
        self.wires.clock(false);
        self.wires.data(high);
        self.wires.pause();
        self.wires.clock(true);
        self.wires.pause();
    }
}

impl<W: Wires> Device for Oled<W> {
    fn flush(&mut self, area: Area, pixels: &[u8], _plane: Plane) {
        let (x, page) = (area.x as u8, (area.y / 8) as u8);
        let (right, last) = (x + area.w as u8 - 1, page + (area.h / 8) as u8 - 1);
        self.send(COMMANDS, &[0x21, x, right, 0x22, page, last]);
        self.send(PIXELS, pixels);
    }
}
