"""Shining Mask BLE protocol: command encoding, upload packets, response parsing.

Sources (reverse-engineered by others, see README):
  - https://github.com/BrickCraftDream/Shining-Mask-stuff/blob/main/ble-protocol.md
  - https://github.com/BishopFox/shining-mask
  - https://github.com/GoneUp/mask-go
"""

from __future__ import annotations

import struct
import time
from dataclasses import dataclass

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

SERVICE_UUID = "0000fff0-0000-1000-8000-00805f9b34fb"
CMD_UUID = "d44bc439-abfd-45a2-b575-925416129600"  # write, AES encrypted, 16 bytes
NOTIFY_UUID = "d44bc439-abfd-45a2-b575-925416129601"  # notify, AES encrypted, 16 bytes
UPLOAD_UUID = "d44bc439-abfd-45a2-b575-92541612960a"  # write w/o response, plain, 100 bytes
AUDIO_UUID = "d44bc439-abfd-45a2-b575-92541612960b"  # audio visualizer (unused)

DEVICE_NAME_PREFIX = "MASK-"

# Fixed AES-128 key shared by every mask using the Shining Mask app (public, see sources).
KEY = bytes.fromhex("32672f7974ad43451d9c6c894a0e8764")

CHUNK_DATA = 98  # image bytes per upload packet
PACKET_SIZE = 100  # length byte + counter byte + 98 data bytes

MAX_SLOTS = 20  # advertised DIY capacity

FLAG_BITMAP = 0x00  # text bitmap upload
FLAG_IMAGE = 0x01  # DIY image upload


def _cipher() -> Cipher:
    return Cipher(algorithms.AES(KEY), modes.ECB())


def encrypt(block: bytes) -> bytes:
    if len(block) != 16:
        raise ValueError(f"block must be 16 bytes, got {len(block)}")
    enc = _cipher().encryptor()
    return enc.update(block) + enc.finalize()


def decrypt(block: bytes) -> bytes:
    if len(block) != 16:
        raise ValueError(f"block must be 16 bytes, got {len(block)}")
    dec = _cipher().decryptor()
    return dec.update(block) + dec.finalize()


def build(name: str, args: bytes = b"") -> bytes:
    """Plaintext command: <len><ASCII name><args>, zero-padded to 16 bytes."""
    body = name.encode("ascii") + args
    if len(body) > 15:
        raise ValueError(f"command too long: {name} + {len(args)} arg bytes")
    return (bytes([len(body)]) + body).ljust(16, b"\x00")


def cmd(name: str, args: bytes = b"") -> bytes:
    """Encrypted command, ready to write to CMD_UUID."""
    return encrypt(build(name, args))


# --- command helpers (all return encrypted 16-byte blocks) ---

def light(level: int) -> bytes:
    return cmd("LIGHT", bytes([level & 0xFF]))


def imag(n: int) -> bytes:
    return cmd("IMAG", bytes([n & 0xFF]))


def anim(n: int) -> bytes:
    return cmd("ANIM", bytes([n & 0xFF]))


def play(slots: list[int]) -> bytes:
    if not 1 <= len(slots) <= 10:
        raise ValueError("PLAY takes 1-10 slots")
    return cmd("PLAY", bytes([len(slots), *slots]))


def dele(slots: list[int]) -> bytes:
    if not 1 <= len(slots) <= 10:
        raise ValueError("DELE takes 1-10 slots")
    return cmd("DELE", bytes([len(slots), *slots]))


def chec() -> bytes:
    return cmd("CHEC")


def dats(size: int, slot: int, flag: int = FLAG_IMAGE) -> bytes:
    return cmd("DATS", struct.pack(">HHB", size, slot, flag))


def datcp(ts: int | None = None) -> bytes:
    ts = int(time.time()) if ts is None else ts
    return cmd("DATCP", struct.pack(">I", ts & 0xFFFFFFFF))


def upload_packets(data: bytes) -> list[bytes]:
    """Split image bytes into 100-byte upload packets: <n+1><counter><n data bytes><zero pad>."""
    packets = []
    for i, off in enumerate(range(0, len(data), CHUNK_DATA)):
        chunk = data[off : off + CHUNK_DATA]
        pkt = bytes([len(chunk) + 1, i & 0xFF]) + chunk
        packets.append(pkt.ljust(PACKET_SIZE, b"\x00"))
    return packets


def packet_payload(pkt: bytes) -> tuple[int, bytes]:
    """Inverse of upload_packets for a single packet: (counter, data)."""
    n = pkt[0] - 1
    return pkt[1], pkt[2 : 2 + n]


@dataclass
class Message:
    """A decrypted command or response."""

    name: str
    args: bytes
    raw: bytes

    def __str__(self) -> str:
        return f"{self.name} {self.args.hex(' ')}".strip()


# Longest names first so e.g. DATCPOK wins over DATCP.
KNOWN_NAMES = sorted(
    [
        "LIGHT", "IMAG", "ANIM", "PLAY", "DELE", "CHEC", "DATS", "DATCP", "MODE", "SPEED",
        "FC", "BC", "M", "TIME", "LOOA",
        "REOKOK", "REOK", "DATSOK", "DATOK", "DATCPOK", "PLAYOK", "DELEOK", "TIMEERR",
    ],
    key=len,
    reverse=True,
)


def parse(plain: bytes) -> Message | None:
    """Parse a decrypted 16-byte block. Returns None if it doesn't look like a command."""
    if len(plain) != 16 or not 1 <= plain[0] <= 15:
        return None
    body = plain[1 : 1 + plain[0]]
    for name in KNOWN_NAMES:
        if body.startswith(name.encode()):
            return Message(name, body[len(name) :], plain)
    # Unknown but ASCII-looking command name.
    head = bytes(b for b in body[:5] if 0x41 <= b <= 0x5A)
    if len(head) >= 2 and body.startswith(head):
        return Message(head.decode(), body[len(head) :], plain)
    return None


def decode(block: bytes) -> Message | None:
    """Decrypt + parse an encrypted 16-byte block."""
    if len(block) != 16:
        return None
    return parse(decrypt(block))


def parse_dats(msg: Message) -> tuple[int, int, int]:
    """(size, slot, flag) from a DATS message."""
    size, slot, flag = struct.unpack(">HHB", msg.args[:5])
    return size, slot, flag
