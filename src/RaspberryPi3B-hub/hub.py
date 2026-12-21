#!/usr/bin/env python3
"""
Raspberry Pi 3 I2C master for the Pico slave protocol.

Default behavior:
1. Update the DS3231 from the Pi only if the RTC time is behind.
2. Scan the I2C bus for connected slave devices.
3. Save the detected slave addresses and synchronize them from the DS3231.
4. Wait for Raspberry Pi GPIO button presses.
5. Broadcast commands to every detected slave.

Button mapping uses BCM GPIO numbering by default:
    START/STOP button     GPIO17
    SEND_DATA/STOP button GPIO27

Hub status LEDs (active high): READY GPIO5, RECORDING GPIO6, TRANSFER GPIO13.
"""

from __future__ import annotations

import argparse
from contextlib import ExitStack
from datetime import datetime
import shutil
import subprocess
import sys
from threading import Event, RLock
import time
import zlib
from pathlib import Path

from rtc_lib import SDL_DS3231


CMD_START = 0x01
CMD_STOP = 0x02
CMD_SEND_DATA = 0x03
CMD_NEXT_FILE = 0x04
CMD_GET_FILE = 0x05
CMD_GET_CHUNK = 0x06
CMD_DONE = 0x07
CMD_ACK = 0x08
CMD_SET_TIME = 0x09
RTC_ADDRESS = 0x68
# RTC module addresses must never receive Pico slave commands.
RTC_MODULE_ADDRESSES = frozenset({0x57, RTC_ADDRESS})

FLAG_EOF = 0x01

CHUNK_SIZE = 256
HEADER_SIZE = 3
CRC_SIZE = 4
CRC_OFFSET = HEADER_SIZE + CHUNK_SIZE
PACKET_SIZE = CRC_OFFSET + CRC_SIZE
MAX_FILENAME = 64

DEFAULT_I2C_BUS = 1
DEFAULT_RETRIES = 3
DEFAULT_OUTPUT_DIR = Path("downloads")

DEFAULT_START_BUTTON_PIN = 17
DEFAULT_SEND_DATA_BUTTON_PIN = 27
DEFAULT_READY_LED_PIN = 5
DEFAULT_RECORDING_LED_PIN = 6
DEFAULT_TRANSFER_LED_PIN = 13
DEFAULT_POLL_INTERVAL = 0.1
RECORDING_TIMEOUT_SECONDS = 120.0
DEFAULT_SCAN_COMMAND = CMD_STOP
DEFAULT_COMMAND_RESPONSE_DELAY = 0.02
COMMAND_RESPONSE_DELAYS = {
    CMD_NEXT_FILE: 0.08,
    CMD_GET_CHUNK: 0.05,
}
STATEFUL_READ_COMMANDS = {CMD_NEXT_FILE, CMD_GET_CHUNK}


class TransferStopped(Exception):
    """The transfer button was pressed again during a download."""


def decode_chunk_packet(packet: bytes) -> tuple[bytes, int]:
    """Validate a complete packet before trusting its length, EOF flag, or data."""
    if len(packet) != PACKET_SIZE:
        raise RuntimeError(f"Expected {PACKET_SIZE} bytes, got {len(packet)}")

    received_crc = int.from_bytes(packet[CRC_OFFSET:], "little")
    calculated_crc = zlib.crc32(packet[:CRC_OFFSET]) & 0xFFFFFFFF
    if received_crc != calculated_crc:
        # GET_CHUNK advances the file; issuing it again would skip this chunk.
        raise RuntimeError(
            f"CRC mismatch: received 0x{received_crc:08X}, "
            f"calculated 0x{calculated_crc:08X}; transfer stopped"
        )

    length = int.from_bytes(packet[:2], "little")
    if length > CHUNK_SIZE:
        raise RuntimeError(f"Protocol error: len={length} > {CHUNK_SIZE}")
    return packet[HEADER_SIZE : HEADER_SIZE + length], packet[2]


