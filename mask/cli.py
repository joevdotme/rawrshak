"""Command line for talking to the mask over BLE.  Run via `make <target>` or
`scripts/win.sh run python -m mask <command>` (BLE needs Windows under WSL2)."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import time
from pathlib import Path

from . import config
from . import image as mimg
from . import protocol as p
from . import slots as slot_cache
from .protocol import MAX_SLOTS

BACKUPS = config.ROOT / "backups"


def latest_backup() -> Path | None:
    """Newest backups/<timestamp>/ dir. Avoids the backups/latest symlink, which Windows
    Python can't always follow over \\wsl.localhost."""
    dirs = sorted(d for d in BACKUPS.glob("2*") if (d / "manifest.json").exists())
    return dirs[-1] if dirs else None


def next_free_slot() -> int:
    """First slot after the highest one in the latest backup (CHEC can't count them).

    A live backup can leave gaps, so the number of images is not the next free id.
    """
    b = latest_backup()
    if not b:
        return 1
    images = json.loads((b / "manifest.json").read_text())["images"]
    return max((e["slot"] for e in images), default=0) + 1


def _frames_that_fit(start: int, wanted: int) -> int:
    """How many of `wanted` frames fit in DIY slots start..MAX_SLOTS."""
    room = MAX_SLOTS - start + 1
    if room < 1:
        sys.exit(
            f"No free DIY slot at {start} (the mask has slots 1-{MAX_SLOTS}).\n"
            "Pass --slot to overwrite an existing image, or delete some first."
        )
    return min(wanted, room)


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
    start = args.slot or next_free_slot()
    frames = mimg.load_frames(Path(args.image), cfg, max_frames=_frames_that_fit(start, args.max_frames))

    async def go(m):
        slots = list(range(start, start + len(frames)))
        todo = [(s, d) for s, d in zip(slots, frames) if args.reupload or not slot_cache.has(m.address, s, d)]
        if len(todo) < len(frames):
            print(f"{len(frames) - len(todo)} of {len(frames)} frame(s) already on the mask; skipping those")
        if todo:
            print(f"Uploading {len(todo)} frame(s) from {args.image} to slot(s) {[s for s, _ in todo]}")
        for slot, data in todo:
            await m.upload(data, slot)
        await m.play(slots[:10])
        print(f"Playing slots {slots[0]}-{slots[min(len(slots), 10) - 1]}.")

    await _with_mask(cfg, go)


def spread(slots: list[int], n: int = 10) -> list[int]:
    """n slots spaced evenly through the whole loop (the mask's own PLAY takes at most 10),
    so the offline loop still covers the full cycle instead of the first 10 frames."""
    if len(slots) <= n:
        return list(slots)
    return [slots[round(i * len(slots) / n)] for i in range(n)]


async def cmd_animate(args, cfg):
    """Upload frames once (skipping slots that already match), then switch between them
    from here at a steady FPS. The mask's own DIY playback is slow; this isn't."""
    _need_size(cfg)
    start = args.slot or next_free_slot()
    frames = mimg.load_frames(Path(args.image), cfg, max_frames=_frames_that_fit(start, args.max_frames))
    slots = list(range(start, start + len(frames)))
    addr = _need_address(cfg)

    async def go(m):
        todo = [(s, d) for s, d in zip(slots, frames) if args.reupload or not slot_cache.has(addr, s, d)]
        if todo:
            print(f"Uploading {len(todo)} of {len(frames)} frame(s) to slots {slots[0]}-{slots[-1]}")
            for s, d in todo:
                await m.upload(d, s)
        else:
            print(f"All {len(frames)} frames already on the mask (slots {slots[0]}-{slots[-1]}); REUPLOAD=1 to force")

        if hasattr(m, "prefer_fast_link"):
            print(await m.prefer_fast_link())
        if args.light is not None:
            await m.light(args.light)
            print(f"Brightness set to {args.light}")
        interval = 1 / args.fps
        stop_at = time.monotonic() + args.seconds if args.seconds else None
        print(f"Playing {len(frames)} frames at {args.fps:g} fps. Ctrl+C to stop.")
        n, t_report, n_report = 0, time.monotonic(), 0
        next_t = time.monotonic()
        try:
            while stop_at is None or time.monotonic() < stop_at:
                await m.show(slots[n % len(slots)])
                n += 1
                next_t += interval
                now = time.monotonic()
                if next_t > now:
                    await asyncio.sleep(next_t - now)
                else:
                    next_t = now  # running behind; don't try to catch up in a burst
                if now - t_report >= 5:
                    actual = (n - n_report) / (now - t_report)
                    note = "" if actual > args.fps * 0.9 else "  (mask/Bluetooth can't keep up; this is the ceiling)"
                    print(f"  {actual:.1f} fps{note}", flush=True)
                    t_report, n_report = now, n
        except (KeyboardInterrupt, asyncio.CancelledError):
            task = asyncio.current_task()
            if task:
                task.uncancel()  # let the cleanup below run after Ctrl+C
        # Leave the mask looping on its own (offline) instead of a frozen frame.
        offline = spread(slots)
        await m.play(offline)
        print(f"Stopped. Mask is now looping {len(offline)} of the frames on its own (slots {offline}).")

    try:
        await _with_mask(cfg, go)
    except KeyboardInterrupt:
        pass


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
    slot = next_free_slot()
    if slot > MAX_SLOTS:
        sys.exit(
            f"No free DIY slot at {slot} (the mask has slots 1-{MAX_SLOTS}).\n"
            "Delete some images first."
        )
    data = mimg.to_raw(mimg.test_pattern(cfg), cfg)

    async def go(m):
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
    s.add_argument("--reupload", action="store_true", help="upload every frame even if it's already on the mask")
    s = sub.add_parser("animate", help="upload frames once, then switch them from here at FPS")
    s.add_argument("image")
    s.add_argument("--fps", type=float, default=10)
    s.add_argument("--light", type=int, help="set brightness first (0-255; over ~128 flickers)")
    s.add_argument("--seconds", type=float, default=0, help="stop after this long (0 = until Ctrl+C)")
    s.add_argument("--slot", type=int, default=0, help="first slot (default: after backed-up images)")
    s.add_argument("--max-frames", type=int, default=MAX_SLOTS)
    s.add_argument("--reupload", action="store_true", help="ignore mask-state.json and upload every frame")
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
        from bleak.exc import BleakError

        from .ble import MaskNotFound, UploadFailed

        try:
            asyncio.run(fn(args, cfg))
        except KeyboardInterrupt:
            sys.exit(130)
        except MaskNotFound as e:
            sys.exit(str(e))
        except UploadFailed as e:
            sys.exit(f"\n{e}.\nFrames that finished are kept. Run the same command again to carry on from here\n"
                     "(move the mask closer to the PC if this keeps happening).")
        except BleakError as e:
            sys.exit(f"Lost the Bluetooth connection to the mask: {e}\n"
                     "Is it still on and in range? Run the command again to reconnect.")
    else:
        fn(args, cfg)


if __name__ == "__main__":
    main()
