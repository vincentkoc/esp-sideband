![Una persona con una radio portátil alza la vista hacia una torre que se eleva sobre la ciudad al anochecer](https://raw.githubusercontent.com/vincentkoc/esp-sideband/main/docs/esp-sideband.jpg)

# ESP-Sideband

Convierte un portátil o un terminal Linux de bolsillo en un laboratorio de radio. Empieza con una señal Wi-Fi simulada.

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB)](https://github.com/vincentkoc/esp-sideband/blob/main/pyproject.toml) [![Check](https://github.com/vincentkoc/esp-sideband/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/vincentkoc/esp-sideband/actions/workflows/check.yml) [![Sponsor vincentkoc](https://img.shields.io/badge/Sponsor-vincentkoc-b03b70)](https://github.com/sponsors/vincentkoc)

[English](https://github.com/vincentkoc/esp-sideband/blob/main/README.md) · [简体中文](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.zh-CN.md) · [日本語](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.ja.md) · [한국어](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.ko.md) · **Español** · [Français](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.fr.md) · [Deutsch](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.de.md) · [Русский](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.ru.md)

¿Cómo se refleja una pisada en un enlace Wi-Fi? La demo simula el paso de una persona a través de la señal cada ocho segundos. La consola muestra en un gráfico cómo varía el enlace en cada frecuencia y señala las ráfagas de actividad. Si conectas un receptor, puedes comparar canales de 2,4 GHz, examinar señales de 433 MHz o leer datos de sensores meteorológicos.

## Pruébalo sin radio

Usa Python 3.12 o posterior. La primera instalación descarga las dependencias de Python. La demo se ejecuta en tu equipo sin abrir ningún dispositivo de radio.

```sh
git clone https://github.com/vincentkoc/esp-sideband.git
cd esp-sideband
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
esp-sideband serve --demo --port 8765
```

Abre la [vista de información del estado del canal Wi-Fi (CSI)](http://127.0.0.1:8765/?band=csi). Espera unos 11 segundos a que termine la calibración. Fíjate en cómo la curva cruza la línea de puntos central y se vuelve naranja cuando el indicador pasa de **QUIET** a **MOTION**. Pulsa **M** para marcar una ráfaga.

![Actividad Wi-Fi simulada: la curva supera la línea central y se vuelve naranja mientras se ilumina el mapa de calor inferior](https://raw.githubusercontent.com/vincentkoc/esp-sideband/main/docs/screens/console-csi.png)

Detén el servidor con **Ctrl-C**. Si el puerto `8765` está ocupado, elige otro con `--port` y actualiza la URL para que coincida.

### Otras vistas

Para usar la vista de terminal, deja el servidor en marcha y abre otro terminal en el mismo directorio.

```sh
.venv/bin/esp-sideband tui --url http://127.0.0.1:8765 --band csi
```

Para abrir una ventana independiente del navegador, ejecuta `esp-sideband app --demo --band csi`. Añade `--pocket` para usar una resolución de 480 × 270. El lanzador mantiene el servidor en marcha hasta que pulses Ctrl-C, incluso si una instancia del navegador ya abierta se hace cargo de la ventana.

### Genera una señal de prueba

Usa un directorio `build/` nuevo para estos archivos. Los dos primeros comandos después de `mkdir` generan una grabación de dos tonos y guardan el gráfico de su espectro en `build/tone.png`. Los dos últimos generan y decodifican una trama sintética de Modo S. Busca `"crc": "ok"` en el resultado.

```sh
mkdir -p build
esp-sideband tone build/tone.cap20
esp-sideband spectrum build/tone.cap20 --rate 16000000 --output build/tone.png
esp-sideband adsb-demo build/frame.cap20
esp-sideband adsb-iq build/frame.cap20
```

Ejecuta `esp-sideband capabilities` para ver los modos compatibles. Este comando no comprueba el hardware. Usa `esp-sideband <command> --help` para consultar los argumentos. Desde una copia local del código fuente, `python -m esp_sideband` ejecuta la misma interfaz de línea de comandos.

## Elige un receptor

Primero decide qué quieres medir. Las herramientas de Python se encargan del análisis y de los gráficos. Cada imagen de firmware admite un único perfil de receptor.

| Tarea | Hardware y software | Por dónde empezar |
| --- | --- | --- |
| Comparar la energía en 16 frecuencias centrales repartidas por la banda de 2,4 GHz | XIAO ESP32-C6 con la imagen independiente de ESP-SDR para ráfagas | [Barrido, comparación y gráficos](https://github.com/vincentkoc/esp-sideband/blob/main/docs/field.md) |
| Medir cambios en un enlace Wi-Fi | XIAO ESP32-C6 con la imagen de captura pasiva de CSI | [Compilar el firmware y transmitir datos CSI](https://github.com/vincentkoc/esp-sideband/blob/main/firmware-c6-csi/README.md) |
| Explorar la banda de 433 MHz o leer datos de sensores meteorológicos | Dispositivo Linux de mano con un CC1101 en SPI0.1 | [Barridos de banda y reproducción de pulsos](https://github.com/vincentkoc/esp-sideband/blob/main/docs/weather.md) |
| Contar mensajes ADS-B y AIS | Texto de un decodificador externo como dump1090 o rtl_ais | [Fuentes de datos aéreos y marítimos](https://github.com/vincentkoc/esp-sideband/blob/main/docs/airsea.md) |
| Comprobar si se recibe un paquete de laboratorio fijo a 915 MHz | XIAO nRF52840 Sense con un SX1262 externo | [Firmware para Nordic](#firmware-para-nordic) |

La imagen de CSI pasiva también puede mostrar **QUIET** o **MOTION** en una [pequeña pantalla OLED](https://github.com/vincentkoc/esp-sideband/blob/main/firmware-c6-csi/README.md#optional-oled), sin ordenador. Las dos imágenes para el C6 usan protocolos distintos. Elige una sola imagen a la vez. Para detectar puertos serie y enviar comandos en directo al C6 en macOS, instala las dependencias con `python -m pip install '.[usb]'` y ejecuta `esp-sideband probe`. El inventario enumera los posibles puertos serie y las rutas de los dispositivos SPI sin abrirlos. Verifica la placa física antes de seleccionarla. Para acceder localmente al CC1101 en Linux, instala las dependencias con `python -m pip install '.[spi]'`.

## Guarda una sesión

En la consola, pulsa **H** para ir a la página de inicio, **1–5** para cambiar de banda, **R** para solicitar un barrido configurado, **M** para añadir una marca y **0** para abrir el menú. Elige **SAVE SESSION** y luego detén la demo. Para volver a abrir el resumen, activa el entorno si aún no lo has hecho y ejecuta este comando desde el directorio que contiene el archivo descargado:

```sh
esp-sideband serve --bundle esp-sideband.bundle.json
```

El paquete de sesión es un resumen, no una grabación de la forma de onda. Puede incluir informes de energía de referencia y durante la actividad, el último barrido por debajo de 1 GHz, los recuentos de mensajes aéreos y marítimos y las marcas. La página «Air-Sea» cuenta los mensajes por tipo. No rastrea aviones ni barcos. El paquete no incluye los datos CSI sin procesar, los datos de identificación USB ni el flujo completo de eventos. Sí incluye las etiquetas de las marcas, así que mantenlas anónimas.

**Mantén la consola en localhost.** De forma predeterminada, el servidor escucha en la interfaz de bucle local. Cualquiera que tenga acceso a la consola puede ver su estado y activar las acciones configuradas. Mantén en privado los archivos CSV de datos CSI sin procesar, las vinculaciones de dispositivos, el inventario USB, los registros del receptor y las copias de seguridad de la memoria flash. El CSV del C6 incluye las direcciones MAC del enlace.

## Firmware para Nordic

`make firmware` compila la imagen de control por USB. `make firmware-lora` añade el perfil fijo de recepción del SX1262 para un módulo con cristal de 32 MHz y conmutación de RF mediante DIO2. Las [asignaciones de pines](https://github.com/vincentkoc/esp-sideband/blob/main/firmware/src/sx1262_board.rs) y el [perfil de recepción](https://github.com/vincentkoc/esp-sideband/blob/main/firmware/src/lora.rs) se integran en la imagen durante la compilación. Ambos objetivos de compilación comprueban el espacio reservado para la aplicación ARM antes de copiar el archivo ELF a `build/firmware/`. La imagen LoRa puede mostrar los resultados en una pantalla SSD1306 opcional (128 × 64, SDA en D4, SCL en D5). Para compilarla necesitas `arm-none-eabi-gcc` con newlib.

### Verifica la placa en macOS

Para usar la utilidad USB nativa, trabaja con una copia local del código fuente en macOS. Ejecuta `make usb-helper` y usa un archivo JSON fuera de la copia local, accesible solo para su propietario y con exactamente cuatro campos de tipo cadena. Asigna a `vid` el valor `2886`, a `pid` el valor `8045`, a `port` la ruta verificada del puerto serie de salida (callout) y a `location` el identificador de ubicación física USB en el formato `0x` seguido de ocho dígitos hexadecimales en minúsculas. El identificador de ubicación debe ser distinto de cero. Asigna a `BINDING` la ruta del archivo y a `PORT` el mismo puerto verificado.

```sh
python -m esp_sideband device select --binding "$BINDING" --port "$PORT"
python -m esp_sideband device caps --binding "$BINDING" --port "$PORT"
```

`select` verifica la propiedad y la identidad sin abrir el dispositivo serie. `caps` abre el dispositivo verificado y consulta el firmware que se está ejecutando. Con el perfil de radio externa, `device lora-rx` busca el marcador de ocho bytes `SIDEBAND` durante una sola ventana de recepción.

## Compilación y pruebas

Empieza con una copia limpia del código fuente y el entorno virtual activado. Los pasos de instalación y configuración de la cadena de herramientas descargan dependencias. Los objetivos de Rust requieren rustup. La compilación para el ESP32-C6 usa [ESP-IDF en Docker](https://github.com/vincentkoc/esp-sideband/blob/main/firmware-c6-csi/README.md).

```sh
python -m pip install '.[dev]'
make check-python test-host
make toolchain
make test-firmware firmware firmware-lora
make dist
```

`make dist` genera en `dist/` el archivo de código fuente y el paquete wheel de Python. El archivo de código fuente incluye los proyectos de firmware, las pruebas, las guías y el código fuente de la utilidad para macOS. El paquete wheel contiene las herramientas de Python. Estos comandos no publican paquetes ni graban firmware en los dispositivos.