class HubNodePi:
    def __init__(
        self,
        bus_id: int,
        retry_count: int = DEFAULT_RETRIES,
        retry_delay: float = 0.05,
        inter_command_delay: float = 0.01,
        command_response_delay: float = DEFAULT_COMMAND_RESPONSE_DELAY,
    ) -> None:
        try:
            from smbus2 import SMBus, i2c_msg
        except ImportError as exc:  # pragma: no cover - import guard
            raise SystemExit(
                "Missing dependency: smbus2\n"
                "Install it on the Raspberry Pi with:\n"
                "  sudo apt install python3-smbus i2c-tools python3-gpiozero\n"
                "  pip install smbus2"
            ) from exc

        self.bus_id = bus_id
        self.retry_count = retry_count
        self.retry_delay = retry_delay
        self.inter_command_delay = inter_command_delay
        self.command_response_delay = command_response_delay
        self._i2c_msg = i2c_msg
        self.bus = SMBus(bus_id)
        self.rtc = SDL_DS3231(addr=RTC_ADDRESS, bus=self.bus)
        self.slave_addresses: list[int] = []

    def close(self) -> None:
        self.bus.close()

    def __enter__(self) -> "HubNodePi":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    @staticmethod
    def _validate_slave_address(slave_addr: int) -> None:
        if slave_addr in RTC_MODULE_ADDRESSES:
            raise ValueError(f"Address 0x{slave_addr:02X} is reserved for the RTC module")

    def send_command_to_slave(self, slave_addr: int, command: int) -> None:
        self._validate_slave_address(slave_addr)
        self.bus.write_byte(slave_addr, command)
        print(f"Sent command 0x{command:02X} to slave 0x{slave_addr:02X}")

    def update_rtc_if_behind(self) -> None:
        # Compare local calendar times at the RTC's whole-second resolution.
        pi_time = datetime.now().replace(microsecond=0)
        rtc_time = datetime(*self.rtc.read_datetime()[1:])
        print(f"Startup time check: Pi={pi_time}, RTC={rtc_time}")

        if rtc_time < pi_time:
            self.rtc.write_now()
            print("RTC was behind the Pi; updated RTC from Pi system time.")
        else:
            print("RTC is equal to or ahead of the Pi; keeping RTC time.")

    def sync_slave_time(self, slave_addr: int) -> None:
        self._validate_slave_address(slave_addr)
        rtc_time = datetime(*self.rtc.read_datetime()[1:])
        # Preserve the RTC calendar as-is, independent of the Pi's timezone.
        delta = rtc_time - datetime(1970, 1, 1)
        timestamp_us = (delta.days * 86400 + delta.seconds) * 1_000_000
        payload = bytes([CMD_SET_TIME]) + timestamp_us.to_bytes(8, "little")
        self.bus.i2c_rdwr(self._i2c_msg.write(slave_addr, payload))
        time.sleep(self.inter_command_delay)
        print(f"Synchronized slave 0x{slave_addr:02X}: {rtc_time}")

    def send_command_to_all(self, command: int) -> None:
        if not self.slave_addresses:
            print("No detected slave addresses to broadcast to.")
            return

        stop_error = None
        for slave_addr in self.slave_addresses:
            try:
                self.send_command_to_slave(slave_addr, command)
            except OSError as exc:
                if command != CMD_STOP:
                    raise
                # Still stop the remaining nodes if one has disconnected.
                print(f"Failed to stop slave 0x{slave_addr:02X}: {exc}")
                stop_error = exc
            time.sleep(self.inter_command_delay)
        if stop_error is not None:
            raise stop_error

    def read_after_command(self, slave_addr: int, command: int, size: int) -> bytes:
        self._validate_slave_address(slave_addr)
        prep_delay = COMMAND_RESPONSE_DELAYS.get(command, self.command_response_delay)
        attempts = 1 if command in STATEFUL_READ_COMMANDS else self.retry_count
        last_error: Exception | None = None

        for attempt in range(1, attempts + 1):
            try:
                self.bus.write_byte(slave_addr, command)
                if prep_delay > 0:
                    time.sleep(prep_delay)
                read_msg = self._i2c_msg.read(slave_addr, size)
                self.bus.i2c_rdwr(read_msg)
                return bytes(read_msg)
            except OSError as exc:
                last_error = exc
                print(
                    f"I2C error talking to 0x{slave_addr:02X} "
                    f"(cmd=0x{command:02X}, attempt {attempt}/{attempts}): {exc}"
                )
                if attempt < attempts:
                    time.sleep(self.retry_delay)

        assert last_error is not None
        raise last_error

    def fetch_files_from_slaves(self, output_dir: Path, should_stop=None) -> None:
        output_dir.mkdir(parents=True, exist_ok=True)

        if not self.slave_addresses:
            print("No detected slaves available for file transfer.")
            return

        for slave_addr in self.slave_addresses:
            print(f"Fetching files from slave 0x{slave_addr:02X}")
            slave_output_dir = output_dir / f"slave_0x{slave_addr:02X}"
            slave_output_dir.mkdir(parents=True, exist_ok=True)
            print(f"Saving files for 0x{slave_addr:02X} in {slave_output_dir}")

            while True:
                if should_stop is not None and should_stop():
                    raise TransferStopped
                raw_name = self.read_after_command(slave_addr, CMD_NEXT_FILE, MAX_FILENAME)
                file_name = raw_name.split(b"\x00", 1)[0].decode("utf-8", errors="ignore").strip()
                print(f"Got filename from 0x{slave_addr:02X}: {file_name!r}")

                if not file_name:
                    raise RuntimeError(f"Empty filename from slave 0x{slave_addr:02X}")

                if file_name == "END":
                    print(f"Slave 0x{slave_addr:02X} finished sending file list.")
                    break

                safe_name = Path(file_name).name
                destination = slave_output_dir / safe_name

                with destination.open("wb") as file_handle:
                    while True:
                        if should_stop is not None and should_stop():
                            raise TransferStopped
                        rx_buf = self.read_after_command(
                            slave_addr,
                            CMD_GET_CHUNK,
                            PACKET_SIZE,
                        )

                        payload, flags = decode_chunk_packet(rx_buf)

                        print(
                            f"Slave 0x{slave_addr:02X}: chunk len={len(payload)}, flags=0x{flags:02X}, CRC OK"
                        )

                        file_handle.write(payload)

                        if flags & FLAG_EOF:
                            print(f"EOF reached for {destination}")
                            break

                print(f"File written: {destination}")

        print("All files transferred.")

    def refresh_slave_addresses(self) -> list[int]:
        smbus_slaves = [addr for addr in self._scan_with_smbus() if addr not in RTC_MODULE_ADDRESSES]
        i2c_slaves = [addr for addr in self._scan_with_i2cdetect() if addr not in RTC_MODULE_ADDRESSES]
        detected = sorted(list(set(smbus_slaves + i2c_slaves)))

        old_set = set(self.slave_addresses)
        new_set = set(detected)

        added = sorted(new_set - old_set)
        removed = sorted(old_set - new_set)

        self.slave_addresses = detected

        if added:
            print("New I2C devices:", ", ".join(f"0x{addr:02X}" for addr in added))
        if removed:
            print("Removed I2C devices:", ", ".join(f"0x{addr:02X}" for addr in removed))

        if self.slave_addresses:
            print("Active slave addresses:", ", ".join(f"0x{addr:02X}" for addr in self.slave_addresses))
            for slave_addr in self.slave_addresses:
                self.sync_slave_time(slave_addr)
        else:
            print("No I2C slave devices detected.")

        return self.slave_addresses

    def _scan_with_i2cdetect(self) -> list[int]:
        if shutil.which("i2cdetect") is None:
            return []

        try:
            result = subprocess.run(
                ["i2cdetect", "-y", str(self.bus_id)],
                check=True,
                capture_output=True,
                text=True,
            )
        except (OSError, subprocess.CalledProcessError):
            return []

        found: list[int] = []
        for line in result.stdout.splitlines():
            if ":" not in line:
                continue

            _, cells = line.split(":", 1)
            for cell in cells.split():
                if len(cell) == 2 and cell not in ("--", "UU"):
                    found.append(int(cell, 16))

        return found

    def _scan_with_smbus(self, start: int = 0x03, end: int = 0x77) -> list[int]:
        found: list[int] = []

        for address in range(start, end + 1):
            if address in RTC_MODULE_ADDRESSES:
                continue
            if self._probe_address(address):
                found.append(address)

        return found

    def _probe_address(self, address: int) -> bool:
        if address in RTC_MODULE_ADDRESSES:
            return False
        # Probe with a normal command-byte write because the Pico polling slave
        # responds to standard writes more reliably than SMBus quick/read probes.
        try:
            self.bus.write_byte(address, DEFAULT_SCAN_COMMAND)
            return True
        except OSError:
            pass

        try:
            self.bus.write_quick(address)
            return True
        except OSError:
            pass

        try:
            self.bus.read_byte(address)
            return True
        except OSError:
            return False


