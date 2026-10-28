from mask import protocol as p


def test_encrypt_roundtrip():
    block = p.build("LIGHT", b"\x64")
    assert p.decrypt(p.encrypt(block)) == block


def test_build_layout():
    assert p.build("CHEC") == b"\x04CHEC" + b"\x00" * 11
    assert p.build("IMAG", b"\x05")[:6] == b"\x05IMAG\x05"


def test_bishopfox_dats_plaintext():
    # Plaintext used by BishopFox/shining-mask for its fox upload.
    plain = b"\x09\x44\x41\x54\x53\x1f\x44\x00\x01\x01\x00\x00\x00\x00\x00\x00"
    assert p.build("DATS", bytes.fromhex("1f44000101")) == plain
    msg = p.parse(plain)
    assert msg.name == "DATS"
    assert p.parse_dats(msg) == (0x1F44, 1, p.FLAG_IMAGE)
    assert p.decode(p.dats(0x1F44, 1)).raw == plain


def test_bishopfox_datcp_plaintext():
    plain = b"\x09\x44\x41\x54\x43\x50\xff\xf9\xc5\x07\x00\x00\x00\x00\x00\x00"
    assert p.decode(p.datcp(0xFFF9C507)).raw == plain


def test_response_names_prefer_longest():
    assert p.parse(p.build("DATCPOK", b"\x12\x34")).name == "DATCPOK"
    assert p.parse(p.build("REOKOK", b"\x00\x01\x01")).name == "REOKOK"


def test_parse_rejects_noise():
    assert p.parse(bytes(range(16))) is None


def test_upload_packets():
    data = bytes(range(256)) * 2  # 512 bytes -> 5 full packets + 22 bytes
    pkts = p.upload_packets(data)
    assert len(pkts) == 6
    assert all(len(x) == 100 for x in pkts)
    assert pkts[0][:2] == b"\x63\x00"  # 98 data bytes + counter
    assert pkts[5][:2] == bytes([22 + 1, 5])
    assert b"".join(p.packet_payload(x)[1] for x in pkts) == data


def test_play_dele_limits():
    assert p.decode(p.play([1, 2, 3])).args == b"\x03\x01\x02\x03"
    assert p.decode(p.dele([4])).args == b"\x01\x04"
