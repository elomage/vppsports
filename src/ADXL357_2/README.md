# Sensor Node (Raspberry Pi Pico – ADXL357 accelerometer)

A Pico (RP2040) firmware that records ADXL357 acceleration to a microSD card
and acts as an **I2C slave (`0x13`)** of the Raspberry Pi hub. The hub starts
and stops recording, synchronizes the node clock, and downloads the log files.

## File structure

| Path | Purpose |
| --- | --- |
| `SlaveNode.cpp` | Firmware: I2C slave handler, command handling, sampling loop, SD logging, file transfer, CRC. |
| `SlaveNode.h` | Pin/address config, command codes, ADXL357 registers, `SensorRecord`, buffers. |
| `CMakeLists.txt`, `pico_sdk_import.cmake` | Pico SDK build (target `SlaveNode`). |
| `lib/no-OS-FatFS-SD-SPI-RPi-Pico/` | FatFs + SD-over-SPI driver; SD pins are in `FatFs_SPI/sd_driver/hw_config.c`. |
| `bin_to_csv.py` | Converts downloaded `.BIN` logs to CSV (host PC). |

## Communication protocols

| Link | Bus | Role / speed |
| --- | --- | --- |
| Hub (Raspberry Pi 3B) | I2C0 | Pico = slave `0x13`; clock set by the Pi master (100 kHz by default) |
| ADXL357 accelerometer | SPI0 | Pico = master, 10 MHz, mode 0 |
| microSD card | SPI1 | Pico = master, 1 MHz, FatFs (FAT32/exFAT, long file names) |
| Debug console | USB CDC | `printf` output, 115200 (UART stdio disabled) |

## Dependencies

- Raspberry Pi Pico SDK **2.1.1**, ARM toolchain **14_2_Rel1**, picotool 2.1.1
  (installed automatically by the *Raspberry Pi Pico* VS Code extension).
- SDK libraries: `pico_stdlib`, `hardware_i2c`, `hardware_spi`, `hardware_dma`,
  `pico_i2c_slave`, `pico_multicore`.
- `FatFs_SPI` from `lib/no-OS-FatFS-SD-SPI-RPi-Pico` (bundled).
- CMake ≥ 3.13, Ninja.

## Setup and build

1. Install VS Code + *Raspberry Pi Pico* extension and open the repo folder
   (it downloads the SDK/toolchain into `~/.pico-sdk`).
2. Set a unique `I2C_SLAVE_ADDRESS` in `SlaveNode.h` if using more than one node
   (`0x08`–`0x77`, never `0x57`/`0x68` – reserved for the hub RTC).
3. Format the microSD card as FAT32 (or exFAT) and insert it.
4. Build: *Compile Project* in the extension, or

   ```sh
   cmake -B build -G Ninja
   ninja -C build            # -> build/SlaveNode.uf2
   ```

   On Linux the path in `add_subdirectory(lib/.../FatFS_SPI ...)` must match the
   folder case `FatFs_SPI`.

## Flash and run

- Hold **BOOTSEL**, plug in USB, copy `build/SlaveNode.uf2` to the `RPI-RP2`
  drive (or `picotool load -x build/SlaveNode.uf2 -f`).
- On boot: I2C slave starts first (so the hub can find it immediately) →
  ADXL357 reset, ±10 g, 500 Hz ODR → SD mount → core 1 starts the SD writer.
- The node then idles until the hub sends commands. Debug log: open the Pico USB
  serial port (e.g. `putty`, `screen /dev/ttyACM0 115200`).
- The hub must be running and must have scanned the bus (startup, START,
  SEND_DATA or app REFRESH) for the node clock to be set; after a node reboot
  timestamps are `0` until the next scan.

## Communication with the hub

- Each command is a **separate I2C write**. If a reply is expected, the hub
  waits (50–80 ms), then performs a **separate I2C read**. Commands are not pipelined.
- The I2C interrupt only buffers bytes (max 9). On STOP condition:
  - 1 byte → queued as a command, executed by the core 0 main loop;
  - 9 bytes starting with `0x09` → clock sync, applied immediately in the IRQ;
  - anything else is ignored.
- Only one command is queued at a time; a new one overwrites an unprocessed one.
- Replies are prepared in `tx_buffer` and sent on the next master read.

### Commands accepted from the hub

