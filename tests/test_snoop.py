"""Build a synthetic btsnoop log of an app upload and check we can rebuild the image."""

import json
import struct

from mask import config, snoop
from mask import protocol as p

CMD_H, NOTIFY_H, UPLOAD_H = 0x0010, 0x0012, 0x0015
ACL_MTU = 27  # small LE buffers force ACL fragmentation


def _acl_records(payload: bytes, sent: bool, conn: int = 0x0040) -> list[tuple[int, bytes]]:
    l2cap = struct.pack("<HH", len(payload), 0x0004) + payload
    out = []
    for i in range(0, len(l2cap), ACL_MTU):
        frag = l2cap[i : i + ACL_MTU]
        pb = 0x0 if i == 0 else 0x1
        hdr = struct.pack("<HH", conn | (pb << 12), len(frag))
        out.append((0 if sent else 1, b"\x02" + hdr + frag))
    return out


def _att(op, handle, value):
    return bytes([op]) + struct.pack("<H", handle) + value


def _char_decl_rsp(entries):
    body = b""
    for decl, value_handle, uuid in entries:
        body += struct.pack("<HBH", decl, 0x0C, value_handle) + bytes.fromhex(uuid.replace("-", ""))[::-1]
    return bytes([snoop.ATT_READ_BY_TYPE_RSP, 21]) + body


def write_log(path, pdus):
    buf = b"btsnoop\x00" + struct.pack(">II", 1, snoop.DLT_H4)
    ts = 0x00E03AB44A676000
    for sent, payload in pdus:
        for flags, data in _acl_records(payload, sent):
            ts += 1000
            buf += struct.pack(">IIIIq", len(data), len(data), flags, 0, ts) + data
    path.write_bytes(buf)


def _upload_session(image: bytes, slot: int, with_decl: bool):
    pdus = []
    if with_decl:
        pdus.append((False, _char_decl_rsp([
            (CMD_H - 1, CMD_H, p.CMD_UUID),
            (UPLOAD_H - 1, UPLOAD_H, p.UPLOAD_UUID),
        ])))
    pdus.append((True, _att(snoop.ATT_WRITE_REQ, CMD_H, p.chec())))
    pdus.append((False, _att(snoop.ATT_NOTIFY, NOTIFY_H, p.cmd("CHEC", b"\x00"))))
    pdus.append((True, _att(snoop.ATT_WRITE_REQ, CMD_H, p.dats(len(image), slot))))
    pdus.append((False, _att(snoop.ATT_NOTIFY, NOTIFY_H, p.cmd("DATSOK", struct.pack(">HB", slot, 1)))))
    for i, pkt in enumerate(p.upload_packets(image)):
        pdus.append((True, _att(snoop.ATT_WRITE_CMD, UPLOAD_H, pkt)))
        pdus.append((False, _att(snoop.ATT_NOTIFY, NOTIFY_H, p.cmd("REOKOK", bytes([0, slot, 1, i + 2])))))
    pdus.append((True, _att(snoop.ATT_WRITE_REQ, CMD_H, p.datcp(1730000000))))
    pdus.append((False, _att(snoop.ATT_NOTIFY, NOTIFY_H, p.cmd("DATCPOK", b"\x67\x1d"))))
    return pdus


def test_reassemble_with_and_without_gatt_map(tmp_path):
    image = bytes((i * 7) % 256 for i in range(12 * 10 * 3))  # 12x10 RGB
    for with_decl in (True, False):
        log = tmp_path / f"snoop-{with_decl}.log"
        write_log(log, _upload_session(image, 2, with_decl))
        images = snoop.decode(log, verbose=False)
        assert len(images) == 1
        got = images[0]
        assert (got.slot, got.size, got.flag, got.complete) == (2, len(image), p.FLAG_IMAGE, True)
        assert bytes(got.data) == image


def test_write_backup(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "mask.toml")
    config.save(config.Config(width=12, height=10))
    a = bytes([255, 0, 0]) * 120
    b = bytes([0, 0, 255]) * 120
    log = tmp_path / "snoop.log"
    write_log(log, _upload_session(a, 1, False) + _upload_session(b, 2, False) + _upload_session(a, 2, False))
    out = tmp_path / "backup"
    snoop.write_backup(snoop.decode(log, verbose=False), out)
    manifest = json.loads((out / "manifest.json").read_text())
    assert [e["slot"] for e in manifest["images"]] == [1, 2]
    assert (out / "slot-02.rgb").read_bytes() == a  # last upload to a slot wins
    assert (out / "slot-01.png").exists()


def test_candidate_sizes():
    from mask.image import candidate_sizes

    assert (46, 58) in candidate_sizes(0x1F44)
