"""animate: skip already-uploaded frames, then switch slots on a timer (fake mask, no BLE)."""

import asyncio
from types import SimpleNamespace

from PIL import Image

from mask import cli, config, slots


class FakeMask:
    def __init__(self, address):
        self.address = address
        self.uploads, self.shown, self.played = [], [], []

    async def upload(self, data, slot):
        self.uploads.append(slot)
        slots.record(self.address, slot, data)

    async def show(self, slot):
        self.shown.append(slot)

    async def play(self, s):
        self.played.append(s)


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


def test_slot_cache_forget(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    slots.record("X", 3, b"abc")
    assert slots.has("X", 3, b"abc") and not slots.has("X", 3, b"abd")
    slots.forget("X", [3])
    assert not slots.has("X", 3, b"abc")
