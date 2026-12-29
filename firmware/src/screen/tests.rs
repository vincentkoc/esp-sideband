extern crate std;
use super::*;
use std::{cell::RefCell, format, rc::Rc, string::String, vec, vec::Vec};

/// Follows the wires the way an SSD1306 does.
struct Chip {
    data: bool,
    clock: bool,
    pull: bool,
    present: bool,
    stuck: bool,
    bits: u32,
    byte: u8,
    acks: bool,
    message: Vec<u8>,
    on: bool,
    window: [usize; 4],
    glass: Vec<u8>,
    pauses: usize,
    addressed: usize,
    held: usize,
}

#[derive(Clone)]
struct Bench(Rc<RefCell<Chip>>);

impl Bench {
    fn new(present: bool) -> Self {
        Bench(Rc::new(RefCell::new(Chip {
            data: true,
            clock: true,
            pull: true,
            present,
            stuck: false,
            bits: 0,
            byte: 0,
            acks: false,
            message: vec![],
            on: false,
            window: [0; 4],
            glass: vec![0; 1024],
            pauses: 0,
            addressed: 0,
            held: 0,
        })))
    }
}

impl Chip {
    fn finish(&mut self) {
        let message = core::mem::take(&mut self.message);
        match message.get(1) {
            Some(0x40) => {
                let [left, right, top, bottom] = self.window;
                assert_eq!(message.len() - 2, (right - left + 1) * (bottom - top + 1));
                for (i, &byte) in message[2..].iter().enumerate() {
                    let width = right - left + 1;
                    self.glass[(top + i / width) * 128 + left + i % width] = byte;
                }
            }
            Some(0) if message[2] == 0x21 => {
                self.window = [message[3], message[4], message[6], message[7]].map(usize::from);
                assert_eq!(message[5], 0x22);
                assert!(self.window[1] < 128 && self.window[3] < 8);
            }
            Some(0) if message[2..] == [0xaf] => self.on = true,
            Some(0) => assert_eq!(message[2], 0xae),
            _ => {}
        }
    }
}

impl Wires for Bench {
    fn data(&mut self, high: bool) {
        let mut c = self.0.borrow_mut();
        if c.clock && c.data != high {
            if high {
                c.finish();
            } else {
                c.message.clear();
                c.addressed += 1;
            }
            c.bits = 0;
            c.acks = false;
        }
        c.data = high;
    }
    fn clock(&mut self, high: bool) {
        let mut c = self.0.borrow_mut();
        if high && !c.clock {
            c.held = c.held.saturating_sub(1);
            if c.bits < 8 {
                c.byte = c.byte << 1 | c.data as u8;
            }
            c.bits += 1;
        } else if !high && c.clock && c.bits == 8 {
            let byte = c.byte;
            c.message.push(byte);
            c.acks = c.present && c.message[0] == 0x78;
        } else if !high && c.clock && c.bits == 9 {
            c.bits = 0;
            c.acks = false;
        }
        c.clock = high;
    }
    fn data_is_high(&mut self) -> bool {
        let c = self.0.borrow();
        c.pull && c.data && !c.acks && c.held == 0
    }
    fn clock_is_high(&mut self) -> bool {
        let c = self.0.borrow();
        c.pull && c.clock && !c.stuck
    }
    fn pause(&mut self) {
        self.0.borrow_mut().pauses += 1;
    }
}

fn picture(glass: &[u8]) -> String {
    let mut out = String::from("P1\n128 64\n");
    for y in 0..64 {
        for x in 0..128 {
            out.push_str(if glass[y / 8 * 128 + x] >> (y % 8) & 1 == 1 {
                "1 "
            } else {
                "0 "
            });
        }
        out.push('\n');
    }
    out
}

