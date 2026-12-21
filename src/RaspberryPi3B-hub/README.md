# Sensor Hub (Raspberry Pi 3B)

The hub is an I2C master that discovers Pico sensor nodes, keeps their clocks
in sync with a DS3231 RTC, starts/stops recording, downloads their files, and
exposes all of this to the Android app over Bluetooth. Files can be uploaded
to Cloudflare R2.

## File structure

| File | Purpose |
| --- | --- |
| `hub.py` | Entry point. I2C master (`HubNodePi`), button/LED/state logic (`HubButtonController`), CLI options. |
| `bluetooth_lib.py` | Bluetooth RFCOMM/SPP server for the app (`HubBluetoothManager`), Wi-Fi scan/connect, download listing/deletion. |
| `cloudflare_lib.py` | `CloudflareUploader`: stores R2 credentials and uploads the downloads folder. |
| `rtc_lib.py` | `SDL_DS3231`: DS3231 RTC read/write over I2C. |

Runtime layout on the Pi (paths are hard-coded in `cloudflare_lib.py`/`bluetooth_lib.py`):

```text
/home/sensorhub2/masterNode3/
├── hub.py, bluetooth_lib.py, cloudflare_lib.py, rtc_lib.py
├── cloudflare_config.json        # created by SAVE_CLOUDFLARE_CONFIG (plain text secrets)
└── downloads/
    └── slave_0x13/<file>.BIN     # one folder per node I2C address
```

## Communication overview

```text
Android app ──Bluetooth RFCOMM (SPP, ch. 1, JSON lines)──► Pi 3B hub ──I2C bus 1 (master)──► Pico nodes (0x08–0x77)
                                                                    │                    └──► DS3231 RTC (0x68, EEPROM 0x57)
                                                                    └──HTTPS (S3 API)──► Cloudflare R2
```

## Dependencies

| Package | Used by | Required |
| --- | --- | --- |
| Python 3.9+ | all | yes |
| `smbus2` | I2C master (`hub.py`) | yes |
| `gpiozero` | buttons/LEDs | yes |
| `i2c-tools` (`i2cdetect`) | second bus-scan method | recommended |
| `bluez` (`bluetoothd`, `sdptool`) | Bluetooth server | for app |
| `pybluez` (`bluetooth`) | RFCOMM + SPP advertising; falls back to native `AF_BLUETOOTH` socket | recommended |
| `network-manager` (`nmcli`) | Wi-Fi scan/connect (`iwlist` fallback for scan only) | for Wi-Fi |
| `boto3` | R2 upload (falls back to `aws s3 sync` CLI) | for cloud |

## Setup on Raspberry Pi 3B

1. Flash Raspberry Pi OS (Bookworm recommended), user `sensorhub2`.
2. Enable I2C: `sudo raspi-config` → *Interface Options* → *I2C* → *Enable*, then reboot.
3. Install packages:

   ```sh
   sudo apt update
   sudo apt install -y python3-smbus2 python3-gpiozero i2c-tools \
       bluez python3-bluez network-manager python3-boto3
   sudo usermod -aG i2c,gpio,bluetooth sensorhub2
   ```

4. Copy the four `HUB/*.py` files to `/home/sensorhub2/masterNode3/`.
5. Enable Bluetooth SDP compatibility mode (needed by `sdptool add SPP`):

   ```sh
   sudo systemctl edit bluetooth
   # add:
   # [Service]
   # ExecStart=
   # ExecStart=/usr/libexec/bluetooth/bluetoothd -C   # Bullseye: /usr/lib/bluetooth/bluetoothd -C
   sudo systemctl restart bluetooth
   ```

