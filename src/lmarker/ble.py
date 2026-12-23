"""BLE transport for Lmark printers (GATT service FFE0, characteristic FFE1).

Differences from the vendor app, on purpose:
 * Chunk size follows the MTU that the link really negotiated. The app
   always assumes 200 bytes, even when the MTU change failed.
 * Writes use "write with response" when the printer allows it. Each chunk
   is confirmed before the next one starts. The app sends without
   confirmation and sleeps 200 ms between chunks.
 * The job is never sent a second time after a failure in the middle of the
   transfer. That would risk a double print.
"""
from __future__ import annotations

import asyncio
import time
import warnings
from typing import Callable

from bleak import BleakClient, BleakScanner
from bleak.backends.characteristic import BleakGATTCharacteristic

from .protocol import STATUS_REQUEST

SERVICE_UUID = "0000ffe0-0000-1000-8000-00805f9b34fb"
WRITE_UUID = "0000ffe1-0000-1000-8000-00805f9b34fb"
NOTIFY_UUID = "0000ffe9-0000-1000-8000-00805f9b34fb"
MAX_CHUNK = 200  # the app uses 203 - 3
PRINT_OVER = b"Print Over"  # the printer sends this text when a job ends or is cancelled


class PrinterError(RuntimeError):
    pass


async def scan(timeout: float = 8.0, name: str | None = None):
    """Return a list of (address, name, rssi) for BLE devices in range."""
    found = await BleakScanner.discover(timeout=timeout, return_adv=True)
    rows = []
    for dev, adv in found.values():
        n = dev.name or adv.local_name or ""
        has_svc = any(u.lower() == SERVICE_UUID for u in adv.service_uuids)
        if name and name.lower() not in n.lower():
            continue
        rows.append((dev.address, n, adv.rssi, has_svc))
    rows.sort(key=lambda r: -r[2])
    return rows