| Byte | Name | Payload | Node action | Reply (next read) |
| --- | --- | --- | --- | --- |
| `0x01` | START | – | LED on, create new log file, ADXL357 measure on, start logging | – |
| `0x02` | STOP | – | Close any file being sent; if recording: LED off, sensor standby, flush buffer, close file | – |
| `0x03` | SEND_DATA | – | Build list of all files in SD root, reset index | – |
| `0x04` | NEXT_FILE | – | Return next filename and open it for reading | 64 B, NUL-padded name, or `"END"` |
| `0x06` | GET_CHUNK | – | Read next ≤256 B of the open file | 263 B chunk packet |
| `0x09` | SET_TIME | `uint64 LE` µs since 1970-01-01 (DS3231 calendar time) | Set clock base = payload, anchored to `time_us_64()` | – |

`0x05 GET_FILE`, `0x07 DONE`, `0x08 ACK` are defined but not handled (printed as
unknown). The hub's bus scan probes by writing `0x02`, so a scan also stops recording.

### Time synchronization

- The hub reads the DS3231 (`0x68`, `HUB/rtc_lib.py`) and sends `SET_TIME` to
  every node after each bus scan. At hub startup the DS3231 is set from the Pi
  clock only if the RTC is behind.
- The payload encodes the RTC calendar directly (no Pi timezone applied). The
  RTC has 1 s resolution; the node interpolates with `time_us_64()`, so sync is
  not µs-accurate and drifts between scans. After reboot/power loss the node
  logs `0` until the next sync.

## Data transfer (node → hub)

```text
Hub: SEND_DATA ─► node builds file list
Hub: NEXT_FILE ─► read 64 B  "brauciens_20261217_171500.BIN"   (node opens file)
Hub: GET_CHUNK ─► read 263 B  len=256 flags=0x00 ...
Hub: GET_CHUNK ─► read 263 B  len=88  flags=0x01 (EOF, node closes file)
Hub: NEXT_FILE ─► ... next file ...
Hub: NEXT_FILE ─► read 64 B  "END"                             (done)
```

**Chunk packet (263 bytes):**

| Offset | Size | Field |
| --- | --- | --- |
| 0 | 2 | payload length `uint16 LE` (0–256) |
| 2 | 1 | flags, bit0 `0x01` = EOF |
| 3 | 256 | file bytes, zero-padded |
| 259 | 4 | CRC-32 `uint32 LE` over bytes 0–258 |

- CRC-32/ISO-HDLC (same as Python `zlib.crc32`): poly `0x04C11DB7` (reflected
  `0xEDB88320`), init `0xFFFFFFFF`, reflected in/out, final XOR `0xFFFFFFFF`.
  It covers bytes 0–258 including zero padding. Filename replies have no CRC.
