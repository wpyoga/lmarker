"""Print label files in turn and show the end message and the time of each job.

Use it to find out when the printer sends 'RibbonOver' and when a job prints nothing.
Look at the tube while it runs, and compare with the table at the end.

  ./venv/bin/python test-scripts/job_matrix.py ADDRESS FILE [FILE ...] [--rounds N] [--reconnect]

Each round prints every FILE once, in the order given. Each file is one job.
"""
from __future__ import annotations

import argparse
import asyncio
import time

from lmarker import ble
from lmarker.labels import load_labels
from lmarker.protocol import Settings, split_jobs


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("address", help="device address, or the name of one device")
    ap.add_argument("files", nargs="+")
    ap.add_argument("--rounds", type=int, default=1)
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
    rows: list[tuple[int, str, str, float]] = []
    pr = ble.Printer(address)
    if not a.reconnect:
        await pr.connect()
    try:
        n = 0
        for _ in range(a.rounds):
            for name, data in jobs:
                n += 1
                if a.reconnect:
                    pr = ble.Printer(address)
                    await pr.connect()
                pr.clear_print_over()
                t0 = time.monotonic()
                await pr.send(data)
                end = await pr.wait_job_end(a.timeout)
                dt = time.monotonic() - t0
                rows.append((n, name, {"over": "Print Over", "ribbon": "RibbonOver"}.get(end or "", "TIMEOUT"), dt))
                print(f"{n:3d}  {name:28s} {rows[-1][2]:11s} {dt:5.1f} s", flush=True)
                if a.reconnect:
                    await pr.disconnect()
    finally:
        if not a.reconnect:
            await pr.disconnect()

    print("\n  #  file                         end         seconds  printed? (fill in)")
    for n, name, end, dt in rows:
        print(f"{n:3d}  {name:28s} {end:11s} {dt:7.1f}  ")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
