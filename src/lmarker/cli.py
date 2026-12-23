"""Command line tool: scan, inspect, encode, print."""
from __future__ import annotations

import argparse
import asyncio
import sys
import time

from bleak.exc import BleakError

from . import ble
from .labels import load_labels
from .protocol import (
    CUT_MODES,
    DEFAULT_LEFT_RIGHT,
    MEDIA_SIZES,
    ProtocolError,
    Settings,
    APP_MAX_JOB_BYTES,
    split_jobs,
)


def _add_job_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("file", help="labels file: .csv (see examples/) or .txt (one label per line)")
    p.add_argument("--device", choices=sorted(DEFAULT_LEFT_RIGHT), default="320", help="320 = LK-300B")
    p.add_argument("--media", choices=sorted(MEDIA_SIZES), default="TUB", help="TUB = tube, STU = heat-shrink tube, LAB = stickers")
    p.add_argument("--size", default="3.0", help="TUB/STU: 3.0 4.0 5.0 6.0. LAB: 6 9 12 (mm)")
    p.add_argument("--copies", type=int, default=1,
                   help="copies of the whole job (default 1). Each copy gets its own lead. Use --repeat instead")
    p.add_argument("--cut", choices=sorted(CUT_MODES), default="line")
    p.add_argument("--density", type=int, default=5, help="1..15")
    p.add_argument("--word-space", type=int, default=0, help="0..20")
    p.add_argument("--align", choices=["left", "center"], default="center")
    p.add_argument("--left-right", type=int, default=None)
    p.add_argument("--media-adjust", type=float, default=0.0)
    p.add_argument("--up-down", type=float, default=0.0)
    p.add_argument("--length", type=int, default=None, metavar="MM",
                   help="fixed label length in mm (0 = automatic). A CSV column overrides it")
    p.add_argument("--repeat", type=int, default=None, metavar="N",
                   help="copies of each label, printed one label after the other (1..9999). "
                        "This is the app's repeat. A CSV column overrides it")
    p.add_argument("--text-size", type=int, choices=range(1, 7), default=None,
                   help="text size 1..6 for labels that do not set it")
    p.add_argument("--max-job-bytes", type=int, default=APP_MAX_JOB_BYTES, metavar="N",
                   help="split the labels into several jobs of at most N bytes (default 10000, "
                        "the vendor app limit; 0 = never split). A longer job can hang the printer")
    p.add_argument("--zoom", type=int, choices=[100, 50], default=100)


def _settings(a: argparse.Namespace) -> Settings:
    return Settings(
        device=a.device, media=a.media, size=a.size, copies=a.copies, cut=a.cut,
        density=a.density, word_space=a.word_space, align=a.align,
        left_right=a.left_right, media_adjust=a.media_adjust, up_down=a.up_down, zoom=a.zoom,
    )


def _build(a: argparse.Namespace) -> list[bytes]:
    defaults = {}
    if a.length is not None:
        defaults["length_mm"] = a.length
    if a.repeat is not None:
        defaults["repeat"] = a.repeat
    if a.text_size is not None:
        defaults["text_size"] = a.text_size
    return split_jobs(load_labels(a.file, defaults), _settings(a), a.max_job_bytes)


async def _scan(a) -> int:
    rows = await ble.scan(a.timeout, a.name)
    if not rows:
        print("No device found.")
        return 1
    for addr, name, rssi, svc in rows:
        print(f"{addr}  rssi {rssi:4d}  {'FFE0 ' if svc else '     '} {name}")
    return 0


async def _inspect(a) -> int:
    async with ble.Printer(a.address, log=print) as pr:
        assert pr.client is not None
        for svc in pr.client.services:
            print(f"service {svc.uuid}")
            for c in svc.characteristics:
                print(f"  char {c.uuid}  {','.join(c.properties)}")
        reply = await pr.status()
        print("status reply:", reply.hex(" ") if reply is not None else "none (timeout)")
    return 0