class Printer:
    def __init__(
        self,
        address: str,
        *,
        chunk: int | None = None,
        ack: bool = True,
        gap: float = 0.05,
        retries: int = 3,
        log: Callable[[str], None] = lambda m: None,
    ):
        self.address = address
        self.chunk_override = chunk
        self.ack = ack
        self.gap = gap
        self.retries = retries
        self.log = log
        self.client: BleakClient | None = None
        self.write_char: BleakGATTCharacteristic | None = None
        self.replies: asyncio.Queue[bytes] = asyncio.Queue()
        self.reply_log: list[tuple[float, bytes]] = []  # (seconds since connect, data)
        self._t0 = time.monotonic()
        self._print_over = asyncio.Event()

    # -- connection -------------------------------------------------------
    async def connect(self) -> None:
        last: Exception | None = None
        for attempt in range(1, self.retries + 1):
            client = BleakClient(self.address, timeout=15.0)
            try:
                await client.connect()
                self.client = client
                self._t0 = time.monotonic()
                await self._acquire_mtu()
                self._pick_characteristics()
                await self._subscribe()
                self.log(f"connected, MTU {client.mtu_size}, chunk {self.chunk_size()}")
                return
            except Exception as e:  # noqa: BLE001 - report and retry
                last = e
                self.log(f"connect attempt {attempt}/{self.retries} failed: {e}")
                try:
                    await client.disconnect()
                except Exception:  # noqa: BLE001
                    pass
                await asyncio.sleep(1.0 * attempt)
        raise PrinterError(f"cannot connect to {self.address}: {last}")

    async def disconnect(self) -> None:
        if self.client is not None:
            try:
                await self.client.disconnect()
            finally:
                self.client = None

    async def __aenter__(self) -> "Printer":
        await self.connect()
        return self

    async def __aexit__(self, *exc) -> None:
        await self.disconnect()

    async def _acquire_mtu(self) -> None:
        """BlueZ only reports the real MTU after this call. Other platforms do not need it."""
        assert self.client is not None
        acquire = getattr(getattr(self.client, "_backend", None), "_acquire_mtu", None)
        if acquire is None:
            return
        try:
            await acquire()
        except Exception as e:  # noqa: BLE001 - keep the default MTU
            self.log(f"could not read MTU ({e}); using 23")

    def _pick_characteristics(self) -> None:
        assert self.client is not None
        svc = self.client.services.get_service(SERVICE_UUID)
        char = svc.get_characteristic(WRITE_UUID) if svc else None
        if char is None:
            char = self._fallback_characteristic()
        self.write_char = char

    def _fallback_characteristic(self) -> BleakGATTCharacteristic:
        """App 1.5.5 does the same: when FFE0/FFE1 is missing, use another writable one."""
        assert self.client is not None
        for svc in self.client.services:
            if svc.uuid[4:8].lower() in ("1800", "1801", "180a"):  # standard services
                continue
            for c in svc.characteristics:
                if "write" in c.properties or "write-without-response" in c.properties:
                    self.log(f"FFE1 not found, using {c.uuid} in service {svc.uuid}")
                    return c
        raise PrinterError(
            "no writable characteristic found. Run 'lmarker inspect' and report the output."
        )

    async def _subscribe(self) -> None:
        assert self.client is not None and self.write_char is not None
        svc = self.client.services.get_service(SERVICE_UUID)
        seen = set()
        extra = svc.get_characteristic(NOTIFY_UUID) if svc else None
        for c in [self.write_char, extra]:
            if c is None or c.uuid in seen:
                continue
            seen.add(c.uuid)
            if "notify" in c.properties or "indicate" in c.properties:
                await self.client.start_notify(c, self._on_notify)
                self.log(f"notifications on {c.uuid[4:8].upper()}")

    def _on_notify(self, _char, data: bytearray) -> None:
        d = bytes(data)
        self.reply_log.append((time.monotonic() - self._t0, d))
        self.log(f"<- {d.hex(' ')}")
        if d == PRINT_OVER:
            self._print_over.set()  # not a status reply: keep it out of the queue
            return
        self.replies.put_nowait(d)

    def clear_print_over(self) -> None:
        self._print_over.clear()

    async def wait_print_over(self, timeout: float) -> bool:
        """Wait for the 'Print Over' message. Return False on timeout."""
        try:
            await asyncio.wait_for(self._print_over.wait(), timeout)
            return True
        except asyncio.TimeoutError:
            return False

    # -- I/O --------------------------------------------------------------
    def chunk_size(self) -> int:
        if self.chunk_override:
            return self.chunk_override
        assert self.client is not None
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            mtu = getattr(self.client, "mtu_size", 23) or 23
        return max(20, min(MAX_CHUNK, mtu - 3))

    async def status(self, timeout: float = 3.0) -> bytes | None:
        """Send the status request. Return the first reply, or None."""
        while not self.replies.empty():
            self.replies.get_nowait()
        await self.send(STATUS_REQUEST)
        try:
            return await asyncio.wait_for(self.replies.get(), timeout)
        except asyncio.TimeoutError:
            return None

    async def send(self, data: bytes, progress: Callable[[int, int], None] | None = None) -> None:
        assert self.client is not None and self.write_char is not None
        props = self.write_char.properties
        use_response = self.ack and "write" in props
        if not use_response and "write-without-response" not in props:
            raise PrinterError(f"FFE1 is not writable (properties: {props})")
        size = self.chunk_size()
        sent = 0
        try:
            for i in range(0, len(data), size):
                part = data[i : i + size]
                await self.client.write_gatt_char(self.write_char, part, response=use_response)
                sent += len(part)
                if progress:
                    progress(sent, len(data))
                if not use_response:
                    await asyncio.sleep(self.gap)
        except Exception as e:  # noqa: BLE001
            raise PrinterError(
                f"link failed after {sent} of {len(data)} bytes. "
                "Do not resend before you check the printer: it may hold a partial job."
            ) from e
