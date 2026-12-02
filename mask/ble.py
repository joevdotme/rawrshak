"""bleak-based client for Shining Mask devices. Runs on Windows (WSL2 has no Bluetooth)."""

from __future__ import annotations

import asyncio
import logging

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice

from . import protocol as p
from . import slots as slot_cache

log = logging.getLogger(__name__)


async def scan(timeout: float = 8.0) -> list[BLEDevice]:
    devices = await BleakScanner.discover(timeout=timeout)
    return [d for d in devices if (d.name or "").startswith(p.DEVICE_NAME_PREFIX)]


class Mask:
    def __init__(self, address: str):
        self.address = address
        self.client = BleakClient(address)
        self.responses: asyncio.Queue[p.Message] = asyncio.Queue()
        self.paced = False  # set when the mask doesn't ack upload chunks

    async def __aenter__(self) -> "Mask":
        await self.client.connect()
        await self.client.start_notify(p.NOTIFY_UUID, self._on_notify)
        return self

    async def __aexit__(self, *exc) -> None:
        try:
            await self.client.stop_notify(p.NOTIFY_UUID)
        finally:
            await self.client.disconnect()

    def _on_notify(self, _char, data: bytearray) -> None:
        msg = p.decode(bytes(data)) if len(data) == 16 else None
        log.debug("<- %s", msg or bytes(data).hex(" "))
        if msg:
            self.responses.put_nowait(msg)

    def _drain(self) -> None:
        while not self.responses.empty():
            self.responses.get_nowait()

    async def expect(self, prefix: str, timeout: float = 5.0) -> p.Message:
        """Wait for a response whose name starts with prefix, skipping others."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise TimeoutError(f"no {prefix} from mask")
            msg = await asyncio.wait_for(self.responses.get(), remaining)
            if msg.name.startswith(prefix):
                return msg
            log.debug("skipping %s while waiting for %s", msg, prefix)

    async def send(self, block: bytes) -> None:
        log.debug("-> %s", p.decode(block))
        await self.client.write_gatt_char(p.CMD_UUID, block, response=True)

    # --- high level ---

    async def check(self) -> int:
        """Raw CHEC reply byte. Docs call it the DIY image count, but an SL016 always
        answers 0x22, so don't use it to pick slots."""
        self._drain()
        await self.send(p.chec())
        msg = await self.expect("CHEC")
        return msg.args[0] if msg.args else 0

    async def light(self, level: int) -> None:
        await self.send(p.light(level))

    async def imag(self, n: int) -> None:
        await self.send(p.imag(n))

    async def anim(self, n: int) -> None:
        await self.send(p.anim(n))

    async def play(self, slots: list[int]) -> None:
        self._drain()
        await self.send(p.play(slots))
        try:
            await self.expect("PLAYOK", timeout=3)
        except TimeoutError:
            log.warning("no PLAYOK (continuing)")

    def _link(self) -> str:
        """Current connection interval, Windows only (bleak doesn't expose it)."""
        try:
            params = self.client._backend._requester.get_connection_parameters()  # noqa: SLF001
            return f"{params.connection_interval * 1.25:.1f} ms interval"
        except Exception:
            return "unknown"

    async def prefer_fast_link(self) -> str:
        """Ask Windows 11 for a throughput-optimized connection (short interval).
        Windows often settles on a slow power-saving interval, which caps how fast we can switch frames."""
        before = self._link()
        try:
            from winrt.windows.devices.bluetooth import BluetoothLEPreferredConnectionParameters as P

            self.client._backend._requester.request_preferred_connection_parameters(P.throughput_optimized)  # noqa: SLF001
        except Exception as e:  # not Windows 11, or bleak internals changed
            return f"link: {before} (couldn't request fast mode: {e.__class__.__name__})"
        await asyncio.sleep(1.0)  # let the link renegotiate
        return f"link: {before} -> {self._link()}"

    async def show(self, slot: int) -> None:
        """Switch to one DIY slot as fast as possible (no PLAYOK wait), for animate."""
        await self.client.write_gatt_char(p.CMD_UUID, p.play([slot]), response=True)
        self._drain()

    async def delete(self, slots: list[int]) -> None:
        # Highest ids first, 10 at a time, in case the mask renumbers after deleting.
        slot_cache.forget(self.address, slots)
        ordered = sorted(slots, reverse=True)
        for i in range(0, len(ordered), 10):
            self._drain()
            await self.send(p.dele(ordered[i : i + 10]))
            try:
                await self.expect("DELEOK", timeout=5)
            except TimeoutError:
                log.warning("no DELEOK (continuing)")

    async def reset(self) -> None:
        """Delete every DIY slot. CHEC can't tell us how many are used, so clear them all."""
        await self.delete(list(range(1, p.MAX_SLOTS + 1)))

    async def upload(self, data: bytes, slot: int, flag: int = p.FLAG_IMAGE) -> None:
        """Upload raw RGB bytes to a DIY slot: DATS -> chunks -> DATCP."""
        self._drain()
        await self.send(p.dats(len(data), slot, flag))
        await self.expect("DAT", timeout=5)  # DATSOK / DATOK depending on firmware
        packets = p.upload_packets(data)
        for i, pkt in enumerate(packets):
            await self.client.write_gatt_char(p.UPLOAD_UUID, pkt, response=False)
            print(f"\r  slot {slot}: {i + 1}/{len(packets)} packets", end="", flush=True)
            if self.paced:
                await asyncio.sleep(0.03)
                continue
            try:
                await self.expect("REOK", timeout=2)
            except TimeoutError:
                # Some firmware doesn't ack chunks; fall back to a fixed pace rather than resending,
                # since a resend could duplicate data on the mask.
                log.warning("no REOK for chunk %d; switching to paced upload", i)
                self.paced = True
        print()
        await self.send(p.datcp())
        await self.expect("DATCP", timeout=5)
        slot_cache.record(self.address, slot, data)
