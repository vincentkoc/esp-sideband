# All downloaded build inputs stay in this checkout.
export RUSTUP_HOME := $(CURDIR)/.local/rustup
export CARGO_HOME := $(CURDIR)/.local/cargo
export CARGO_TARGET_DIR := $(CURDIR)/build/target
export MPLCONFIGDIR := $(CURDIR)/build/matplotlib
RUST_VERSION := 1.90.0
MCU := thumbv7em-none-eabihf
IMAGE = $(CARGO_TARGET_DIR)/$(MCU)/release/esp-sideband
CARGO := cargo +$(RUST_VERSION)
PYTHON ?= .venv/bin/python

.PHONY: toolchain firmware test-firmware test-host test
toolchain:
	rustup toolchain install $(RUST_VERSION) --profile minimal --target $(MCU) --no-self-update

firmware: export CARGO_TARGET_DIR := $(CARGO_TARGET_DIR)/usb
firmware:
	cd firmware && $(CARGO) build --locked --release --target $(MCU)
	python3 tools/check_image.py $(IMAGE)
	mkdir -p build/firmware
	cp $(IMAGE) build/firmware/esp-sideband-usb.elf

test-firmware:
	cd firmware && $(CARGO) test --locked --lib --features sx1262

test-host:
	$(PYTHON) -m unittest discover -s tests

test: test-host test-ui test-c6 test-firmware

.PHONY: ui test-ui c6-host test-c6 screenshots
ui:
	tools/build_ui.sh

test-ui:
	node --test tests/screen.test.mjs

C6_SOURCES := tests/c6_host.c firmware-c6-csi/main/motion.c firmware-c6-csi/main/view.c ui/sideband_ui.c
c6-host:
	kit=$$(tools/fetch_halfpane.sh) && $(CC) -std=c99 -O2 -Wall -Wextra -Werror -shared -fPIC -I$$kit \
	  $(C6_SOURCES) $$kit/halfpane.c $$kit/halfpane_icons.c -lm -o build/c6_host.so

test-c6: c6-host
	$(PYTHON) -m unittest tests.c6_screen

screenshots: c6-host
	$(PYTHON) -m tools.screenshots docs/screens

.PHONY: check-python dist
check-python:
	$(PYTHON) -m ruff check esp_sideband tests tools
	$(PYTHON) -m ruff format --check esp_sideband tests tools

dist:
	$(PYTHON) -m build

.PHONY: usb-helper
usb-helper:
	mkdir -p build
	$(CC) -std=c11 -Wall -Wextra -Werror -framework CoreFoundation -framework IOKit host/usb_identity.c -o build/usb-identity

.PHONY: firmware-lora
firmware-lora: export CARGO_TARGET_DIR := $(CARGO_TARGET_DIR)/sx1262
firmware-lora:
	cd firmware && $(CARGO) build --locked --release --target $(MCU) --features sx1262
	python3 tools/check_image.py $(IMAGE)
	mkdir -p build/firmware
	cp $(IMAGE) build/firmware/esp-sideband-sx1262-rx.elf
