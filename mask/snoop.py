"""Decode an Android Bluetooth HCI snoop log (btsnoop_hci.log) of the Shining Mask app.

Prints a decrypted command timeline and reassembles any DIY images the app uploaded,
which is how we back up images (the mask has no command to read them back).

    python -m mask.snoop captures/<ts>/btsnoop_hci.log [--out backups/<ts>]
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterator

from . import config
from . import image as mimg
from . import protocol as p

# ATT opcodes we care about
ATT_READ_BY_TYPE_RSP = 0x09
ATT_WRITE_REQ = 0x12
ATT_WRITE_CMD = 0x52
ATT_NOTIFY = 0x1B
ATT_INDICATE = 0x1D

DLT_H4 = 1002  # each packet starts with an H4 type byte
DLT_HCI = 1001  # no type byte; flags tell command/event vs data


@dataclass
class AttPdu:
    ts: float  # seconds since first packet
    sent: bool  # True = phone -> mask
    opcode: int
    handle: int
    value: bytes


@dataclass
class Image:
    slot: int
    size: int
    flag: int
    data: bytearray = field(default_factory=bytearray)
    complete: bool = False


def read_records(path: Path) -> Iterator[tuple[int, int, bytes]]:
    """Yield (flags, timestamp_us, payload) from a btsnoop file."""
    buf = path.read_bytes()
    if buf[:8] != b"btsnoop\x00":
        raise ValueError(f"{path} is not a btsnoop file")
    _version, dlt = struct.unpack(">II", buf[8:16])
    off = 16
    while off + 24 <= len(buf):
        _orig, incl, flags, _drops, ts = struct.unpack(">IIIIq", buf[off : off + 24])
        off += 24
        data = buf[off : off + incl]
        off += incl
        if dlt == DLT_H4:
            if not data or data[0] != 0x02:  # ACL only
                continue
            data = data[1:]
        elif dlt == DLT_HCI:
            if flags & 0x02:  # command/event
                continue
        else:
            raise ValueError(f"unsupported btsnoop datalink {dlt}")
        yield flags, ts, data


def l2cap_frames(path: Path) -> Iterator[tuple[float, bool, int, bytes]]:
    """Reassemble ACL fragments into L2CAP frames: (ts, sent, cid, payload)."""
    pending: dict[tuple[int, bool], tuple[int, bytearray, int]] = {}
    t0 = None
    for flags, ts, acl in read_records(path):
        if len(acl) < 4:
            continue
        t0 = ts if t0 is None else t0
        sent = not (flags & 0x01)
        hdr, _length = struct.unpack("<HH", acl[:4])
        handle, pb = hdr & 0x0FFF, (hdr >> 12) & 0x3
        frag = acl[4:]
        key = (handle, sent)
        if pb == 0x01:  # continuation
            if key not in pending:
                continue
            total, data, start = pending[key]
            data += frag
        else:  # start of a new L2CAP frame
            if len(frag) < 4:
                continue
            total = struct.unpack("<H", frag[:2])[0] + 4
            data, start = bytearray(frag), ts
        if len(data) >= total:
            pending.pop(key, None)
            cid = struct.unpack("<H", data[2:4])[0]
            yield (start - t0) / 1e6, sent, cid, bytes(data[4:total])
        else:
            pending[key] = (total, data, start)


def att_pdus(path: Path) -> Iterator[AttPdu]:
    for ts, sent, cid, payload in l2cap_frames(path):
        if cid != 0x0004 or not payload:
            continue
        op = payload[0]
        if op in (ATT_WRITE_REQ, ATT_WRITE_CMD, ATT_NOTIFY, ATT_INDICATE) and len(payload) >= 3:
            handle = struct.unpack("<H", payload[1:3])[0]
            yield AttPdu(ts, sent, op, handle, payload[3:])
        elif op == ATT_READ_BY_TYPE_RSP:
            yield AttPdu(ts, sent, op, 0, payload[1:])


def _uuid_map(rsp: bytes) -> dict[int, str]:
    """Characteristic declarations from a Read By Type response -> {value_handle: uuid}."""
    out = {}
    if not rsp:
        return out
    each, body = rsp[0], rsp[1:]
    if each != 21:  # only 128-bit UUID declarations matter here
        return out
    for i in range(0, len(body) - each + 1, each):
        e = body[i : i + each]
        value_handle = struct.unpack("<H", e[3:5])[0]
        u = e[5:21][::-1].hex()
        out[value_handle] = f"{u[:8]}-{u[8:12]}-{u[12:16]}-{u[16:20]}-{u[20:]}"
    return out


def decode(path: Path, verbose: bool = True) -> list[Image]:
    handles: dict[int, str] = {}
    images: list[Image] = []
    current: Image | None = None
    chunks_seen = 0

    def show(ts, sent, text):
        if verbose:
            print(f"{ts:9.3f}  {'phone->mask' if sent else 'mask->phone'}  {text}")

    for pdu in att_pdus(path):
        if pdu.opcode == ATT_READ_BY_TYPE_RSP:
            handles.update(_uuid_map(pdu.value))
            continue
        uuid = handles.get(pdu.handle, "")
        is_upload = uuid == p.UPLOAD_UUID or (not uuid and pdu.sent and len(pdu.value) == p.PACKET_SIZE)

        if pdu.sent and is_upload:
            counter, data = p.packet_payload(pdu.value)
            chunks_seen += 1
            if current and not current.complete:
                current.data += data
            continue

        msg = p.decode(pdu.value) if len(pdu.value) == 16 else None
        if not msg:
            if verbose and uuid != p.AUDIO_UUID:
                show(pdu.ts, pdu.sent, f"[handle 0x{pdu.handle:04x}] {pdu.value.hex(' ')}")
            continue

        if msg.name.startswith("REOK"):
            continue  # one per chunk, too noisy
        show(pdu.ts, pdu.sent, str(msg))

        if pdu.sent and msg.name == "DATS":
            size, slot, flag = p.parse_dats(msg)
            current = Image(slot, size, flag)
            images.append(current)
            show(pdu.ts, pdu.sent, f"  -> upload start: slot={slot} size={size} bytes "
                                   f"({'image' if flag == p.FLAG_IMAGE else 'text bitmap'})")
        elif pdu.sent and msg.name == "DATCP" and current:
            current.complete = len(current.data) >= current.size
            del current.data[current.size :]
            show(pdu.ts, pdu.sent, f"  -> upload end: slot={current.slot} got {len(current.data)}/"
                                   f"{current.size} bytes{'' if current.complete else ' (INCOMPLETE)'}")
            current = None

    if verbose:
        print(f"\n{chunks_seen} upload packets seen; handles mapped: {len(handles)}")
    return images


def summarize(images: list[Image]) -> None:
    pics = [i for i in images if i.flag == p.FLAG_IMAGE]
    if not pics:
        print("No DIY image uploads found. Did you send an image from the app while snoop logging was on?")
        return
    sizes = Counter(i.size for i in pics)
    print(f"DIY image uploads: {len(pics)} ({sum(i.complete for i in pics)} complete)")
    for size, n in sizes.items():
        cands = ", ".join(f"{w}x{h}" for w, h in mimg.candidate_sizes(size)[:6]) or "none"
        print(f"  {n} upload(s) of {size} bytes = {size // 3} px -> candidate WxH: {cands}")


def write_backup(images: list[Image], out: Path) -> dict:
    """Write slot-NN.rgb (+ .png if size known) and manifest.json. Last upload per slot wins."""
    cfg = config.load()
    by_slot: dict[int, Image] = {}
    for img in images:
        if img.flag == p.FLAG_IMAGE and img.complete:
            by_slot[img.slot] = img
    out.mkdir(parents=True, exist_ok=True)
    entries = []
    for slot in sorted(by_slot):
        img = by_slot[slot]
        name = f"slot-{slot:02d}"
        (out / f"{name}.rgb").write_bytes(img.data)
        entry = {"slot": slot, "file": f"{name}.rgb", "size": img.size}
        if cfg.size_known and img.size == cfg.width * cfg.height * 3:
            mimg.from_raw(bytes(img.data), cfg).save(out / f"{name}.png")
            entry["png"] = f"{name}.png"
        entries.append(entry)
    manifest = {
        "created": datetime.now().isoformat(timespec="seconds"),
        "width": cfg.width,
        "height": cfg.height,
        "images": entries,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"Wrote {len(entries)} image(s) to {out}")
    return manifest


def main(argv=None):
    ap = argparse.ArgumentParser(prog="mask.snoop")
    ap.add_argument("log", type=Path)
    ap.add_argument("--out", type=Path, help="write reassembled images + manifest here")
    ap.add_argument("-q", "--quiet", action="store_true", help="skip the timeline")
    args = ap.parse_args(argv)
    images = decode(args.log, verbose=not args.quiet)
    print()
    summarize(images)
    if args.out:
        manifest = write_backup(images, args.out)
        if not manifest["images"]:
            sys.exit(1)


if __name__ == "__main__":
    main()