class HubButtonController:
    """Drive hub-only indicators from commands and detected communication errors."""

    def __init__(self, hub, ready_led, recording_led, transfer_led, output_dir: Path | None = None):
        self.hub = hub
        self.ready_led = ready_led
        self.recording_led = recording_led
        self.transfer_led = transfer_led
        self.output_dir = output_dir or DEFAULT_OUTPUT_DIR
        self.recording_active = False
        self.recording_deadline = None
        self._command_lock = RLock()
        self.transfer_active = False
        self.bt_manager = None

    def report_error(self, exc):
        print(f"Hub error: {exc}")
        self.ready_led.blink(on_time=0.5, off_time=0.5, background=True)
        if self.bt_manager:
            self.bt_manager.report_error(str(exc))

    def refresh_slaves(self):
        self.hub.refresh_slave_addresses()
        if self.bt_manager:
            self.bt_manager.broadcast_status()
        if not self.hub.slave_addresses:
            raise RuntimeError("No slave nodes detected; check power and I2C wiring.")

    def initialize(self):
        try:
            self.hub.update_rtc_if_behind()
            self.refresh_slaves()
            self.ready_led.on()
        except (OSError, RuntimeError, ValueError) as exc:
            self.report_error(exc)

    def handle_button(self, command, output_dir, should_stop=None):
        # Bluetooth commands run on worker threads; serialize them with timeout
        # checks so an expired recording cannot stop a newly started session.
        with self._command_lock:
            self._handle_button(command, output_dir, should_stop)

    def check_recording_timeout(self):
        with self._command_lock:
            if (self.recording_active and self.recording_deadline is not None
                    and time.monotonic() >= self.recording_deadline):
                print("Recording timeout reached (2 minutes); sending STOP to all slaves.")
                self.handle_button(CMD_STOP, self.output_dir)

    def _handle_button(self, command, output_dir, should_stop=None):
        try:
            if command == CMD_START:
                if self.recording_active or self.transfer_active:
                    print("START ignored because recording or transfer is already active.")
                    return
                self.refresh_slaves()
                # A broadcast may partly succeed. Keep this light on until STOP
                # succeeds, since at least one node could then be recording.
                self.recording_active = True
                self.recording_led.on()
                try:
                    self.hub.send_command_to_all(CMD_START)
                finally:
                    # Arm even after a partial broadcast: some nodes may have
                    # started. Monotonic time is unaffected by RTC/clock updates.
                    self.recording_deadline = time.monotonic() + RECORDING_TIMEOUT_SECONDS
            elif command == CMD_STOP:
                if self.transfer_active:
                    print("STOP ignored because a transfer is in progress.")
                    return
                # Use the known nodes so a failed rescan cannot silently discard
                # a recording node. Failed STOP leaves the recording light on.
                if not self.hub.slave_addresses:
                    self.refresh_slaves()
                self.hub.send_command_to_all(CMD_STOP)
                self.recording_active = False
                self.recording_deadline = None
                self.recording_led.off()
            elif command == CMD_SEND_DATA:
                if self.recording_active or self.transfer_active:
                    print("SEND_DATA ignored. Stop recording and wait for any transfer to finish.")
                    return
                self.refresh_slaves()
                self.transfer_active = True
                self.transfer_led.on()
                try:
                    self.hub.send_command_to_all(CMD_SEND_DATA)
                    time.sleep(0.05)
                    self.hub.fetch_files_from_slaves(output_dir, should_stop=should_stop)
                except TransferStopped:
                    self.hub.send_command_to_all(CMD_STOP)
                    print("Data transfer stopped.")
                finally:
                    self.transfer_active = False
                    self.transfer_led.off()
            else:
                raise ValueError(f"Unsupported button command: {command}")
            self.ready_led.on()  # Also stops error blinking after a successful action.
            if self.bt_manager:
                self.bt_manager.clear_error()
        except (OSError, RuntimeError, ValueError) as exc:
            self.report_error(exc)
        finally:
            if self.bt_manager:
                self.bt_manager.broadcast_status()


