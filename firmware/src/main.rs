#![no_std]
#![no_main]

use cortex_m_rt::entry;
use esp_sideband::{Command, Line};
use nrf52840_hal::{
    pac,
    usbd::{UsbPeripheral, Usbd},
    Clocks,
};
use panic_halt as _;
use usb_device::class_prelude::UsbBusAllocator;
use usb_device::prelude::*;
use usbd_serial::SerialPort;

#[cfg(feature = "sx1262")]
mod sx1262_board;
#[cfg(feature = "sx1262")]
use esp_sideband::{
    oled::Oled,
    screen::{Doing, Room, Screen, Tally},
};

#[cfg(feature = "sx1262")]
fn show(screen: &mut Option<Screen<sx1262_board::DisplayWires>>, doing: Doing, tally: Tally) {
    if let Some(screen) = screen {
        let _ = screen.show(doing, tally);
    }
}

#[entry]
fn main() -> ! {
    let board = pac::Peripherals::take().unwrap();
    #[cfg(feature = "sx1262")]
    let (mut radio, wires) = {
        let core = cortex_m::Peripherals::take().unwrap();
        let delay = cortex_m::delay::Delay::new(core.SYST, 64_000_000);
        sx1262_board::Radio::new(board.P0, board.P1, board.SPIM2, delay)
    };
    #[cfg(feature = "sx1262")]
    let mut oled = Oled::find(wires);
    #[cfg(feature = "sx1262")]
    let mut screen = oled
        .as_mut()
        .and_then(|oled| Screen::new(cortex_m::singleton!(: Room = Room::new())?, oled).ok());
    #[cfg(feature = "sx1262")]
    let (mut doing, mut shown, mut tally) = (Doing::Ready, Doing::Ready, Tally::default());
    let clocks = Clocks::new(board.CLOCK).enable_ext_hfosc();
    let bus = UsbBusAllocator::new(Usbd::new(UsbPeripheral::new(board.USBD, &clocks)));
    let mut serial = SerialPort::new(&bus);
    let strings = StringDescriptors::default().product("ESP-Sideband XIAO Sense");
    let mut usb = UsbDeviceBuilder::new(&bus, UsbVidPid(0x2886, 0x8045))
        .strings(&[strings])
        .unwrap()
        .device_class(usbd_serial::USB_CLASS_CDC)
        .build();

    let mut line = Line::default();
    let mut pending: &[u8] = &[];
    loop {
        usb.poll(&mut [&mut serial]);
        #[cfg(feature = "sx1262")]
        if pending.is_empty() && doing != shown {
            show(&mut screen, doing, tally);
            shown = doing;
        }
        if usb.state() != UsbDeviceState::Configured || !serial.dtr() {
            line = Line::default();
            pending = &[];
            continue;
        }
        if !pending.is_empty() {
            if let Ok(count) = serial.write(pending) {
                pending = &pending[count..];
            }
            continue;
        }
        let mut byte = [0];
        if let Ok(1) = serial.read(&mut byte) {
            if let Some(command) = line.push(byte[0]) {
                pending = match command {
                    #[cfg(feature = "sx1262")]
                    Command::Caps => b"SB/1 USB LORA=SX1262_RX RF=IDLE\n",
                    #[cfg(not(feature = "sx1262"))]
                    Command::Caps => b"SB/1 USB LORA=NONE RF=IDLE\n",
                    Command::Ping => b"SB/1 PONG\n",
                    #[cfg(feature = "sx1262")]
                    Command::ReceiveLabPacket => {
                        use esp_sideband::lora::{receive, Outcome};
                        show(&mut screen, Doing::Listening, tally);
                        shown = Doing::Listening;
                        let result = receive(&mut radio, || {
                            usb.poll(&mut [&mut serial]);
                            usb.state() == UsbDeviceState::Configured && serial.dtr()
                        });
                        doing = tally.add(&result);
                        match result {
                            Ok(Outcome::Match) => b"SB/1 LAB MATCH\n",
                            Ok(Outcome::Miss) => b"SB/1 LAB MISS\n",
                            Ok(Outcome::Timeout) => b"SB/1 LAB TIMEOUT\n",
                            Err(_) => b"SB/1 ERR RADIO\n",
                        }
                    }
                    #[cfg(not(feature = "sx1262"))]
                    Command::ReceiveLabPacket => b"SB/1 ERR NO_RADIO\n",
                    Command::Invalid => b"SB/1 ERR COMMAND\n",
                };
            }
        }
    }
}