6. Pair the phone once: `sudo bluetoothctl` → `power on`, `discoverable on`, `pairable on`, `agent on`, `default-agent`, pair from the phone, then `trust <PHONE_MAC>`.
7. Wire the devices (see [Pinout](#pinout)) and check the bus: `i2cdetect -y 1`
   should show `68` (RTC), `57` (RTC EEPROM, if present) and each node address.
8. Test in the foreground:

   ```sh
   cd /home/sensorhub2/masterNode3
   sudo python3 hub.py --out /home/sensorhub2/masterNode3/downloads
   ```

### CLI options

| Option | Default | Meaning |
| --- | --- | --- |
| `--bus` | `1` | Linux I2C bus |
| `--retries` | `3` | I2C retries (not used for stateful `NEXT_FILE`/`GET_CHUNK`) |
| `--out` | `downloads` (relative to CWD) | Download directory |
| `--start-pin` / `--send-data-pin` | `17` / `27` | Button BCM pins |
| `--ready-led-pin` / `--recording-led-pin` / `--transfer-led-pin` | `5` / `6` / `13` | LED BCM pins |
| `--poll-interval` | `0.1` s | Button loop period |
| `--response-delay` | `0.02` s | Default write→read delay |
| `--bt-port` | `1` | RFCOMM channel |
| `--no-bt` | – | Disable the Bluetooth server |

All five GPIO pins must be distinct and in BCM 4–27.

## Run in background (systemd)

Root is used because the hub calls `sdptool`, `sudo nmcli` and `sudo shutdown`.

`/etc/systemd/system/sensorhub.service`:

```ini
[Unit]
Description=Sensor Hub (I2C master + Bluetooth)
After=bluetooth.target network-online.target
Wants=bluetooth.target

[Service]
User=root
WorkingDirectory=/home/sensorhub2/masterNode3
ExecStart=/usr/bin/python3 -u hub.py --out /home/sensorhub2/masterNode3/downloads
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now sensorhub
journalctl -u sensorhub -f          # live log
sudo systemctl restart sensorhub    # after code changes
```

If I2C/GPIO cannot be opened at startup, the hub does not exit; it blinks the
ready LED until restarted.

## Hub ↔ sensor nodes (I2C)

- Pi is master on I2C bus 1; nodes are Pico I2C slaves with unique addresses
  (`0x08`–`0x77`, never `0x57`/`0x68`). Every command is one write
  transaction; if a response is expected the hub waits, then does a separate read.
- **Discovery** (startup, `START`, `SEND_DATA`, `REFRESH`): probes `0x03`–`0x77`
  by writing `STOP` (`0x02`), then `write_quick`/`read_byte`, merged with
  `i2cdetect -y 1`. RTC addresses are excluded. Each found node is immediately time-synced.
- **Startup RTC check**: if the DS3231 is behind the Pi system clock, the RTC is set from the Pi.

### Commands sent to nodes

| Byte | Name | Transaction | Response |
| --- | --- | --- | --- |
| `0x01` | `START` | write 1 B to all nodes | – (start recording) |
| `0x02` | `STOP` | write 1 B to all nodes (continues past failed nodes) | – |
| `0x03` | `SEND_DATA` | write 1 B to all nodes | – (prepare file list) |
| `0x04` | `NEXT_FILE` | write, wait 80 ms, read 64 B | NUL-terminated filename, `"END"` = no more files |
| `0x06` | `GET_CHUNK` | write, wait 50 ms, read 263 B | chunk packet (below) |
| `0x09` | `SET_TIME` | write 9 B: `0x09` + `uint64 LE` µs since 1970-01-01 (RTC calendar time) | – |

`0x05 GET_FILE`, `0x07 DONE`, `0x08 ACK` are defined but not sent by the hub.

**Chunk packet (263 B):**

| Offset | Size | Field |
| --- | --- | --- |
| 0 | 2 | payload length, `uint16 LE` (≤ 256) |
| 2 | 1 | flags (`0x01` = EOF) |
| 3 | 256 | payload (zero-padded) |
| 259 | 4 | CRC-32 (zlib) of bytes 0–258, `uint32 LE` |

A CRC/length error aborts the transfer (no retry, as `GET_CHUNK` advances the
node's file pointer). Files are saved to `<out>/slave_0xNN/<filename>`.

**Transfer flow per node:** `SEND_DATA` (broadcast) → loop `NEXT_FILE` → loop
`GET_CHUNK` until EOF → next file … until `"END"` → next node.

### Hub rules

- `START` ignored while recording/transferring; auto-`STOP` after **120 s**.
- `STOP` ignored during a transfer (use cancel instead).
- `SEND_DATA` ignored while recording; pressing the transfer button again (or
  app `STOP`/`CANCEL_TRANSFER`) cancels and broadcasts `STOP`.

## Hub ↔ mobile app (Bluetooth)

- Bluetooth Classic RFCOMM, SPP UUID `00001101-0000-1000-8000-00805F9B34FB`,
  service name `HubServer`, channel `1`, one client at a time.
- Messages are UTF-8 **JSON, one object per line (`\n`)** in both directions.
- App → hub: `{"command": "<NAME>", ...params}` (name is case-insensitive).
  Each command runs on its own thread.
- Hub → app: a `status` message every 1.5 s, on connect, and after every command:

```json
{"type": "status", "activity": "STANDBY|DATA_READ|DATA_TRANSFER|ERROR",
 "slaves": ["0x13"], "recording_active": false, "transfer_active": false,
 "last_error": null, "wifi": {"connected": true, "ssid": "Net", "ip": "192.168.1.5"},
 "cloudflare_configured": true, "timestamp": 1765980000.0}
```

### Commands accepted from the app

| Command | Params | Action | Reply `type` |
| --- | --- | --- | --- |
| `START` | – | Rescan, sync time, broadcast `START` | `status` |
| `STOP` / `CANCEL_TRANSFER` | – | Cancel transfer if active, otherwise broadcast `STOP` | `status` |
| `SEND_DATA` | – | Rescan, download all node files | `status` |
| `REFRESH` | – | Rescan bus and re-sync node clocks | `status` |
| `GET_STATUS` | – | Force a status message | `status` |
| `CLEAR_ERROR` | – | Clear `last_error` | `status` |
| `LIST_DOWNLOADS` | – | List downloaded files | `downloads_list` (`files[]`: `relative_path`, `filename`, `size_bytes`, `formatted_size`, `modified_time`) |
| `DELETE_DOWNLOAD` | `relative_path` | Delete file/folder inside downloads only | `delete_result` (`success`, `message`, `files`) |
| `DELETE_ALL_DOWNLOADS` | – | Empty downloads folder | `delete_result` |
| `SCAN_WIFI` | – | Scan networks (`nmcli`, `iwlist` fallback) | `wifi_networks` (`networks[]`: `ssid`, `signal`, `security`) |
| `CONNECT_WIFI` | `ssid`, `password` (empty = saved/open network) | Connect via `nmcli` | `wifi_connect_result` (`success`, `message`, `ip`, `ssid`) |
| `GET_WIFI_STATUS` | – | Current Wi-Fi state | `wifi_status` (`wifi`) |
| `SAVE_CLOUDFLARE_CONFIG` | `endpoint_url` or `account_id`, `access_key_id`, `secret_access_key`, `bucket_name` | Save `cloudflare_config.json` | `cloudflare_config_result` (`success`, `message`) |
| `UPLOAD_CLOUDFLARE` | – | Upload downloads folder to R2 as keys `downloads/slave_0xNN/<file>` | `cloudflare_result` (`success`, `count`, `message`) |
| `SHUTDOWN` | – | LEDs off, stop Bluetooth, `shutdown -h now` | final `status` |

Example: `{"command": "CONNECT_WIFI", "ssid": "Lab", "password": "secret"}\n`

## Pinout

Raspberry Pi 3B, BCM numbering (physical header pin in brackets).

| Device | Signal | Pi pin |
| --- | --- | --- |
| DS3231 RTC | VCC / GND | 3V3 [1] / GND [9] |
| | SDA / SCL | GPIO2 SDA1 [3] / GPIO3 SCL1 [5] |
| Pico nodes (shared bus) | SDA / SCL | GPIO2 [3] / GPIO3 [5] |
| | GND | any GND [6, 14, 20, 25, 30, 34, 39] — must be common |
| START/STOP button | one leg → GPIO17 [11], other → GND | internal pull-up, active low |
| SEND_DATA/STOP button | one leg → GPIO27 [13], other → GND | internal pull-up, active low |
| Ready/error LED | GPIO5 [29] → 470 Ω → LED → GND | solid = ready, blink = error |
| Recording LED | GPIO6 [31] → 470 Ω → LED → GND | on while recording |
| Transfer LED | GPIO13 [33] → 470 Ω → LED → GND | on during download |

Pico node side: accelerometer node (`SlaveNode.h`) uses I2C0 **GP0 SDA / GP1 SCL**,
address `0x13`; the template node uses **GP4 SDA / GP5 SCL**, address `0x14`.
The Pi has on-board 1.8 kΩ pull-ups on GPIO2/3 (3.3 V); do not pull the bus up to 5 V.

LED wiring (Pi powered off, one resistor per LED, active-high 3.3 V):
`GPIO → 470 Ω → LED anode (long leg)`, `cathode (short leg/flat side) → GND`.
All cathodes may share one ground, e.g. pin 30.

## Status LEDs

| State | Ready (GPIO5) | Recording (GPIO6) | Transfer (GPIO13) |
| --- | --- | --- | --- |
| Starting | off | off | off |
| Ready (RTC check, ≥1 node found, time synced) | solid | – | – |
| Error | blink 0.5 s / 0.5 s | – | – |
| Recording | solid | solid | off |
| Downloading | solid | off | solid |

- **Ready blinks** on RTC/I2C errors, no nodes found, CRC/protocol errors or
  file-write errors. The loop keeps running; the next successful action
  restores solid ready. A failed transfer is not retried automatically.
- **Recording** turns on *before* START is broadcast. If START only partly
  succeeds or STOP fails, it stays on (a node may still be recording) and ready
  blinks. Only a successful STOP turns it off.
- **Timeout:** each START arms a fresh 120 s timer (ignored STARTs do not extend
  it); STOP is sent within one poll interval of expiry. A failed automatic STOP
  is retried every loop iteration.
- **Transfer** stays on across all files and nodes and turns off on completion,
  cancel or error.
- **Ctrl+C** turns all LEDs off but does **not** send STOP to the nodes – stop
  recording first.
- Limits: LEDs show the hub's command state, not node acknowledgements (the
  protocol has none). Idle/recording nodes are not polled, so a disconnected
  node is detected on the next command. A stopped hub process cannot blink.

Host tests: `python -m unittest discover -s tests -v` (GPIO wiring and LED
timing still need a hardware check).
