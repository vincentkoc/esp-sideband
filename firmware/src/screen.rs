//! What the lab receiver shows on its display.
use crate::lora::{Fault, Outcome};
use crate::oled::{Oled, Wires};
use halfpane::{icons, Error, Format, Frame, Memory, Opt, Panel, Ui};

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Doing {
    Ready,
    Listening,
    Match,
    Miss,
    Timeout,
    NoRadio,
}

#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Tally {
    pub matches: i32,
    pub misses: i32,
    pub timeouts: i32,
}

impl Tally {
    pub fn add(&mut self, result: &Result<Outcome, Fault>) -> Doing {
        let (count, doing) = match result {
            Ok(Outcome::Match) => (&mut self.matches, Doing::Match),
            Ok(Outcome::Miss) => (&mut self.misses, Doing::Miss),
            Ok(Outcome::Timeout) => (&mut self.timeouts, Doing::Timeout),
            Err(Fault::Disconnected) => return Doing::Ready,
            Err(_) => return Doing::NoRadio,
        };
        *count = count.saturating_add(1);
        doing
    }
}

pub struct Room {
    memory: Memory<384>,
    strip: [u8; 1024],
}

impl Room {
    pub const fn new() -> Self {
        Room {
            memory: Memory::new(),
            strip: [0; 1024],
        }
    }
}

impl Default for Room {
    fn default() -> Self {
        Self::new()
    }
}

pub struct Screen<'a, W: Wires> {
    ui: Ui<'a, Oled<W>>,
    frames: u32,
}

impl<'a, W: Wires> Screen<'a, W> {
    pub fn new(room: &'a mut Room, oled: &'a mut Oled<W>) -> Result<Self, Error> {
        let panel = Panel::live(128, 64, Format::MonoPages);
        let mut ui = Ui::new(panel, &mut room.memory, &mut room.strip, oled)?;
        ui.font(icons::font());
        let mut screen = Screen { ui, frames: 0 };
        screen.show(Doing::Ready, Tally::default())?;
        screen.ui.device().turn_on();
        Ok(screen)
    }

    pub fn show(&mut self, doing: Doing, tally: Tally) -> Result<(), Error> {
        let lost = !self.ui.device().answers();
        if lost {
            if !self.ui.device().set_up() {
                return Ok(());
            }
            self.ui.invalidate();
        }
        self.frames = self.frames.wrapping_add(1000);
        self.ui.frame(self.frames, |f| draw(f, doing, tally))?;
        if lost {
            self.ui.device().turn_on();
        }
        Ok(())
    }
}

fn draw(frame: &mut Frame, doing: Doing, tally: Tally) {
    frame.rows_by(&[-8, -22, 1], |f| {
        f.status(c"LORA 915", &[c"RX ONLY", icons::SIGNAL], Opt::default());
        match doing {
            Doing::Ready => f.title(c"READY", Opt::default()),
            Doing::Listening => f.title(c"LISTENING", Opt::default()),
            Doing::Match => f.plate(None, c"MATCH", None, Opt::default()),
            Doing::Miss => f.title(c"MISS", Opt::default()),
            Doing::Timeout => f.title(c"NO PACKET", Opt::default()),
            Doing::NoRadio => f.title(c"NO RADIO", Opt::default()),
        }
        f.cols(3, |f| {
            f.value(c"MATCH", tally.matches, Opt::default());
            f.value(c"MISS", tally.misses, Opt::default());
            f.value(c"NONE", tally.timeouts, Opt::default());
        });
    });
}

#[cfg(test)]
mod tests;