def validate_gpio_pins(args):
    pins = [args.start_pin, args.send_data_pin,
            args.ready_led_pin, args.recording_led_pin, args.transfer_led_pin]
    if len(set(pins)) != len(pins):
        raise ValueError("Buttons and LEDs must use five distinct BCM GPIO pins.")
    if any(pin not in range(4, 28) for pin in pins):
        raise ValueError("Use BCM GPIO4-27; GPIO0-3 are reserved for ID/I2C.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Raspberry Pi 3 button-driven I2C master for Pico slaves."
    )
    parser.add_argument(
        "--bus",
        type=int,
        default=DEFAULT_I2C_BUS,
        help="Linux I2C bus number, usually 1 on Raspberry Pi.",
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=DEFAULT_RETRIES,
        help="Number of retries for I2C read/write failures.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directory where fetched files are written.",
    )
    parser.add_argument(
        "--start-pin",
        type=int,
        default=DEFAULT_START_BUTTON_PIN,
        help="BCM GPIO pin for the recording START/STOP button.",
    )
    parser.add_argument(
        "--send-data-pin",
        type=int,
        default=DEFAULT_SEND_DATA_BUTTON_PIN,
        help="BCM GPIO pin for the data transfer START/STOP button.",
    )
    parser.add_argument(
        "--ready-led-pin", type=int, default=DEFAULT_READY_LED_PIN,
        help="BCM GPIO for the ready/error LED (default: 5).",
    )
    parser.add_argument(
        "--recording-led-pin", type=int, default=DEFAULT_RECORDING_LED_PIN,
        help="BCM GPIO for the recording LED (default: 6).",
    )
    parser.add_argument(
        "--transfer-led-pin", type=int, default=DEFAULT_TRANSFER_LED_PIN,
        help="BCM GPIO for the transfer LED (default: 13).",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=DEFAULT_POLL_INTERVAL,
        help="Delay between button polling cycles in seconds.",
    )
    parser.add_argument(
        "--response-delay",
        type=float,
        default=DEFAULT_COMMAND_RESPONSE_DELAY,
        help="Default delay between sending a read command and starting the I2C read.",
    )
    parser.add_argument(
        "--bt-port",
        type=int,
        default=1,
        help="Bluetooth RFCOMM channel/port number (default: 1).",
    )
    parser.add_argument(
        "--no-bt",
        dest="enable_bt",
        action="store_false",
        default=True,
        help="Disable Bluetooth server for Android app control.",
    )
    return parser


