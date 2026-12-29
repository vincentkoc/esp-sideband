![해 질 무렵, 휴대용 무전기를 든 사람이 도시 위로 솟은 전파탑을 올려다본다](https://raw.githubusercontent.com/vincentkoc/esp-sideband/main/docs/esp-sideband.jpg)

# ESP-Sideband

모의 Wi-Fi 신호로 시작해 노트북이나 휴대용 Linux 단말기를 무선 신호 실험실로 바꿔 보세요.

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB)](https://github.com/vincentkoc/esp-sideband/blob/main/pyproject.toml) [![Check](https://github.com/vincentkoc/esp-sideband/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/vincentkoc/esp-sideband/actions/workflows/check.yml) [![Sponsor vincentkoc](https://img.shields.io/badge/Sponsor-vincentkoc-b03b70)](https://github.com/sponsors/vincentkoc)

[English](https://github.com/vincentkoc/esp-sideband/blob/main/README.md) · [简体中文](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.zh-CN.md) · [日本語](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.ja.md) · **한국어** · [Español](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.es.md) · [Français](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.fr.md) · [Deutsch](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.de.md) · [Русский](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.ru.md)

사람이 걸어가면 Wi-Fi 신호가 어떻게 달라질까요? 데모에서는 8초마다 사람이 신호 경로를 가로지르는 상황을 재현합니다. 콘솔은 주파수별 변화를 그래프로 보여 주고 활동이 급증하는 구간을 표시합니다. 수신기를 연결하면 2.4 GHz 채널을 비교하거나 433 MHz 신호를 살펴보고 기상 센서 값을 읽을 수도 있습니다.

## 수신기 없이 체험하기

Python 3.12 이상이 필요합니다. 처음 설치할 때 필요한 Python 패키지를 다운로드합니다. 데모는 무선 장치에 연결하지 않고 로컬에서 실행됩니다.

```sh
git clone https://github.com/vincentkoc/esp-sideband.git
cd esp-sideband
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
esp-sideband serve --demo --port 8765
```

[Wi-Fi 채널 상태 정보(CSI) 화면](http://127.0.0.1:8765/?band=csi)을 여세요. 보정에는 약 11초가 걸립니다. 곡선이 가운데 점선을 넘어 주황색으로 바뀌고 표시가 **QUIET**에서 **MOTION**으로 바뀌는지 확인하세요. **M**을 눌러 해당 구간에 표시를 남길 수 있습니다.

![모의 Wi-Fi 신호: 곡선이 가운데 선을 넘어 주황색으로 바뀌고 아래 히트맵이 밝아진다](https://raw.githubusercontent.com/vincentkoc/esp-sideband/main/docs/screens/console-csi.png)

서버를 종료하려면 **Ctrl-C**를 누르세요. `8765` 포트가 사용 중이면 `--port`로 다른 포트를 지정하고 URL도 바꾸세요.

### 다른 화면으로 보기

터미널에서 보려면 서버를 켜 둔 채 같은 디렉터리에서 두 번째 터미널을 여세요.

```sh
.venv/bin/esp-sideband tui --url http://127.0.0.1:8765 --band csi
```

별도의 브라우저 창을 열려면 `esp-sideband app --demo --band csi`를 실행하세요. `--pocket`을 추가하면 480 × 270 크기로 열립니다. 기존 브라우저에서 창을 열더라도 실행기는 Ctrl-C를 누를 때까지 서버를 유지합니다.

### 테스트 신호 만들기

파일을 저장할 새 `build/` 디렉터리를 사용하세요. `mkdir` 다음의 두 명령은 두 주파수의 신호를 합성해 기록하고 스펙트럼을 `build/tone.png`로 저장합니다. 마지막 두 명령은 모의 Mode S 프레임을 생성하고 디코딩합니다. 결과에 `"crc": "ok"`가 있는지 확인하세요.

```sh
mkdir -p build
esp-sideband tone build/tone.cap20
esp-sideband spectrum build/tone.cap20 --rate 16000000 --output build/tone.png
esp-sideband adsb-demo build/frame.cap20
esp-sideband adsb-iq build/frame.cap20
```

`esp-sideband capabilities`는 하드웨어를 검사하지 않고 지원하는 모드만 나열합니다. 인수는 `esp-sideband <command> --help`로 확인하세요. 소스 디렉터리에서는 `python -m esp_sideband`로 같은 CLI를 실행할 수 있습니다.

## 수신기 선택

먼저 측정할 항목을 정하세요. Python 도구가 데이터를 분석하고 그래프를 그립니다. 펌웨어 이미지 하나당 수신기 프로필 하나를 지원합니다.

| 측정 항목 | 하드웨어 및 소프트웨어 | 안내 |
| --- | --- | --- |
| 2.4 GHz 대역의 중심 주파수 16개에서 에너지 비교 | 별도의 ESP-SDR 버스트 이미지를 설치한 XIAO ESP32-C6 | [주파수 스윕, 비교 및 시각화](https://github.com/vincentkoc/esp-sideband/blob/main/docs/field.md) |
| Wi-Fi 링크의 변화 측정 | 수동 수신용 CSI 이미지를 설치한 XIAO ESP32-C6 | [CSI 빌드 및 스트리밍](https://github.com/vincentkoc/esp-sideband/blob/main/firmware-c6-csi/README.md) |
| 433 MHz 대역 조사 또는 기상 센서 값 읽기 | SPI0.1에 CC1101을 연결한 휴대용 Linux 단말기 | [대역 스캔 및 펄스 재생](https://github.com/vincentkoc/esp-sideband/blob/main/docs/weather.md) |
| ADS-B 및 AIS 메시지 수 집계 | dump1090 또는 rtl_ais 같은 외부 디코더의 텍스트 출력 | [항공 및 해상 데이터](https://github.com/vincentkoc/esp-sideband/blob/main/docs/airsea.md) |
| 915 MHz 실험용 고정 패킷 수신 확인 | 외부 SX1262를 연결한 XIAO nRF52840 Sense | [Nordic 펌웨어](#nordic-펌웨어) |

패시브 CSI 이미지는 컴퓨터 없이 [소형 OLED 디스플레이](https://github.com/vincentkoc/esp-sideband/blob/main/firmware-c6-csi/README.md#optional-oled)에 **QUIET** 또는 **MOTION**을 표시할 수도 있습니다. 두 C6 이미지는 서로 다른 프로토콜을 사용하므로 한 번에 하나만 사용하세요. macOS에서 직렬 포트를 찾고 C6에 실시간 명령을 보내려면 `python -m pip install '.[usb]'`로 설치한 뒤 `esp-sideband probe`를 실행하세요. 이 명령은 직렬 포트 후보와 SPI 장치 경로를 열지 않고 목록만 보여 줍니다. 선택하기 전에 실제 보드를 확인하세요. Linux에서 로컬 CC1101에 접근하려면 `python -m pip install '.[spi]'`를 실행하세요.

## 세션 저장

콘솔에서 **H**로 시작 페이지를 열고, **1–5**로 대역을 전환하고, **R**로 미리 설정한 스캔을 요청하고, **M**으로 표시를 추가합니다. **0**으로 메뉴를 열고 **SAVE SESSION**을 선택한 뒤 데모를 종료하세요. 가상 환경을 활성화한 상태에서 다운로드한 파일이 있는 디렉터리로 이동해 다음 명령으로 요약을 다시 여세요.

```sh
esp-sideband serve --bundle esp-sideband.bundle.json
```

번들은 파형 기록이 아니라 세션 요약입니다. 기준 상태와 활동 상태의 에너지 보고서, 최근 1 GHz 미만 대역 스캔, 항공 및 해상 메시지 수와 표시를 담을 수 있습니다. Air-Sea 페이지는 메시지 수를 유형별로 보여 줄 뿐, 항공기나 선박을 추적하지 않습니다. 원시 CSI, USB 식별 정보와 전체 이벤트 내역은 번들에 포함되지 않습니다. 표시의 이름은 저장되므로 신원을 알 수 있는 내용을 넣지 마세요.

**콘솔은 localhost에서만 사용하세요.** 기본 설정은 루프백입니다. 콘솔에 접근할 수 있는 사람은 누구나 상태를 보고 설정된 동작을 실행할 수 있습니다. 원시 CSI CSV, 장치 바인딩, USB 목록, 수신기 로그와 플래시 백업을 공개하지 마세요. C6의 CSV에는 링크의 MAC 주소가 포함됩니다.

## Nordic 펌웨어

`make firmware`는 USB 제어 이미지를 빌드합니다. `make firmware-lora`는 32 MHz 수정 발진자와 DIO2 RF 스위칭을 사용하는 모듈용 고정 SX1262 수신 프로필을 추가합니다. [핀 배치](https://github.com/vincentkoc/esp-sideband/blob/main/firmware/src/sx1262_board.rs)와 [수신 프로필](https://github.com/vincentkoc/esp-sideband/blob/main/firmware/src/lora.rs)은 이미지에 컴파일됩니다. 두 빌드 대상 모두 ARM 애플리케이션 슬롯을 확인한 뒤 ELF를 `build/firmware/`에 복사합니다. LoRa 이미지는 선택 사항인 SSD1306 디스플레이(128 × 64, SDA는 D4, SCL은 D5)에 결과를 표시할 수 있습니다. 빌드하려면 newlib이 포함된 `arm-none-eabi-gcc`가 필요합니다.

### macOS에서 보드 확인

macOS용 네이티브 USB 도우미는 소스 디렉터리에서 빌드하세요. `make usb-helper`를 실행한 뒤 소스 디렉터리 밖에 소유자만 접근할 수 있는 JSON 파일을 준비하세요. 필드는 정확히 네 개이며 모두 문자열입니다. `vid`는 `2886`, `pid`는 `8045`, `port`는 확인한 콜아웃 장치 경로로 지정합니다. `location`에는 `0x` 뒤에 소문자 16진수 여덟 자리를 붙여 실제 USB 위치 ID를 입력하세요. ID는 0이 아니어야 합니다. `BINDING`은 파일 경로로, `PORT`는 앞서 확인한 동일한 포트로 설정하세요.

```sh
python -m esp_sideband device select --binding "$BINDING" --port "$PORT"
python -m esp_sideband device caps --binding "$BINDING" --port "$PORT"
```

`select`는 직렬 장치를 열지 않고 소유권과 장치 식별 정보를 확인합니다. `caps`는 확인된 장치를 열고 실행 중인 펌웨어에 질의합니다. 외부 무선 모듈 프로필에서 `device lora-rx`는 한 번의 수신 구간 동안 8바이트 표식 `SIDEBAND`를 확인합니다.

## 빌드 및 테스트

변경 사항이 없는 소스 디렉터리에서 가상 환경을 활성화한 뒤 시작하세요. 설치와 도구 모음 설정 단계에서 의존성을 다운로드합니다. Rust 빌드에는 rustup이 필요합니다. ESP32-C6 빌드에는 [Docker의 ESP-IDF](https://github.com/vincentkoc/esp-sideband/blob/main/firmware-c6-csi/README.md)를 사용합니다.

```sh
python -m pip install '.[dev]'
make check-python test-host
make toolchain
make test-firmware firmware firmware-lora
make dist
```

`make dist`는 `dist/`에 소스 아카이브와 Python 휠을 만듭니다. 소스 아카이브에는 펌웨어 프로젝트, 테스트, 안내 문서와 macOS 도우미 소스가 포함됩니다. 휠에는 Python 도구가 들어 있습니다. 이 명령들은 패키지를 게시하거나 하드웨어에 펌웨어를 기록하지 않습니다.
