![夕暮れの街にそびえる鉄塔を、携帯ラジオを手にした人が見上げている](https://raw.githubusercontent.com/vincentkoc/esp-sideband/main/docs/esp-sideband.jpg)

# ESP-Sideband

模擬 Wi-Fi 信号を使った実験から始めて、ノート PC やポケットサイズの Linux 端末を無線の実験室に変えてみましょう。

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB)](https://github.com/vincentkoc/esp-sideband/blob/main/pyproject.toml) [![Check](https://github.com/vincentkoc/esp-sideband/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/vincentkoc/esp-sideband/actions/workflows/check.yml) [![Sponsor vincentkoc](https://img.shields.io/badge/Sponsor-vincentkoc-b03b70)](https://github.com/sponsors/vincentkoc)

[English](https://github.com/vincentkoc/esp-sideband/blob/main/README.md) · [简体中文](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.zh-CN.md) · **日本語** · [한국어](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.ko.md) · [Español](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.es.md) · [Français](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.fr.md) · [Deutsch](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.de.md) · [Русский](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.ru.md)

人が一歩踏み出すと、Wi-Fi リンクにはどんな変化が現れるでしょうか。デモでは、8 秒ごとに人が Wi-Fi の電波の通り道を横切る様子をシミュレートします。コンソールには周波数ごとにリンクの変化がグラフで表示され、短時間に大きな変化が起きた箇所が示されます。受信機をつなげば、2.4 GHz 帯のチャネルを比較したり、433 MHz の信号を調べたり、気象センサーの値を読み取ったりできます。

## 無線機なしで試す

Python 3.12 以降を使ってください。初回のインストール時に、必要な Python パッケージがダウンロードされます。デモは無線機にアクセスせず、ローカルで動作します。

```sh
git clone https://github.com/vincentkoc/esp-sideband.git
cd esp-sideband
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
esp-sideband serve --demo --port 8765
```

[Wi-Fi のチャネル状態情報（CSI）画面](http://127.0.0.1:8765/?band=csi)を開きます。キャリブレーションには約 11 秒かかります。曲線が中央の点線を超えてオレンジ色になり、表示が **QUIET** から **MOTION** に切り替わる様子を確認してください。**M** キーを押すと、その変化にマークを付けられます。

![Wi-Fi の変化をシミュレートした画面。曲線が中央の線を超えてオレンジ色になり、下のヒートマップが明るくなっている](https://raw.githubusercontent.com/vincentkoc/esp-sideband/main/docs/screens/console-csi.png)

**Ctrl-C** でサーバーを停止します。ポート `8765` が使用中の場合は、`--port` で別のポートを指定し、URL のポート番号も合わせて変更してください。

### その他の表示方法

ターミナルで表示するには、サーバーを起動したまま同じディレクトリでもう一つターミナルを開き、次のコマンドを実行します。

```sh
.venv/bin/esp-sideband tui --url http://127.0.0.1:8765 --band csi
```

ブラウザーの別ウィンドウで表示するには、`esp-sideband app --demo --band csi` を実行します。`--pocket` を付けると、ウィンドウのサイズが 480 × 270 になります。起動済みのブラウザーがウィンドウを引き継いだ場合でも、ランチャーは Ctrl-C を押すまでサーバーを動かし続けます。

### テスト信号を作る

ファイルの保存先には、新しい `build/` ディレクトリを使ってください。`mkdir` に続く最初の 2 つのコマンドで、ツートーン信号の記録データを生成し、そのスペクトルを `build/tone.png` に描画します。最後の 2 つのコマンドでは、Mode S フレームを合成してデコードします。結果に `"crc": "ok"` と表示されることを確認してください。

```sh
mkdir -p build
esp-sideband tone build/tone.cap20
esp-sideband spectrum build/tone.cap20 --rate 16000000 --output build/tone.png
esp-sideband adsb-demo build/frame.cap20
esp-sideband adsb-iq build/frame.cap20
```

`esp-sideband capabilities` を実行すると、対応モードの一覧が表示されます。ハードウェアの確認は行いません。引数の確認には `esp-sideband <command> --help` を使ってください。ソースをチェックアウトしたディレクトリでは、`python -m esp_sideband` で同じ CLI を実行できます。

## 受信機を選ぶ

まず、何を測定するかを決めます。解析とグラフの作成には Python ツールを使います。各ファームウェアイメージが対応する受信機プロファイルは 1 種類です。

| 目的 | ハードウェアとソフトウェア | はじめに読むガイド |
| --- | --- | --- |
| 2.4 GHz 帯の 16 の中心周波数でエネルギーを比較する | 別途用意された ESP-SDR バースト収集用イメージを実行する XIAO ESP32-C6 | [スイープ、比較、グラフの作成](https://github.com/vincentkoc/esp-sideband/blob/main/docs/field.md) |
| Wi-Fi リンクの変化を測定する | パッシブ CSI 用イメージを実行する XIAO ESP32-C6 | [ビルドと CSI のストリーミング](https://github.com/vincentkoc/esp-sideband/blob/main/firmware-c6-csi/README.md) |
| 433 MHz 帯を調べる、または気象センサーの値を読み取る | SPI0.1 に CC1101 を接続した携帯型 Linux 端末 | [帯域のスキャンとパルスの再生](https://github.com/vincentkoc/esp-sideband/blob/main/docs/weather.md) |
| ADS-B と AIS のメッセージを数える | dump1090 や rtl_ais などの外部デコーダーが出力するテキスト | [航空・海上のデータフィード](https://github.com/vincentkoc/esp-sideband/blob/main/docs/airsea.md) |
| 実験用の固定 915 MHz パケットを検出する | SX1262 を外付けした XIAO nRF52840 Sense | [Nordic 向けファームウェア](#nordic-向けファームウェア) |

パッシブ CSI イメージは、[小型 OLED ディスプレイ](https://github.com/vincentkoc/esp-sideband/blob/main/firmware-c6-csi/README.md#optional-oled)に **QUIET** または **MOTION** を表示でき、コンピューターなしでも使えます。C6 用の 2 つのイメージは、それぞれ異なるプロトコルを使います。一度に使うイメージは 1 つだけ選んでください。macOS でシリアルポートを検出して実機の C6 を操作するには、`python -m pip install '.[usb]'` で必要なパッケージをインストールし、`esp-sideband probe` を実行します。候補となるシリアルポートと SPI デバイスのパスが一覧表示されますが、デバイスは開きません。選択する前に、実際に接続されているボードを確認してください。Linux でローカルの CC1101 にアクセスするには、`python -m pip install '.[spi]'` で必要なパッケージをインストールします。

## セッションを保存する

コンソールでは **H** でスタートページを開き、**1–5** で周波数帯を切り替え、**R** で設定済みのスキャンを要求し、**M** でマークを追加します。**0** でメニューを開き、**SAVE SESSION** を選択してから、デモを停止します。概要をもう一度開くには、仮想環境を有効にした状態で、ダウンロードしたファイルがあるディレクトリから次のコマンドを実行します。

```sh
esp-sideband serve --bundle esp-sideband.bundle.json
```

バンドルに保存されるのはセッションの概要で、波形の記録ではありません。ベースラインと活動時のエネルギーレポート、直近の 1 GHz 未満の帯域のスキャン結果、航空・海上メッセージの件数、マークなどが含まれる場合があります。Air-Sea ページではメッセージの件数を種類別に表示します。航空機や船舶を追跡するものではありません。バンドルには生の CSI データ、USB デバイスの識別情報、イベントフィードの全履歴は含まれません。マークのラベルは含まれるので、個人を特定できる情報はラベルに入れないでください。

**コンソールは localhost でのみ利用できる状態にしてください。** サーバーはデフォルトでループバックアドレスを使います。コンソールにアクセスできる人は誰でも、状態を確認し、設定済みの操作を実行できます。生の CSI データを含む CSV ファイル、デバイスのバインディング情報、USB デバイスの一覧、受信機のログ、フラッシュメモリのバックアップは非公開にしてください。C6 の CSV ファイルにはリンクの MAC アドレスが含まれます。

## Nordic 向けファームウェア

`make firmware` は USB 制御用イメージをビルドします。`make firmware-lora` はこれに、32 MHz の水晶振動子を搭載し、DIO2 で RF スイッチを制御するモジュール向けの固定 SX1262 受信プロファイルを追加します。[ピン配置](https://github.com/vincentkoc/esp-sideband/blob/main/firmware/src/sx1262_board.rs)と[受信プロファイル](https://github.com/vincentkoc/esp-sideband/blob/main/firmware/src/lora.rs)はイメージに組み込まれます。どちらのターゲットも、ARM アプリケーション用のスロットを確認してから ELF ファイルを `build/firmware/` にコピーします。LoRa イメージは、任意で接続した SSD1306 ディスプレイ（128 × 64、SDA は D4、SCL は D5）に結果を表示できます。ビルドには newlib 付きの `arm-none-eabi-gcc` が必要です。

### macOS でボードを確認する

ネイティブ USB ヘルパーを使うには、macOS 上でソースをチェックアウトします。`make usb-helper` を実行し、チェックアウト先の外に、所有者だけがアクセスできる JSON ファイルを用意してください。フィールドは次の 4 つだけで、値はすべて文字列にします。`vid` には `2886`、`pid` には `8045`、`port` には確認済みのシリアルポートのコールアウトデバイスのパス、`location` には USB の物理的な位置 ID を指定します。位置 ID は `0x` の後に小文字の 16 進数を 8 桁続けた形式で、ゼロは指定できません。`BINDING` にはこのファイルのパスを、`PORT` には先ほど確認したものと同じポートのパスを設定してください。

```sh
python -m esp_sideband device select --binding "$BINDING" --port "$PORT"
python -m esp_sideband device caps --binding "$BINDING" --port "$PORT"
```

`select` はシリアルデバイスを開かずに、所有権とデバイスの識別情報を確認します。`caps` は確認済みのデバイスを開き、稼働中のファームウェアに問い合わせます。外付け無線機用のプロファイルでは、`device lora-rx` が 1 回の受信ウィンドウ内に 8 バイトのマーカー `SIDEBAND` を受信したかどうかを確認します。

## ビルドとテスト

ローカルに変更のないチェックアウトから、仮想環境を有効にした状態で始めてください。インストール時とツールチェーンのセットアップ時に依存パッケージがダウンロードされます。Rust のターゲットには rustup が必要です。ESP32-C6 のビルドには [Docker 上の ESP-IDF](https://github.com/vincentkoc/esp-sideband/blob/main/firmware-c6-csi/README.md) を使います。

```sh
python -m pip install '.[dev]'
make check-python test-host
make toolchain
make test-firmware firmware firmware-lora
make dist
```

`make dist` は `dist/` にソースアーカイブと Python の wheel パッケージを作成します。ソースアーカイブには、ファームウェアの各プロジェクト、テスト、ガイド、macOS 用ヘルパーのソースコードが含まれます。wheel パッケージには Python ツールが含まれます。これらのコマンドでパッケージを公開したり、実機にファームウェアを書き込んだりすることはありません。