def debug_button_press(name: str, pin: int) -> None:
    timestamp = time.strftime("%H:%M:%S")
    print(f"[{timestamp}] Button press detected: {name} on GPIO{pin}")


def run_button_mode(args: argparse.Namespace) -> int:
    validate_gpio_pins(args)
    try:
        from gpiozero import Button, LED
    except ImportError as exc:  # pragma: no cover - import guard
        raise SystemExit(
            "Missing dependency: gpiozero\n"
            "Install it on the Raspberry Pi with:\n"
            "  sudo apt install python3-gpiozero"
        ) from exc

    bt_manager = None

    # Create LEDs before opening I2C so startup failures can be displayed too.
    with ExitStack() as resources:
        ready_led = resources.enter_context(LED(args.ready_led_pin, initial_value=False))
        recording_led = resources.enter_context(LED(args.recording_led_pin, initial_value=False))
        transfer_led = resources.enter_context(LED(args.transfer_led_pin, initial_value=False))
        try:
            try:
                with ExitStack() as devices:
                    hub = devices.enter_context(HubNodePi(
                        bus_id=args.bus, retry_count=args.retries,
                        command_response_delay=args.response_delay,
                    ))
                    buttons = [
                        ("START/STOP", args.start_pin, CMD_START),
                        ("SEND_DATA/STOP", args.send_data_pin, CMD_SEND_DATA),
                    ]
                    inputs = [devices.enter_context(Button(pin, pull_up=True, bounce_time=0.2))
                              for _, pin, _ in buttons]
                    controller = HubButtonController(
                        hub, ready_led, recording_led, transfer_led, output_dir=args.out
                    )

                    if args.enable_bt:
                        try:
                            try:
                                from HUB.bluetooth_lib import HubBluetoothManager
                            except ImportError:
                                from bluetooth_lib import HubBluetoothManager

                            bt_manager = HubBluetoothManager(controller, port=args.bt_port)
                            controller.bt_manager = bt_manager
                            bt_manager.start()
                        except Exception as bt_exc:
                            print(f"Warning: Could not start Bluetooth server: {bt_exc}")

                    controller.initialize()
                    presses = [Event() for _ in inputs]
                    for button, pressed in zip(inputs, presses):
                        button.when_pressed = pressed.set
                    print("Button mode is active. Press Ctrl+C to exit.")

                    while True:
                        for index, (name, pin, command) in enumerate(buttons):
                            if presses[index].is_set():
                                presses[index].clear()
                                debug_button_press(name, pin)
                                if command == CMD_START and controller.recording_active:
                                    command = CMD_STOP
                                controller.handle_button(command, args.out,
                                                         should_stop=presses[1].is_set)
                                if command == CMD_SEND_DATA:
                                    # Consume the stop press and ignore recording presses
                                    # made while the synchronous transfer was running.
                                    for pressed in presses:
                                        pressed.clear()
                        controller.check_recording_timeout()
                        time.sleep(args.poll_interval)
            except (OSError, RuntimeError, ValueError, SystemExit) as exc:
                # Keep the LEDs alive even when I2C/devices could not be opened.
                ready_led.blink(on_time=0.5, off_time=0.5, background=True)
                transfer_led.off()
                print(f"Hub startup/device error: {exc}\nFix the problem and restart hub.py. Ctrl+C exits.")
                while True:
                    time.sleep(0.5)
        except KeyboardInterrupt:
            print("\nExiting button mode.")
        finally:
            if bt_manager:
                bt_manager.stop()
            for led in (ready_led, recording_led, transfer_led):
                led.off()

    return 0


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        validate_gpio_pins(args)
    except ValueError as exc:
        parser.error(str(exc))

    try:
        return run_button_mode(args)
    except FileNotFoundError:
        print(f"/dev/i2c-{args.bus} was not found. Is I2C enabled on the Raspberry Pi?")
        return 1
    except PermissionError:
        print(
            f"Permission denied opening /dev/i2c-{args.bus}. "
            "Try running with sudo or add your user to the i2c group."
        )
        return 1
    except OSError as exc:
        print(f"I2C operation failed: {exc}")
        return 1
    except RuntimeError as exc:
        print(f"Transfer failed: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
