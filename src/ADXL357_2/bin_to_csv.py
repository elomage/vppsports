#!/usr/bin/env python3
"""Convert Pico binary sensor logs to CSV using only Python's standard library."""

import argparse
import csv
from datetime import datetime, timedelta
from pathlib import Path
import struct


RTC_RECORD = struct.Struct("<Qiii")
RTC_V1_RECORD = struct.Struct("<IiiiQ")
LEGACY_RECORD = struct.Struct("<Iiii")
EPOCH = datetime(1970, 1, 1)
# ADXL357 scale factor per measurement range (g), from the datasheet.
LSB_PER_G = {10: 51200, 20: 25600, 40: 12800}
DEFAULT_RANGE_G = 10  # Firmware uses set_measure_range(RANGE_10G).


def convert_file(
    source: Path,
    destination: Path,
    legacy: bool = False,
    rtc_v1: bool = False,
    raw: bool = False,
    range_g: int = DEFAULT_RANGE_G,
) -> int:
    if legacy and rtc_v1:
        raise ValueError("Choose only one older log format.")
    if range_g not in LSB_PER_G:
        raise ValueError(f"Unsupported range ±{range_g} g; use one of {sorted(LSB_PER_G)}.")
    lsb_per_g = LSB_PER_G[range_g]
    record_format = LEGACY_RECORD if legacy else RTC_V1_RECORD if rtc_v1 else RTC_RECORD
    axes = ["x", "y", "z"] if raw else ["x_g", "y_g", "z_g"]
    count = 0

    with source.open("rb") as binary:
        size = source.stat().st_size
        if size % record_format.size:
            raise ValueError(
                f"{source}: {size} bytes is not a multiple of the "
                f"{record_format.size}-byte record size. "
                "Check the format (--legacy for 16 bytes, --rtc-v1 for 24 bytes) "
                "or whether the file is incomplete."
            )

        # Exclusive creation protects existing CSV files and the input log.
        with destination.open("x", newline="", encoding="utf-8") as output:
            writer = csv.writer(output)
            columns = ["date_time", "elapsed_us"] if legacy or rtc_v1 else ["date_time"]
            writer.writerow(columns + axes)

            while True:
                record = binary.read(record_format.size)
                if not record:
                    break
                if len(record) != record_format.size:
                    raise ValueError(f"Incomplete record at byte {count * record_format.size}.")

                values = record_format.unpack(record)
                if legacy or rtc_v1:
                    elapsed_us, x, y, z = values[:4]
                    rtc_us = 0 if legacy else values[4]
                else:
                    rtc_us, x, y, z = values
                date_time = ""
                if rtc_us:
                    try:
                        date_time = (EPOCH + timedelta(microseconds=rtc_us)).isoformat(
                            sep=" ", timespec="microseconds"
                        )
                    except OverflowError as exc:
                        raise ValueError(
                            f"Invalid RTC timestamp in record {count + 1}. "
                            "Check the log format; older logs need --legacy or --rtc-v1."
                        ) from exc

                accel = [x, y, z] if raw else [f"{v / lsb_per_g:.6f}" for v in (x, y, z)]
                row = [date_time, elapsed_us] if legacy or rtc_v1 else [date_time]
                writer.writerow(row + accel)
                count += 1

    return count


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="Binary .BIN sensor log to convert.")
    parser.add_argument(
        "-o", "--output", type=Path,
        help="CSV destination (default: input filename with .csv extension). Must not exist.",
    )
    formats = parser.add_mutually_exclusive_group()
    formats.add_argument(
        "--legacy", action="store_true",
        help="Read older 16-byte records without RTC timestamps (default: 20-byte RTC-first records).",
    )
    formats.add_argument(
        "--rtc-v1", action="store_true",
        help="Read older 24-byte records with elapsed time first and RTC time last.",
    )
    parser.add_argument(
        "--range", dest="range_g", type=int, choices=sorted(LSB_PER_G), default=DEFAULT_RANGE_G,
        help="ADXL357 measurement range in g used when recording (default: 10).",
    )
    parser.add_argument(
        "--raw", action="store_true",
        help="Write raw sensor counts (x,y,z) instead of acceleration in g (x_g,y_g,z_g).",
    )
    args = parser.parse_args()
    destination = args.output if args.output is not None else args.input.with_suffix(".csv")

    try:
        count = convert_file(
            args.input, destination, args.legacy, args.rtc_v1, args.raw, args.range_g
        )
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Error: {exc}\n")

    print(f"Converted {count} records to {destination}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