async def _wait_idle(pr: ble.Printer, seconds: float, what: str) -> bytes | None:
    """Ask for the status until the printer replies, or until `seconds` have passed."""
    deadline = time.monotonic() + seconds
    while True:
        reply = await pr.status()
        if reply is not None or time.monotonic() >= deadline:
            return reply
        print(f"{what}: no reply, the printer may be busy...")


async def _print(a) -> int:
    jobs = _build(a)
    print(f"{len(jobs)} job(s): " + ", ".join(f"{len(j)} bytes" for j in jobs))
    if len(jobs) > 1 and a.no_status:
        raise ble.PrinterError("several jobs need the status request to wait between them")

    def log(m: str) -> None:
        if a.verbose or m.startswith("<-"):
            print(("\n" if m.startswith("<-") else "") + m)

    async with ble.Printer(a.address, chunk=a.chunk, ack=not a.no_ack, gap=a.gap, log=log) as pr:
        for n, data in enumerate(jobs, start=1):
            if not a.no_status:
                # The first job: wait only as long as --wait-idle says, then send anyway.
                # Later jobs: never send before the printer is idle (a full buffer hangs it).
                limit = a.wait_idle if n == 1 else a.idle_timeout
                reply = await _wait_idle(pr, limit, "status")
                print("status:", reply.hex(" ") if reply is not None else "no reply")
                if reply is None and n > 1:
                    raise ble.PrinterError(
                        f"printer not idle after {a.idle_timeout:.0f} s. Job {n} of {len(jobs)} "
                        "not sent. Raise --idle-timeout or check the printer"
                    )
            print(f"job {n}/{len(jobs)}")
            await pr.send(data, progress=lambda s, t: print(f"\r{s}/{t}", end="", flush=True))
            print()
        print("sent. Wait for the printer to finish.")
        await asyncio.sleep(a.wait)
        print(f"printer replies ({len(pr.reply_log)}):")
        for ts, d in pr.reply_log:
            print(f"  +{ts:6.2f}s  {d.hex(' ') or '(empty)'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="lmarker", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("scan", help="find BLE devices")
    p.add_argument("--timeout", type=float, default=8.0)
    p.add_argument("--name", help="only names that contain this text")
    p.set_defaults(fn=_scan)

    p = sub.add_parser("inspect", help="list GATT services and ask for printer status")
    p.add_argument("address")
    p.set_defaults(fn=_inspect)

    p = sub.add_parser("encode", help="build the job and show it as hex (no printer needed)")
    _add_job_args(p)
    p.set_defaults(fn=None)

    p = sub.add_parser("print", help="send the labels to the printer")
    p.add_argument("address")
    _add_job_args(p)
    p.add_argument("--chunk", type=int, help="force a chunk size in bytes")
    p.add_argument("--no-ack", action="store_true", help="use write-without-response")
    p.add_argument("--gap", type=float, default=0.05, help="delay between chunks with --no-ack")
    p.add_argument("--no-status", action="store_true", help="skip the status request")
    p.add_argument("--wait-idle", type=float, default=0.0, metavar="SEC",
                   help="ask for status again for up to SEC seconds before the send (the printer "
                        "gives no reply while it prints). Default 0: ask once and send anyway")
    p.add_argument("--idle-timeout", type=float, default=1800.0, metavar="SEC",
                   help="between jobs: seconds to wait for an idle printer (default 1800)")
    p.add_argument("--wait", type=float, default=5.0, help="seconds to stay connected after send, to collect replies")
    p.add_argument("-v", "--verbose", action="store_true")
    p.set_defaults(fn=_print)

    a = ap.parse_args(argv)
    try:
        if a.cmd == "encode":
            jobs = _build(a)
            for j in jobs:
                print(j.hex(" "))
            print(f"{len(jobs)} job(s): " + ", ".join(str(len(j)) for j in jobs), file=sys.stderr)
            return 0
        return asyncio.run(a.fn(a))
    except (ProtocolError, ble.PrinterError, BleakError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
