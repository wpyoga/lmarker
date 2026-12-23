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
    DEFAULT_CUT_OFFSET,
    DOTS_PER_MM,
    MEDIA_SIZES,
    ProtocolError,
    Settings,
    DEFAULT_MAX_JOB_BYTES,
    split_jobs,
)


def _add_job_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("file", help="labels file: .csv (see examples/) or .txt (one label per line)")
    p.add_argument("--device", choices=sorted(DEFAULT_CUT_OFFSET), default="320", help="320 = LK-300B")
    p.add_argument("--media", choices=sorted(MEDIA_SIZES), default="TUB", help="TUB = tube, STU = heat-shrink tube, LAB = stickers")
    p.add_argument("--size", default="3.0", help="TUB/STU: 3.0 4.0 5.0 6.0. LAB: 6 9 12 (mm)")
    p.add_argument("--copies", type=int, default=1,
                   help="print the whole set of labels N times (default 1). Each set has its own handle. "
                        "Good for identical panels. To repeat each label in a row use --repeat-each")
    p.add_argument("--cut", choices=sorted(CUT_MODES), default="line")
    p.add_argument("--density", type=int, default=5, help="1..15")
    p.add_argument("--word-space", type=int, default=0, help="0..20")
    p.add_argument("--align", choices=["left", "center"], default="center")
    p.add_argument("--cut-shift", type=float, default=0.0, metavar="MM",
                   help="move the cuts along the tube against the text. Plus = later, minus = "
                        "earlier. The default 0 is right for the LK-300B. It does not change the handle")
    p.add_argument("--left-right", type=int, default=None, metavar="DOTS",
                   help="EXPERT MODE, DO NOT USE. The raw cut offset in dots (12 dots = 1 mm). "
                        "The LK-300B default is 384. Use --cut-shift instead")
    p.add_argument("--length-adjust", dest="length_adjust", type=float, default=0.0,
                   metavar="PERCENT", help="make the labels longer (plus) or shorter (minus), -20..20 percent. "
                   "Text size and centering stay the same")
    p.add_argument("--up-down", type=float, default=0.0, metavar="N",
                   help="move the text across the tube, -3.0..3.0 (unit not measured yet)")
    p.add_argument("--length", type=int, default=None, metavar="MM",
                   help="fixed label length in mm (0 = automatic). A CSV column overrides it")
    p.add_argument("--repeat-each", dest="repeat", type=int, default=None, metavar="N",
                   help="print each label N times in a row (1..9999), then the next label. "
                        "One handle for the job. A CSV column 'repeat' overrides it")
    p.add_argument("--text-size", type=int, choices=range(1, 7), default=None,
                   help="text size 1..6 for labels that do not set it")
    p.add_argument("--max-job-bytes", type=int, default=DEFAULT_MAX_JOB_BYTES, metavar="N",
                   help="split the labels into several jobs of at most N bytes (default 16000; "
                        "the vendor app uses 10000; 0 = never split). A job above 16384 bytes hangs the printer")
    p.add_argument("--unsafe-text", action="store_true",
                   help="send characters that the vendor app refuses. They can hang the printer")
    p.add_argument("--zoom", type=int, choices=[100, 50], default=100)


