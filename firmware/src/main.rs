#![no_std]
#![no_main]

use cortex_m_rt::entry;
use nrf52840_hal::{
    pac,
    usbd::{UsbPeripheral, Usbd},
    Clocks,
};
use panic_halt as _;
use usb_device::class_prelude::UsbBusAllocator;
use usb_device::prelude::*;
use usbd_serial::SerialPort;
use wavedeck::{Command, Line};

#[entry]
fn main() -> ! {
    let board = pac::Peripherals::take().unwrap();
    let clocks = Clocks::new(board.CLOCK).enable_ext_hfosc();
    let bus = UsbBusAllocator::new(Usbd::new(UsbPeripheral::new(board.USBD, &clocks)));
    let mut serial = SerialPort::new(&bus);
    let strings = StringDescriptors::default().product("WaveDeck XIAO Sense");
    let mut usb = UsbDeviceBuilder::new(&bus, UsbVidPid(0x2886, 0x8045))
        .strings(&[strings])
        .unwrap()
        .device_class(usbd_serial::USB_CLASS_CDC)
        .build();

    let mut line = Line::default();
    let mut pending: &[u8] = &[];
    loop {
        usb.poll(&mut [&mut serial]);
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
                    Command::Caps => b"WD/1 USB LORA=NONE RF=IDLE\n",
                    Command::Ping => b"WD/1 PONG\n",
                    Command::ReceiveLabPacket => b"WD/1 ERR NO_RADIO\n",
                    Command::Invalid => b"WD/1 ERR COMMAND\n",
                };
            }
        }
    }
}
