//! Fixed XIAO header wiring. PAC pin ownership prevents aliases and SPI reuse.
use cortex_m::{asm, delay::Delay};
use embedded_hal::digital::{InputPin, OutputPin};
use embedded_hal::spi::SpiBus;
use esp_sideband::lora::{Fault, Link};
use esp_sideband::oled::Wires;
use nrf52840_hal::{
    gpio::{
        p0, p1, Input, Level, OpenDrainConfig, OpenDrainIO, Output, PullDown, PullUp, PushPull,
    },
    pac,
    spim::{Frequency, Pins, Spim, MODE_0},
};

pub struct Radio {
    spi: Spim<pac::SPIM2>,
    nss: p0::P0_02<Output<PushPull>>,   // D0
    busy: p0::P0_03<Input<PullUp>>,     // D1, absent module stays busy
    reset: p0::P0_28<Output<PushPull>>, // D2
    dio1: p0::P0_29<Input<PullDown>>,   // D3
    delay: Delay,
}

impl Radio {
    pub fn new(p0: pac::P0, p1: pac::P1, spi: pac::SPIM2, delay: Delay) -> (Self, DisplayWires) {
        let p0 = p0::Parts::new(p0);
        let p1 = p1::Parts::new(p1);
        let reset = p0.p0_28.into_push_pull_output(Level::Low);
        let nss = p0.p0_02.into_push_pull_output(Level::High);
        let pins = Pins {
            sck: Some(p1.p1_13.into_push_pull_output(Level::Low).degrade()), // D8
            miso: Some(p1.p1_14.into_floating_input().degrade()),            // D9
            mosi: Some(p1.p1_15.into_push_pull_output(Level::Low).degrade()), // D10
        };
        let display = DisplayWires {
            data: p0
                .p0_04
                .into_open_drain_input_output(OpenDrainConfig::Standard0Disconnect1, Level::High),
            clock: p0
                .p0_05
                .into_open_drain_input_output(OpenDrainConfig::Standard0Disconnect1, Level::High),
        };
        display.pull_up();
        let radio = Self {
            spi: Spim::new(spi, pins, Frequency::M1, MODE_0, 0),
            reset,
            nss,
            busy: p0.p0_03.into_pullup_input(),
            dio1: p0.p0_29.into_pulldown_input(),
            delay,
        };
        (radio, display)
    }
}

pub struct DisplayWires {
    data: p0::P0_04<Output<OpenDrainIO>>,  // D4
    clock: p0::P0_05<Output<OpenDrainIO>>, // D5
}

impl DisplayWires {
    fn pull_up(&self) {
        // The HAL turns pull-ups off for open-drain pins. This value owns both pins.
        for pin in [4, 5] {
            unsafe { &(*pac::P0::ptr()).pin_cnf[pin] }.modify(|_, w| w.pull().pullup());
        }
    }
}

impl Wires for DisplayWires {
    fn data(&mut self, high: bool) {
        self.data.set_state(high.into()).unwrap();
    }
    fn clock(&mut self, high: bool) {
        self.clock.set_state(high.into()).unwrap();
    }
    fn data_is_high(&mut self) -> bool {
        self.data.is_high().unwrap()
    }
    fn clock_is_high(&mut self) -> bool {
        self.clock.is_high().unwrap()
    }
    fn pause(&mut self) {
        asm::delay(96);
    }
}

impl Link for Radio {
    fn hold_reset(&mut self, held: bool) {
        if held {
            self.reset.set_low().unwrap()
        } else {
            self.reset.set_high().unwrap()
        }
    }
    fn delay_ms(&mut self, ms: u32) {
        self.delay.delay_ms(ms);
    }
    fn irq(&mut self) -> bool {
        self.dio1.is_high().unwrap()
    }
    fn exchange(&mut self, bytes: &mut [u8]) -> Result<(), Fault> {
        // BUSY may assert shortly after the preceding rising NSS edge.
        self.delay.delay_us(2);
        for _ in 0..400 {
            if self.busy.is_low().unwrap() {
                self.nss.set_low().unwrap();
                let result = self.spi.transfer_in_place(bytes);
                self.nss.set_high().unwrap();
                return result.map_err(|_| Fault::Bus);
            }
            self.delay.delay_us(50);
        }
        Err(Fault::NotReady)
    }
}
