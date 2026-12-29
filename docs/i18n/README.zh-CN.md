![黄昏时分，一位听众手持收音机，仰望城市上空的高塔](https://raw.githubusercontent.com/vincentkoc/esp-sideband/main/docs/esp-sideband.jpg)

# ESP-Sideband

从模拟 Wi-Fi 信号入手，把笔记本电脑或掌上 Linux 终端变成无线电实验室。

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB)](https://github.com/vincentkoc/esp-sideband/blob/main/pyproject.toml) [![Check](https://github.com/vincentkoc/esp-sideband/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/vincentkoc/esp-sideband/actions/workflows/check.yml) [![Sponsor vincentkoc](https://img.shields.io/badge/Sponsor-vincentkoc-b03b70)](https://github.com/sponsors/vincentkoc)

[English](https://github.com/vincentkoc/esp-sideband/blob/main/README.md) · **简体中文** · [日本語](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.ja.md) · [한국어](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.ko.md) · [Español](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.es.md) · [Français](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.fr.md) · [Deutsch](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.de.md) · [Русский](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.ru.md)

迈出一步，Wi-Fi 链路上会出现什么变化？演示模拟了这样一个场景：每隔 8 秒，就有人走过一次 Wi-Fi 信号的传播路径。控制台会绘出链路在各个频率上的变化，并标出短时突发活动。接上接收机后，你还可以比较 2.4 GHz 频段的不同信道、查看 433 MHz 信号，或读取气象传感器的数据。

## 无需无线电设备即可试用

请使用 Python 3.12 或更高版本。首次安装时会下载所需的 Python 依赖包。演示在本地运行，不会打开无线电设备。

```sh
git clone https://github.com/vincentkoc/esp-sideband.git
cd esp-sideband
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
esp-sideband serve --demo --port 8765
```

打开 [Wi-Fi 信道状态信息（CSI）视图](http://127.0.0.1:8765/?band=csi)。校准大约需要 11 秒。留意曲线越过中间虚线并变为橙色的瞬间，显示状态会从 **QUIET** 切换到 **MOTION**。按 **M** 可标记一次突发活动。

![模拟的 Wi-Fi 活动：曲线越过中间线并变为橙色，下方的热力图同时变亮](https://raw.githubusercontent.com/vincentkoc/esp-sideband/main/docs/screens/console-csi.png)

按 **Ctrl-C** 停止服务器。如果端口 `8765` 已被占用，请用 `--port` 指定其他端口，并相应修改网址。

### 其他查看方式

要在终端中查看，请保持服务器运行，在同一目录下另开一个终端，执行以下命令：

```sh
.venv/bin/esp-sideband tui --url http://127.0.0.1:8765 --band csi
```

要在单独的浏览器窗口中查看，请运行 `esp-sideband app --demo --band csi`。加上 `--pocket` 可将窗口大小设为 480 × 270。即使窗口由已打开的浏览器接管，启动器也会保持服务器运行，直到你按下 Ctrl-C。

### 生成测试信号

请新建一个 `build/` 目录来存放这些文件。`mkdir` 之后的前两条命令会生成一段双音信号的采样记录，并将频谱图保存为 `build/tone.png`。最后两条命令会合成一个 Mode S 帧并对其解码。检查结果中是否有 `"crc": "ok"`。

```sh
mkdir -p build
esp-sideband tone build/tone.cap20
esp-sideband spectrum build/tone.cap20 --rate 16000000 --output build/tone.png
esp-sideband adsb-demo build/frame.cap20
esp-sideband adsb-iq build/frame.cap20
```

运行 `esp-sideband capabilities` 可列出支持的模式。该命令不检查硬件。要查看参数，请运行 `esp-sideband <command> --help`。在源码检出目录中，运行 `python -m esp_sideband` 可使用同一套命令行工具。

## 选择接收机

先确定要测量什么。Python 工具负责分析和绘图。每个固件镜像只支持一种接收机配置。

| 任务 | 硬件与软件 | 入门指南 |
| --- | --- | --- |
| 比较 2.4 GHz 频段内 16 个中心频率上的能量 | XIAO ESP32-C6，运行独立的 ESP-SDR 突发采集固件镜像 | [扫频、比较与绘图](https://github.com/vincentkoc/esp-sideband/blob/main/docs/field.md) |
| 测量 Wi-Fi 链路的变化 | XIAO ESP32-C6，运行被动式 CSI 固件镜像 | [构建固件并流式传输 CSI](https://github.com/vincentkoc/esp-sideband/blob/main/firmware-c6-csi/README.md) |
| 扫描 433 MHz 频段或读取气象传感器数据 | 通过 SPI0.1 连接 CC1101 的 Linux 掌机 | [频段扫描与脉冲回放](https://github.com/vincentkoc/esp-sideband/blob/main/docs/weather.md) |
| 统计 ADS-B 和 AIS 消息数量 | 由 dump1090、rtl_ais 等外部解码器输出的文本 | [航空与航海数据流](https://github.com/vincentkoc/esp-sideband/blob/main/docs/airsea.md) |
| 检测实验室用的固定 915 MHz 数据包 | 外接 SX1262 的 XIAO nRF52840 Sense | [Nordic 固件](#nordic-固件) |

被动 CSI 镜像还可以脱离电脑，在[小型 OLED 显示屏](https://github.com/vincentkoc/esp-sideband/blob/main/firmware-c6-csi/README.md#optional-oled)上显示 **QUIET** 或 **MOTION**。两种 C6 固件镜像使用不同的协议，每次只选一种。在 macOS 上，若要查找串口设备并实时操作 C6，请先运行 `python -m pip install '.[usb]'` 安装依赖，再运行 `esp-sideband probe`。该命令会列出候选串口和 SPI 设备路径，但不会打开这些设备。选择前，请核对实际连接的开发板。在 Linux 上，若要访问本机连接的 CC1101，请运行 `python -m pip install '.[spi]'` 安装依赖。

## 保存会话

在控制台中，按 **H** 打开起始页，按 **1–5** 切换频段，按 **R** 请求按预设配置扫描，按 **M** 添加标记，按 **0** 打开菜单。选择 **SAVE SESSION**，然后停止演示。确保虚拟环境已激活，在下载文件所在的目录中运行以下命令，即可重新打开会话摘要：

```sh
esp-sideband serve --bundle esp-sideband.bundle.json
```

会话包保存的是摘要，不是波形记录。它可以包含基线和活动期间的能量报告、最近一次 1 GHz 以下频段的扫描结果、航空和航海消息计数，以及标记。Air-Sea 页面按类型统计消息数量，并不追踪飞机或船舶。会话包不包含原始 CSI、USB 设备标识数据或完整的事件流，但会包含标记标签，因此请勿在标签中写入可识别个人身份的信息。

**请仅在 localhost 上开放控制台。** 服务器默认监听回环地址。任何能访问控制台的人都可以查看其状态并触发已配置的操作。请勿公开原始 CSI CSV 文件、设备绑定信息、USB 设备清单、接收机日志或闪存备份。C6 导出的 CSV 文件中包含链路的 MAC 地址。

## Nordic 固件

`make firmware` 用于构建 USB 控制固件镜像。`make firmware-lora` 还会加入固定的 SX1262 接收配置，适用于配备 32 MHz 晶振并通过 DIO2 控制射频开关的模块。[引脚分配](https://github.com/vincentkoc/esp-sideband/blob/main/firmware/src/sx1262_board.rs)和[接收配置](https://github.com/vincentkoc/esp-sideband/blob/main/firmware/src/lora.rs)都会编译到镜像中。两个构建目标都会先检查 ARM 应用程序槽位，再将 ELF 文件复制到 `build/firmware/`。LoRa 镜像可以在可选的 SSD1306 显示屏（128 × 64，SDA 接 D4，SCL 接 D5）上显示结果。构建时需要带有 newlib 的 `arm-none-eabi-gcc`。

### 在 macOS 上核验开发板

使用原生 USB 辅助程序时，请在 macOS 上检出源码。运行 `make usb-helper`，然后在源码目录之外准备一个仅文件所有者可访问的 JSON 文件。文件中必须有且仅有四个字段，值均为字符串。将 `vid` 设为 `2886`，`pid` 设为 `8045`，`port` 设为已核实的串口呼出设备路径，`location` 设为 USB 物理位置 ID，格式为 `0x` 后跟八位小写十六进制数。位置 ID 不能为零。将 `BINDING` 设为该文件的路径，将 `PORT` 设为上述同一已核实的串口路径。

```sh
python -m esp_sideband device select --binding "$BINDING" --port "$PORT"
python -m esp_sideband device caps --binding "$BINDING" --port "$PORT"
```

`select` 会核验所有权和设备身份，不会打开串口设备。`caps` 会打开已核实的设备，查询其当前运行的固件。使用外接无线电模块的配置时，`device lora-rx` 会在一个接收窗口内检查是否收到八字节标记 `SIDEBAND`。

## 构建与测试

请从没有本地改动的源码检出目录开始，先激活虚拟环境。安装和设置工具链时会下载依赖项。构建 Rust 目标需要 rustup。ESP32-C6 固件使用 [Docker 中的 ESP-IDF](https://github.com/vincentkoc/esp-sideband/blob/main/firmware-c6-csi/README.md) 构建。

```sh
python -m pip install '.[dev]'
make check-python test-host
make toolchain
make test-firmware firmware firmware-lora
make dist
```

`make dist` 会在 `dist/` 目录中生成源码压缩包和 Python wheel 包。源码压缩包包含固件项目、测试、指南和 macOS 辅助程序的源码。wheel 包包含 Python 工具。这些命令不会发布软件包，也不会向硬件刷写固件。