- Computed by the RP2040 **DMA sniffer** (`CRC32R`, output reverse + invert, no
  byte swap) on a dedicated DMA channel that scans the packet into a dummy byte
  ([technique](https://github.com/raspberrypi/pico-examples/blob/master/dma/sniff_crc/sniff_crc.c)).
  The sniffer is used only by core 0; any new sniffer user must coordinate.
- EOF is set when fewer than 256 B are read or the file end is reached; an
  empty/unopened file returns `len=0, EOF`.
- `GET_CHUNK` always advances the file – a failed chunk cannot be re-requested.
  The hub checks CRC before using the header; on mismatch the transfer stops
  and the bad chunk is not written (earlier verified chunks remain).
- CRC exists only in the transfer, not in the saved `.BIN`. Records may span
  chunks; the hub concatenates bytes. CRC detects corruption, not dropped or
  reordered packets, nor corruption before the CRC was computed.
- Files are **not deleted** after transfer; every SEND_DATA sends all files in the
  SD root again (all files, not only `.BIN`).

Receiver check (as in `HUB/hub.py`):

```python
import zlib
if len(packet) != 263 or int.from_bytes(packet[259:], "little") != zlib.crc32(packet[:259]):
    raise ValueError("Bad packet")
length = int.from_bytes(packet[:2], "little")   # must be <= 256
payload, eof = packet[3:3 + length], bool(packet[2] & 0x01)
```

## Log format

**File name** (SD root): `brauciens_YYYYMMDD_HHMMSS.BIN` from the synced clock,
`brauciens_<N>.BIN` if the clock is not synced. If the name exists, `_<N>` is appended.

**Content:** packed binary, no header, **20-byte records**, little-endian:

| Offset | Type | Field |
| --- | --- | --- |
| 0 | `uint64` | timestamp, µs since 1970-01-01 (RTC calendar, no timezone); `0` = not synced |
| 8 | `int32` | X raw |
| 12 | `int32` | Y raw |
| 16 | `int32` | Z raw |

- Raw values are 20-bit signed; acceleration in g = `raw / 51200` (±10 g range, ≈19.5 µg/LSB).
- One record per ADXL357 data-ready (500 Hz ODR); timestamp = sync value +
  `time_us_64()` elapsed since sync (drifts between syncs).
- Records are double-buffered (2 × 2048 B; swap at 102 records) and written +
  `f_sync`'d by **core 1**; the remainder is flushed on STOP.

**Older formats** (existing files are never rewritten; there is no header, so
the format must be chosen explicitly – file length cannot tell them apart):

| Format | Record | Layout | Option |
| --- | --- | --- | --- |
| Current | 20 B | `<Qiii` RTC µs, X, Y, Z | (default) |
| RTC v1 | 24 B | `<IiiiQ` elapsed µs, X, Y, Z, RTC µs | `--rtc-v1` |
| Legacy | 16 B | `<Iiii` elapsed µs, X, Y, Z | `--legacy` |

### Converting logs to CSV

No extra packages needed:

```sh
python bin_to_csv.py brauciens_20261217_171500.BIN              # -> .csv next to it
python bin_to_csv.py file.BIN -o readings.csv
python bin_to_csv.py file.BIN --range 20     # if recorded at ±20 g (10/20/40)
python bin_to_csv.py file.BIN --raw          # raw counts instead of g
python bin_to_csv.py old.BIN --rtc-v1        # or --legacy
```

- Columns: `date_time,x_g,y_g,z_g` (older formats add `elapsed_us` after
  `date_time`; `--raw` uses `x,y,z`). g = raw ÷ 51200 / 25600 / 12800 LSB/g for
  ±10 / 20 / 40 g; 6 decimals.
- `date_time` looks like `2026-09-24 14:30:00.123456` (RTC calendar, no timezone);
  blank for unsynced or legacy records.
- Existing CSV files are never overwritten. Incomplete records or invalid
  timestamps raise an error; the CSV then holds only rows written before it.

Python decoding:

```python
import struct
from datetime import datetime, timedelta
for rtc_us, x, y, z in struct.iter_unpack("<Qiii", open("file.BIN", "rb").read()):
    t = datetime(1970, 1, 1) + timedelta(microseconds=rtc_us) if rtc_us else None
    print(t, x / 51200, y / 51200, z / 51200)
```

## Pinout (Pico)

| Device | Signal | Pico GPIO | Pico pin |
| --- | --- | --- | --- |
| **Hub I2C** (to Pi GPIO2/GPIO3) | SDA | GP0 | 1 |
| | SCL | GP1 | 2 |
| | GND (common with Pi) | GND | 3 |
| **ADXL357** (SPI0) | MISO / SDO | GP16 | 21 |
| | CS | GP17 | 22 |
| | SCK | GP18 | 24 |
| | MOSI / SDI | GP19 | 25 |
| | VDD / GND | 3V3(OUT) / GND | 36 / 23 |
| **microSD** (SPI1) | SCK | GP10 | 14 |
| | MOSI / DI | GP11 | 15 |
| | MISO / DO | GP12 | 16 |
| | CS | GP13 | 17 |
| | VCC / GND | 3V3(OUT) / GND | 36 / 18 |
| **Status LED** | on-board LED | GP25 | – |

Internal pull-ups are enabled on GP0/GP1; the Pi's 1.8 kΩ pull-ups to 3.3 V
are the main bus pull-ups. Power the Pico via USB or VSYS (pin 39).

## Status LED (GP25)

| Pattern | Meaning |
| --- | --- |
| Off | Idle |
| Solid on | Recording |
| 0.5 s on / 1 s off (forever) | Log file could not be created at START (no/failed SD card) – firmware halted, power-cycle required |

## Notes

- SD mount failure at boot is only printed; the node still answers the hub,
  but START will halt with the blink pattern above.
- START is not guarded on the node (starting twice opens a new file without
  closing the old one); the hub prevents this and auto-STOPs after 120 s.
- `I2C_BAUD_RATE` (400 kHz) is only an init value; the Pi master sets the bus clock.
- **Compatibility:** update node firmware and `HUB/hub.py` together – older hubs
  expect 259-byte packets (no CRC). Any log format can be transferred, since
  chunks carry raw file bytes.
- **Hardware validation:** `calculate_crc32()` over ASCII `123456789` must return
  `0xCBF43926`. Also test full/partial packets, empty files and deliberately
  corrupted header/payload/padding/CRC. Host tests do not cover the real DMA/I2C hardware.
