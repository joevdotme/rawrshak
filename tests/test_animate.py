"""animate: skip already-uploaded frames, then switch slots on a timer (fake mask, no BLE)."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from PIL import Image

from mask import cli, config, slots
from mask.protocol import MAX_SLOTS


class FakeMask:
    def __init__(self, address):
        self.address = address
        self.uploads, self.shown, self.played, self.deleted = [], [], [], []

    async def upload(self, data, slot):
        self.uploads.append(slot)
        slots.record(self.address, slot, data)

    async def show(self, slot):
        self.shown.append(slot)

    async def play(self, s):
        self.played.append(s)

    async def delete(self, s):
        self.deleted.append(list(s))


def test_animate_caches_uploads(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "next_free_slot", lambda: 2)
    cfg = config.Config(address="AA:BB", width=8, height=10, order="col")
    gif = tmp_path / "a.gif"
    frames = [Image.new("RGB", (8, 10), (i * 40, 0, 0)) for i in range(4)]
    frames[0].save(gif, save_all=True, append_images=frames[1:])

    mask = FakeMask("AA:BB")

    async def with_mask(_cfg, fn):
        return await fn(mask)

    monkeypatch.setattr(cli, "_with_mask", with_mask)
    args = SimpleNamespace(image=str(gif), fps=200, seconds=0.1, slot=0, max_frames=20, reupload=False, light=None)

    asyncio.run(cli.cmd_animate(args, cfg))
    assert mask.uploads == [2, 3, 4, 5]
    assert mask.shown[:5] == [2, 3, 4, 5, 2]
    assert mask.played == [[2, 3, 4, 5]]  # back to the normal loop at the end

    mask.uploads.clear()
    asyncio.run(cli.cmd_animate(args, cfg))
    assert mask.uploads == []  # second run skips everything

    args.reupload = True
    asyncio.run(cli.cmd_animate(args, cfg))
    assert mask.uploads == [2, 3, 4, 5]


def test_spread_covers_whole_loop():
    s = list(range(2, 21))  # 19 frames
    out = cli.spread(s)
    assert len(out) == 10 and out[0] == 2 and out[-1] >= 18
    assert out == sorted(set(out))
    assert cli.spread([2, 3, 4]) == [2, 3, 4]


def _gif(path, n):
    frames = [Image.new("RGB", (8, 10), (i * 20, 0, 0)) for i in range(n)]
    frames[0].save(path, save_all=True, append_images=frames[1:])
    return path


def _use_mask(monkeypatch, mask):
    async def with_mask(_cfg, fn):
        return await fn(mask)

    monkeypatch.setattr(cli, "_with_mask", with_mask)


def test_next_free_slot_follows_highest_not_count(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "BACKUPS", tmp_path)
    assert cli.next_free_slot() == 1

    b = tmp_path / "20261201-120000"
    b.mkdir()
    (b / "manifest.json").write_text(json.dumps({"images": [{"slot": 1}, {"slot": 2}, {"slot": 5}]}))
    assert cli.next_free_slot() == 6  # not len(images)+1 == 4, which would overwrite slot 5

    (b / "manifest.json").write_text(json.dumps({"images": []}))
    assert cli.next_free_slot() == 1


def test_animate_full_or_past_end_exits(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    cfg = config.Config(address="AA:BB", width=8, height=10, order="col")
    gif = _gif(tmp_path / "a.gif", 4)
    args = SimpleNamespace(image=str(gif), fps=200, seconds=0.01, slot=0, max_frames=20, reupload=False, light=None)

    monkeypatch.setattr(cli, "next_free_slot", lambda: MAX_SLOTS + 1)
    with pytest.raises(SystemExit) as full:
        asyncio.run(cli.cmd_animate(args, cfg))
    assert "1-20" in str(full.value)

    args.slot = MAX_SLOTS + 5
    with pytest.raises(SystemExit):
        asyncio.run(cli.cmd_animate(args, cfg))


def test_upload_stays_within_slots_and_skips_gaps(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "BACKUPS", tmp_path / "backups")
    b = tmp_path / "backups" / "20261201-120000"
    b.mkdir(parents=True)
    (b / "manifest.json").write_text(json.dumps({"images": [{"slot": 1}, {"slot": 2}, {"slot": 5}]}))
    cfg = config.Config(address="AA:BB", width=8, height=10, order="col")
    mask = FakeMask("AA:BB")
    _use_mask(monkeypatch, mask)

    args = SimpleNamespace(image=str(_gif(tmp_path / "gap.gif", 2)), slot=0, max_frames=10, reupload=False)
    asyncio.run(cli.cmd_upload(args, cfg))
    assert mask.uploads == [6, 7]  # slot 5 stays as it was backed up

    mask.uploads.clear()
    monkeypatch.setattr(cli, "next_free_slot", lambda: 18)
    args.image = str(_gif(tmp_path / "tail.gif", 10))
    asyncio.run(cli.cmd_upload(args, cfg))
    assert mask.uploads == [18, 19, 20]
    assert mask.played[-1] == [18, 19, 20]

    args.slot = MAX_SLOTS + 1
    with pytest.raises(SystemExit):
        asyncio.run(cli.cmd_upload(args, cfg))


def test_calibrate_rejects_slot_past_end(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "BACKUPS", tmp_path)
    b = tmp_path / "20261201-120000"
    b.mkdir()
    # Gaps: three images, but the highest id is the last real slot, so the next id is 21.
    (b / "manifest.json").write_text(json.dumps({"images": [{"slot": 1}, {"slot": 2}, {"slot": 20}]}))
    cfg = config.Config(address="AA:BB", width=8, height=10, order="col")
    mask = FakeMask("AA:BB")
    _use_mask(monkeypatch, mask)
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: "")

    with pytest.raises(SystemExit) as full:
        asyncio.run(cli.cmd_calibrate(SimpleNamespace(), cfg))
    assert "1-20" in str(full.value)
    assert mask.uploads == []


def test_calibrate_uses_slot_after_highest_backup(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "BACKUPS", tmp_path)
    b = tmp_path / "20261201-120000"
    b.mkdir()
    (b / "manifest.json").write_text(json.dumps({"images": [{"slot": 1}, {"slot": 2}, {"slot": 5}]}))
    cfg = config.Config(address="AA:BB", width=8, height=10, order="col")
    mask = FakeMask("AA:BB")
    _use_mask(monkeypatch, mask)
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: "")

    asyncio.run(cli.cmd_calibrate(SimpleNamespace(), cfg))
    assert mask.uploads == [6]
    assert mask.played == [[6]]
    assert mask.deleted == [[6]]


def test_slot_cache_forget(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    slots.record("X", 3, b"abc")
    assert slots.has("X", 3, b"abc") and not slots.has("X", 3, b"abd")
    slots.forget("X", [3])
    assert not slots.has("X", 3, b"abc")
