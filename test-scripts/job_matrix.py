"""Print label files in turn and show the end message and the time of each job.

Use it to find out when the printer sends 'RibbonOver' and when a job prints nothing.
Look at the tube while it runs, and compare with the table at the end.

  ./venv/bin/python test-scripts/job_matrix.py ADDRESS FILE [FILE ...]
        [--per-file N] [--pause SEC] [--gap SEC] [--rounds N] [--reconnect] [--length MM]

Each FILE is one job. A round prints the files in the order given. For each file it prints
N jobs in a row (--per-file), then waits SEC seconds (--pause) before the next file.
A job that ends after less than 7 s is marked FAST: it probably did not print.
"""
from __future__ import annotations

import argparse
import asyncio
import time

from lmarker import ble
from lmarker.labels import load_labels
from lmarker.protocol import Settings, split_jobs


FAST = 7.0  # seconds. Failed jobs end after 3.9-5.9 s. Good jobs take 8 s or more


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("address", help="device address, or the name of one device")
    ap.add_argument("files", nargs="+")
    ap.add_argument("--rounds", type=int, default=1, help="repeat the whole sequence N times")
    ap.add_argument("--per-file", type=int, default=1, metavar="N", help="jobs in a row for each file")
    ap.add_argument("--pause", type=float, default=0.0, metavar="SEC", help="wait between two files")
    ap.add_argument("--gap", type=float, default=0.0, metavar="SEC", help="wait between two jobs")
    ap.add_argument("--reconnect", action="store_true", help="a new Bluetooth connection for each job")
    ap.add_argument("--length", type=int, default=20, help="label length in mm")
    ap.add_argument("--density", type=int, default=8)
    ap.add_argument("--timeout", type=float, default=120.0, help="seconds to wait for a job end message")
    a = ap.parse_args()

    settings = Settings(media="TUB", size="3.0", cut="half", density=a.density, align="center")
    jobs = []
    for f in a.files:
        parts = split_jobs(load_labels(f, {"length_mm": a.length}), settings)
        if len(parts) != 1:
            raise SystemExit(f"{f}: more than one job. Use a shorter file")
        jobs.append((f, parts[0]))

    address = await ble.resolve(a.address)
    rows: list[tuple[int, str, str, float]] = []  # number, file, end message, seconds
    pr = ble.Printer(address)
    if not a.reconnect:
        await pr.connect()
    try:
        n = 0
        for _ in range(a.rounds):
            for name, data in jobs:
                for _k in range(a.per_file):
                    n += 1
                    if a.reconnect:
                        pr = ble.Printer(address)
                        await pr.connect()
                    pr.clear_print_over()
                    t0 = time.monotonic()
                    await pr.send(data)
                    end = await pr.wait_job_end(a.timeout)
                    dt = time.monotonic() - t0
                    msg = {"over": "Print Over", "ribbon": "RibbonOver"}.get(end or "", "TIMEOUT")
                    rows.append((n, name, msg, dt))
                    print(f"{n:3d}  {name:28s} {msg:11s} {dt:5.1f} s{'  FAST' if dt < FAST else ''}", flush=True)
                    if a.reconnect:
                        await pr.disconnect()
                    if a.gap > 0:
                        await asyncio.sleep(a.gap)
                if a.pause > 0:
                    print(f"     pause {a.pause:.0f} s", flush=True)
                    await asyncio.sleep(a.pause)
    finally:
        if not a.reconnect:
            await pr.disconnect()

    print("\n  #  file                         end         seconds  printed? (fill in)")
    for n, name, end, dt in rows:
        print(f"{n:3d}  {name:28s} {end:11s} {dt:7.1f}{'  FAST' if dt < FAST else ''}")
    print("\nfile                         Print Over  RibbonOver  FAST")
    for name, _ in jobs:
        mine = [r for r in rows if r[1] == name]
        print(f"{name:28s} {sum(r[2] == 'Print Over' for r in mine):10d}  "
              f"{sum(r[2] == 'RibbonOver' for r in mine):10d}  {sum(r[3] < FAST for r in mine):4d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
