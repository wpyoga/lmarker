# lmarker

Open client for the Lmark LK-300B label printer. Works from a laptop (Linux, macOS, Windows) over BLE.

## Install

    python3 -m venv .venv
    .venv/bin/pip install -e '.[dev]'

## Use

    lmarker scan --name lmark          # find the printer, note its address
    lmarker inspect <ADDRESS>          # show GATT table, ask for status
    lmarker encode examples/labels.csv # show the job bytes, no printer needed
    lmarker print <ADDRESS> examples/labels.csv
    lmarker print LK-300B examples/labels.csv   # a name works when exactly one device has it

Label files:

- `.txt`: one label per line. `Line 1 | Line 2`. A line that starts with `#` is a comment.
- `.csv`: columns `line1` (required), `line2, repeat, length_mm, text_size, style, orientation, serial, serial_start, serial_end`.

Run `lmarker print --help` for density, cut mode, tape size, and chunk options.

## Status

The encoder follows the vendor app (see `docs/PROTOCOL.md`). It is **not tested on a real printer yet**.
Start with `lmarker inspect` and one short label.
