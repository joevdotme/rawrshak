"""Command line for talking to the mask over BLE.  Run via `make <target>` or
`scripts/win.sh run python -m mask <command>` (BLE needs Windows under WSL2)."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

from . import config
from . import image as mimg
from . import protocol as p
from .protocol import MAX_SLOTS

BACKUPS = config.ROOT / "backups"


def latest_backup() -> Path | None:
    """Newest backups/<timestamp>/ dir. Avoids the backups/latest symlink, which Windows
    Python can't always follow over \\wsl.localhost."""
    dirs = sorted(d for d in BACKUPS.glob("2*") if (d / "manifest.json").exists())
    return dirs[-1] if dirs else None


def next_free_slot() -> int:
    """First slot after the images in the latest backup (CHEC can't count them)."""
    b = latest_backup()
    n = len(json.loads((b / "manifest.json").read_text())["images"]) if b else 0
    return n + 1


def _need_address(cfg: config.Config) -> str:
    if not cfg.address:
        sys.exit("No mask address in mask.toml. Run `make scan` first.")
    return cfg.address


def _need_size(cfg: config.Config) -> None:
    if not cfg.size_known:
        sys.exit(
            "Mask display size is unknown. Run `make snoop-decode` to find the pixel count, then\n"
            "`make size W=<width> H=<height>` and `make calibrate`."
        )


async def cmd_scan(args, cfg):
    from .ble import scan

    found = await scan(args.timeout)
    if not found:
        sys.exit("No MASK-* devices found. Is the mask on, and is the phone app disconnected?")
    for d in found:
        print(f"{d.address}  {d.name}")
    if len(found) == 1 or args.save:
        cfg.address = found[0].address
        config.save(cfg)
        print(f"Saved {cfg.address} to mask.toml")
    else:
        print("Multiple masks found; set address in mask.toml manually.")


async def _with_mask(cfg, fn):
    from .ble import Mask

    async with Mask(_need_address(cfg)) as m:
        return await fn(m)


async def cmd_check(args, cfg):
    n = await _with_mask(cfg, lambda m: m.check())
    print(f"Connected. CHEC reply: 0x{n:02x} (not a reliable DIY image count on this mask)")


async def cmd_light(args, cfg):
    await _with_mask(cfg, lambda m: m.light(args.level))


async def cmd_imag(args, cfg):
    await _with_mask(cfg, lambda m: m.imag(args.n))


async def cmd_anim(args, cfg):
    await _with_mask(cfg, lambda m: m.anim(args.n))


async def cmd_speed(args, cfg):
    await _with_mask(cfg, lambda m: m.send(p.cmd("SPEED", bytes([args.n & 0xFF]))))


async def cmd_play(args, cfg):
    await _with_mask(cfg, lambda m: m.play(args.slots))


async def cmd_delete(args, cfg):
    await _with_mask(cfg, lambda m: m.delete(args.slots))


async def cmd_reset(args, cfg):
    await _with_mask(cfg, lambda m: m.reset())
    print(f"Deleted DIY slots 1-{MAX_SLOTS}.")


async def cmd_upload(args, cfg):
    _need_size(cfg)
    frames = mimg.load_frames(Path(args.image), cfg, max_frames=args.max_frames)

    async def go(m):
        start = args.slot or next_free_slot()
        slots = list(range(start, start + len(frames)))
        print(f"Uploading {len(frames)} frame(s) from {args.image} to slot(s) {slots}")
        for slot, data in zip(slots, frames):
            await m.upload(data, slot)
        await m.play(slots[:10])

    await _with_mask(cfg, go)


async def cmd_restore(args, cfg):
    bdir = Path(args.backup)
    manifest = json.loads((bdir / "manifest.json").read_text())
    images = manifest["images"]
    if not images:
        sys.exit(f"{bdir} has no images; restore would only delete. Use `make reset` for that.")

    async def go(m):
        await m.reset()
        print(f"Cleared DIY slots; restoring {len(images)} image(s) from {bdir}")
        for i, entry in enumerate(images, start=1):
            await m.upload((bdir / entry["file"]).read_bytes(), i)
        await m.play(list(range(1, min(len(images), 10) + 1)))

    await _with_mask(cfg, go)


async def cmd_calibrate(args, cfg):
    _need_size(cfg)
    data = mimg.to_raw(mimg.test_pattern(cfg), cfg)

    async def go(m):
        slot = next_free_slot()
        print(f"Test pattern -> scratch slot {slot}")
        await m.upload(data, slot)
        await m.play([slot])
        print(
            "Expected: red top-left, green top-right, blue bottom-left, white bottom-right.\n"
            "If it's mirrored, set flip_x/flip_y in mask.toml; if it's scrambled, try order = \"col\"\n"
            "or a different width/height (see `make snoop-decode` candidates)."
        )
        input("Press Enter to delete the test pattern... ")
        await m.delete([slot])

    await _with_mask(cfg, go)


def cmd_size(args, cfg):
    cfg.width, cfg.height = args.width, args.height
    if args.order:
        cfg.order = args.order
    config.save(cfg)
    print(f"mask.toml: {cfg.width}x{cfg.height}, order={cfg.order}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="mask")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("scan")
    s.add_argument("--timeout", type=float, default=8.0)
    s.add_argument("--save", action="store_true", help="save the first mask even if several are found")
    sub.add_parser("check")
    s = sub.add_parser("light")
    s.add_argument("level", type=int)
    s = sub.add_parser("imag")
    s.add_argument("n", type=int)
    s = sub.add_parser("anim")
    s.add_argument("n", type=int)
    s = sub.add_parser("speed", help="experimental: SPEED command")
    s.add_argument("n", type=int)
    s = sub.add_parser("play")
    s.add_argument("slots", type=int, nargs="+")
    s = sub.add_parser("delete")
    s.add_argument("slots", type=int, nargs="+")
    sub.add_parser("reset")
    s = sub.add_parser("upload")
    s.add_argument("image")
    s.add_argument("--slot", type=int, default=0, help="first slot (default: after existing DIY images)")
    s.add_argument("--max-frames", type=int, default=10)
    s = sub.add_parser("restore")
    s.add_argument("backup")
    sub.add_parser("calibrate")
    s = sub.add_parser("size")
    s.add_argument("width", type=int)
    s.add_argument("height", type=int)
    s.add_argument("--order", choices=["row", "col"])

    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(message)s")
    cfg = config.load()
    fn = globals()[f"cmd_{args.cmd}"]
    if asyncio.iscoroutinefunction(fn):
        asyncio.run(fn(args, cfg))
    else:
        fn(args, cfg)


if __name__ == "__main__":
    main()