#[test]
fn every_state_has_its_own_picture() {
    let bench = Bench::new(true);
    let mut oled = Oled::find(bench.clone()).unwrap();
    let mut room = Room::new();
    let mut screen = Screen::new(&mut room, &mut oled).unwrap();
    assert!(bench.0.borrow().on);
    let mut seen = vec![];
    let states = [
        (Doing::Ready, "ready"),
        (Doing::Listening, "listening"),
        (Doing::Match, "match"),
        (Doing::Miss, "miss"),
        (Doing::Timeout, "timeout"),
        (Doing::NoRadio, "no-radio"),
    ];
    for (doing, name) in states {
        let tally = Tally {
            matches: 12,
            misses: 1,
            timeouts: 3,
        };
        screen.show(doing, tally).unwrap();
        let glass = bench.0.borrow().glass.clone();
        assert!(!seen.contains(&glass), "{name}");
        if let Ok(to) = std::env::var("LAB_SCREENS") {
            std::fs::write(format!("{to}/lora-{name}.pbm"), picture(&glass)).unwrap();
        }
        seen.push(glass);
    }
}

#[test]
fn a_missing_or_stuck_display_is_left_alone() {
    let absent = Bench::new(false);
    assert!(Oled::find(absent.clone()).is_none());
    assert_eq!(absent.0.borrow().addressed, 1);
    let loose = Bench::new(true);
    loose.0.borrow_mut().pull = false;
    assert!(Oled::find(loose.clone()).is_none());
    let stuck = Bench::new(true);
    stuck.0.borrow_mut().stuck = true;
    assert!(Oled::find(stuck.clone()).is_none());
    assert_eq!(stuck.0.borrow().addressed + loose.0.borrow().addressed, 0);
}

#[test]
fn a_display_can_be_unplugged_and_plugged_back_in() {
    let bench = Bench::new(true);
    let mut oled = Oled::find(bench.clone()).unwrap();
    let mut room = Room::new();
    let mut screen = Screen::new(&mut room, &mut oled).unwrap();
    bench.0.borrow_mut().present = false;
    let before = bench.0.borrow().pauses;
    screen.show(Doing::Listening, Tally::default()).unwrap();
    screen.show(Doing::Match, Tally::default()).unwrap();
    assert!(bench.0.borrow().pauses - before < 128);
    {
        let mut chip = bench.0.borrow_mut();
        chip.present = true;
        chip.on = false;
        chip.glass = vec![0x55; 1024];
    }
    screen.show(Doing::Match, Tally::default()).unwrap();
    let recovered = bench.0.borrow().glass.clone();
    assert!(bench.0.borrow().on);
    let fresh = Bench::new(true);
    let mut oled = Oled::find(fresh.clone()).unwrap();
    let mut room = Room::new();
    let mut screen = Screen::new(&mut room, &mut oled).unwrap();
    screen.show(Doing::Match, Tally::default()).unwrap();
    assert!(recovered == fresh.0.borrow().glass);
}

#[test]
fn a_reset_in_the_middle_of_a_message_does_not_hide_the_display() {
    for held in 1..=9 {
        let bench = Bench::new(true);
        bench.0.borrow_mut().held = held;
        assert!(Oled::find(bench).is_some(), "{held}");
    }
}

#[test]
fn a_full_redraw_fits_well_inside_the_host_deadline() {
    let bench = Bench::new(true);
    let mut oled = Oled::find(bench.clone()).unwrap();
    let mut room = Room::new();
    Screen::new(&mut room, &mut oled).unwrap();
    let microseconds = bench.0.borrow().pauses * 5;
    assert!(microseconds < 200_000, "{microseconds}");
}

#[test]
fn outcomes_are_counted_and_faults_are_not() {
    let mut tally = Tally::default();
    assert_eq!(tally.add(&Ok(Outcome::Match)), Doing::Match);
    assert_eq!(tally.add(&Ok(Outcome::Miss)), Doing::Miss);
    assert_eq!(tally.add(&Ok(Outcome::Timeout)), Doing::Timeout);
    assert_eq!(tally.add(&Err(Fault::NotReady)), Doing::NoRadio);
    assert_eq!(tally.add(&Err(Fault::Bus)), Doing::NoRadio);
    assert_eq!(tally.add(&Err(Fault::Disconnected)), Doing::Ready);
    assert_eq!(
        tally,
        Tally {
            matches: 1,
            misses: 1,
            timeouts: 1
        }
    );
}