def _settings(a: argparse.Namespace) -> Settings:
    if a.left_right is not None and a.cut_shift:
        raise ProtocolError("use --cut-shift or --left-right, not both")
    cut_offset = a.left_right
    if cut_offset is None and a.cut_shift:
        cut_offset = DEFAULT_CUT_OFFSET[a.device] + round(a.cut_shift * DOTS_PER_MM)
    return Settings(
        device=a.device, media=a.media, size=a.size, copies=a.copies, cut=a.cut,
        density=a.density, word_space=a.word_space, align=a.align,
        cut_offset=cut_offset, length_adjust=a.length_adjust, up_down=a.up_down, zoom=a.zoom, strict_text=not a.unsafe_text,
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


async def _address(a) -> str:
    address = await ble.resolve(a.address, a.scan_time)
    if address != a.address:
        print(f"printer '{a.address}' = {address}")
    return address


async def _inspect(a) -> int:
    async with ble.Printer(await _address(a), log=print) as pr:
        assert pr.client is not None
        for svc in pr.client.services:
            print(f"service {svc.uuid}")
            for c in svc.characteristics:
                print(f"  char {c.uuid}  {','.join(c.properties)}")
        reply = await pr.status()
        print("status reply:", reply.hex(" ") if reply is not None else "none (timeout)")
    return 0


def _show(d: bytes) -> str:
    """Show a printer message as text when it is plain ASCII, else as hex."""
    try:
        s = d.decode("ascii")
    except UnicodeDecodeError:
        return d.hex(" ")
    return s if s and s.isprintable() else d.hex(" ")


async def _wait_over(
    pr: ble.Printer, seconds: float, what: str, stop_on_ribbon: bool = False, grace: float = 0.0
) -> tuple[str, float] | None:
    """Wait for the end of a job. Return ("over" or "ribbon", seconds waited), or None on timeout.

    'Print Over' and 'RibbonOver' both end a job. 'RibbonOver' also comes after a good print
    when the cartridge chip counter is used up. It stops the run only with `stop_on_ribbon`.
    """
    start = time.monotonic()
    while time.monotonic() - start < seconds:
        step = min(30.0, seconds - (time.monotonic() - start))
        end = await pr.wait_job_end(step)
        if end == "ribbon":
            if stop_on_ribbon:
                raise ble.PrinterError(
                    f"{what}: the printer sent 'RibbonOver'. The next job was not sent"
                )
            print(f"{what}: the printer sent 'RibbonOver'")
            took = time.monotonic() - start
            if grace > 0:
                t0 = time.monotonic()
                if await pr.wait_print_over(grace):
                    print(f"{what}: 'Print Over' followed after {time.monotonic() - t0:.1f} s")
                else:
                    print(f"{what}: no 'Print Over' in {grace:.0f} s after 'RibbonOver'")
            return "ribbon", took
        if end == "over":
            return "over", time.monotonic() - start
        print(f"{what}: {time.monotonic() - start:.0f} s, still waiting (Ctrl-C to stop)...")
    return None


async def _run_job(pr, data: bytes, n: int, total: int, a) -> None:
    """Send one job and wait for its end. Send it again when the printer rejects it.

    The printer checks the ribbon cartridge at the start of a job. About one job in four
    fails this check: it ends after 4-6 s with 'RibbonOver', prints nothing, and the screen
    says that the ribbon is invalid. A good job takes 8 s or more.
    """
    for attempt in range(a.retry + 1):
        pr.clear_print_over()
        print(f"job {n}/{total}" + (f" (try {attempt + 1})" if attempt else ""))
        await _send_protected(pr, data, lambda s, t: print(f"\r{s}/{t}", end="", flush=True))
        print()
        if n == total and a.no_wait:
            return  # no end message to check
        result = await _wait_over(pr, a.idle_timeout, f"job {n}", a.stop_on_ribbon_over, a.ribbon_grace)
        if result is None:
            raise ble.PrinterError(
                f"no job end message after {a.idle_timeout:.0f} s. Job {n} of {total} "
                "may be stuck. The next job was not sent. Check the printer"
            )
        kind, took = result
        if kind == "ribbon" and took < a.fail_time:
            if attempt < a.retry:
                print(f"job {n}: ended after {took:.1f} s with 'RibbonOver'. The printer rejected "
                      f"the job (ribbon check). Sending it again ({attempt + 1} of {a.retry})")
                await asyncio.sleep(a.retry_delay)
                continue
            raise ble.PrinterError(
                f"job {n} was rejected {a.retry + 1} times (ended after {took:.1f} s with "
                "'RibbonOver'). Check that the cartridge sits right"
            )
        print(f"job {n} finished after {took:.0f} s")
        return


async def _send_protected(pr, data: bytes, progress=None) -> None:
    """Send one job. A first Ctrl-C does not cut the job: a half job hangs the printer.

    The send ends, then the interrupt goes on. A second Ctrl-C stops at once.
    """
    task = asyncio.ensure_future(pr.send(data, progress=progress))
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        print("\nCtrl-C: the send ends first, because a half job hangs the printer. "
              "Press Ctrl-C again to force a stop.")
        await task
        print("The job is sent. Cancel it on the printer if you do not want it.")
        raise


async def _print(a) -> int:
    jobs = _build(a)
    print(f"{len(jobs)} job(s): " + ", ".join(f"{len(j)} bytes" for j in jobs))

    def log(m: str) -> None:
        if a.verbose or m.startswith("<-"):
            print(("\n" if m.startswith("<-") else "") + m)

    async with ble.Printer(await _address(a), chunk=a.chunk, ack=not a.no_ack, gap=a.gap, log=log) as pr:
        if not a.no_status:
            reply = await pr.status()
            print("status:", reply.hex(" ") if reply is not None else "no reply (printer busy?)")
            if reply is None and a.wait_idle > 0:
                if await _wait_over(pr, a.wait_idle, "busy", a.stop_on_ribbon_over) is None:
                    print("warning: still busy. The job is sent anyway.")
        for n, data in enumerate(jobs, start=1):
            # The next job waits for the end of this one. A full buffer hangs the printer.
            await _run_job(pr, data, n, len(jobs), a)
        print(f"printer messages ({len(pr.reply_log)}):")
        for ts, d in pr.reply_log:
            print(f"  +{ts:6.2f}s  {_show(d) or '(empty)'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="lmarker", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("scan", allow_abbrev=False, help="find BLE devices")
    p.add_argument("--timeout", type=float, default=8.0)
    p.add_argument("--name", help="only names that contain this text")
    p.set_defaults(fn=_scan)

    p = sub.add_parser("inspect", allow_abbrev=False, help="list GATT services and ask for printer status")
    p.add_argument("address", help="device address, or the name of one device")
    p.add_argument("--scan-time", type=float, default=6.0, help="seconds to look for a name")
    p.set_defaults(fn=_inspect)

    p = sub.add_parser("encode", allow_abbrev=False, help="build the job and show it as hex (no printer needed)")
    _add_job_args(p)
    p.set_defaults(fn=None)

    p = sub.add_parser("print", allow_abbrev=False, help="send the labels to the printer")
    p.add_argument("address", help="device address, or the name of one device")
    p.add_argument("--scan-time", type=float, default=6.0, help="seconds to look for a name")
    _add_job_args(p)
    p.add_argument("--chunk", type=int, help="force a chunk size in bytes")
    p.add_argument("--no-ack", action="store_true", help="use write-without-response")
    p.add_argument("--gap", type=float, default=0.05, help="delay between chunks with --no-ack")
    p.add_argument("--no-status", action="store_true", help="skip the status request")
    p.add_argument("--wait-idle", type=float, default=0.0, metavar="SEC",
                   help="when the printer is busy at the start, wait up to SEC seconds for 'Print Over' "
                        "before the send. Default 0: send anyway")
    p.add_argument("--idle-timeout", type=float, default=1800.0, metavar="SEC",
                   help="seconds to wait for 'Print Over' after each job (default 1800)")
    p.add_argument("--stop-on-ribbon-over", action="store_true",
                   help="stop after a 'RibbonOver' message. Without it the message only gives a warning")
    p.add_argument("--retry", type=int, default=3, metavar="N",
                   help="send a job again, up to N times, when the printer rejects it (default 3)")
    p.add_argument("--retry-delay", type=float, default=1.0, metavar="SEC",
                   help="seconds to wait before a job is sent again (default 1)")
    p.add_argument("--fail-time", type=float, default=7.0, metavar="SEC",
                   help="a job that ends with 'RibbonOver' in less than SEC seconds was rejected "
                        "(default 7). Failed jobs ended after 3.9-5.9 s, good jobs after 8.0 s or more")
    p.add_argument("--ribbon-grace", type=float, default=0.0, metavar="SEC",
                   help="after 'RibbonOver', wait SEC seconds to see if 'Print Over' follows. "
                        "It never did in the tests, so the default is 0")
    p.add_argument("--no-wait", action="store_true",
                   help="do not wait for 'Print Over' after the last job")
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
