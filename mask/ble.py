"""bleak-based client for Shining Mask devices. Runs on Windows (WSL2 has no Bluetooth)."""

from __future__ import annotations

import asyncio
import logging

from bleak import BleakClient, BleakScanner
from bleak.exc import BleakDeviceNotFoundError, BleakError
from bleak.backends.device import BLEDevice

from . import protocol as p
from . import slots as slot_cache

log = logging.getLogger(__name__)


async def scan(timeout: float = 8.0) -> list[BLEDevice]:
    devices = await BleakScanner.discover(timeout=timeout)
    return [d for d in devices if (d.name or "").startswith(p.DEVICE_NAME_PREFIX)]


NOT_FOUND_HELP = """Can't find the mask ({address}). Check that:
  - the mask is switched on (and charged)
  - it's within a few metres of this PC
  - the phone app isn't connected to it (the mask only takes one connection;
    close the app or turn off the phone's Bluetooth)
Then try again. If the mask's address changed, run: make scan"""


class MaskNotFound(Exception):
    pass


class UploadFailed(Exception):
    pass


async def connect_client(address: str, scan_timeout: float = 10.0) -> BleakClient:
    """Connect by address; if Windows doesn't know the device right now, scan for it once."""
    try:
        client = BleakClient(address)
        await client.connect()
        return client
    except BleakDeviceNotFoundError:
        pass
    print(f"Mask not seen yet, scanning for up to {scan_timeout:.0f}s...", flush=True)
    device = await BleakScanner.find_device_by_address(address, timeout=scan_timeout)
    if device is None:
        raise MaskNotFound(NOT_FOUND_HELP.format(address=address))
    client = BleakClient(device)
    try:
        await client.connect()
    except (BleakError, TimeoutError, OSError) as e:
        raise MaskNotFound(f"Found the mask but couldn't connect: {e}\n\n" + NOT_FOUND_HELP.format(address=address)) from None
    return client


class Mask:
    def __init__(self, address: str):
        self.address = address
        self.client: BleakClient | None = None
        self.responses: asyncio.Queue[p.Message] = asyncio.Queue()

    async def __aenter__(self) -> "Mask":
        self.client = await connect_client(self.address)
        await self.client.start_notify(p.NOTIFY_UUID, self._on_notify)
        return self

    async def __aexit__(self, *exc) -> None:
        try:
            await self.client.stop_notify(p.NOTIFY_UUID)
        except Exception:
            pass
        finally:
            await self.client.disconnect()

    async def reconnect(self) -> None:
        """Drop and re-open the connection. Resets a mask stuck mid-upload."""
        try:
            await self.client.disconnect()
        except Exception:
            pass
        await asyncio.sleep(1.0)
        self._drain()
        self.client = await connect_client(self.address)
        await self.client.start_notify(p.NOTIFY_UUID, self._on_notify)

    def _on_notify(self, _char, data: bytearray) -> None:
        msg = p.decode(bytes(data)) if len(data) == 16 else None
        log.debug("<- %s", msg or bytes(data).hex(" "))
        if msg:
            self.responses.put_nowait(msg)

    def _drain(self) -> None:
        while not self.responses.empty():
            self.responses.get_nowait()

    async def expect(self, prefix: str, timeout: float = 5.0, match=None) -> p.Message:
        """Wait for a response whose name starts with prefix (and passes match), skipping others."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise TimeoutError(f"no {prefix} from mask")
            msg = await asyncio.wait_for(self.responses.get(), remaining)
            if msg.name.startswith(prefix) and (match is None or match(msg)):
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

    async def upload(self, data: bytes, slot: int, flag: int = p.FLAG_IMAGE, attempts: int = 3) -> None:
        """Upload raw RGB bytes to a DIY slot, restarting the whole frame if any chunk isn't acked.

        A lost chunk shifts every pixel after it (torn, miscoloured columns), and there's no way to
        resend one chunk, so the safe fix is to start the slot over with a fresh DATS."""
        slot_cache.forget(self.address, [slot])  # until this succeeds, the slot's contents are unknown
        for attempt in range(1, attempts + 1):
            try:
                await self._upload_once(data, slot, flag)
                slot_cache.record(self.address, slot, data)
                return
            except (TimeoutError, BleakError) as e:
                print()
                if attempt == attempts:
                    raise UploadFailed(f"upload to slot {slot} failed {attempts} times ({e})") from None
                log.warning("slot %d: %s; reconnecting and retrying the frame (%d/%d)", slot, e, attempt + 1, attempts)
                await self.reconnect()

    async def _upload_once(self, data: bytes, slot: int, flag: int) -> None:
        self._drain()
        await self.send(p.dats(len(data), slot, flag))
        try:
            await self.expect("DAT", timeout=5)  # DATSOK / DATOK depending on firmware
        except TimeoutError:
            raise TimeoutError(f"mask didn't accept an upload to slot {slot} (no DATSOK)") from None
        packets = p.upload_packets(data)
        for i, pkt in enumerate(packets):
            await self.client.write_gatt_char(p.UPLOAD_UUID, pkt, response=False)
            print(f"\r  slot {slot}: {i + 1}/{len(packets)} packets", end="", flush=True)
            try:
                # The ack's last byte is the packet number + 2; matching it stops a late ack
                # for an earlier packet from being counted for this one.
                await self.expect("REOK", timeout=5, match=lambda m, n=(i + 2) & 0xFF: m.raw[15] == n)
            except TimeoutError:
                raise TimeoutError(f"no ack for chunk {i + 1}/{len(packets)}") from None
        print()
        await self.send(p.datcp())
        await self.expect("DATCP", timeout=5)
