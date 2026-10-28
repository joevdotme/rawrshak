"""Convert between image files and the mask's raw RGB byte layout."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageOps, ImageSequence

from .config import Config


def _orient(img: Image.Image, cfg: Config) -> Image.Image:
    if cfg.flip_x:
        img = ImageOps.mirror(img)
    if cfg.flip_y:
        img = ImageOps.flip(img)
    return img


def fit(img: Image.Image, cfg: Config) -> Image.Image:
    """Letterbox an image onto a black canvas of the mask's size."""
    img = img.convert("RGB")
    img = ImageOps.contain(img, (cfg.width, cfg.height), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (cfg.width, cfg.height))
    canvas.paste(img, ((cfg.width - img.width) // 2, (cfg.height - img.height) // 2))
    return canvas


def to_raw(img: Image.Image, cfg: Config) -> bytes:
    """Fitted RGB image -> raw bytes in the mask's pixel order."""
    img = _orient(fit(img, cfg), cfg)
    if cfg.order == "col":
        img = img.transpose(Image.Transpose.TRANSPOSE)  # columns become rows
    return img.tobytes()


def from_raw(data: bytes, cfg: Config) -> Image.Image:
    """Raw mask bytes -> RGB image (inverse of to_raw, minus the letterboxing)."""
    w, h = (cfg.height, cfg.width) if cfg.order == "col" else (cfg.width, cfg.height)
    img = Image.frombytes("RGB", (w, h), data[: w * h * 3].ljust(w * h * 3, b"\x00"))
    if cfg.order == "col":
        img = img.transpose(Image.Transpose.TRANSPOSE)
    return _orient(img, cfg)


def load_frames(path: Path, cfg: Config, max_frames: int = 10) -> list[bytes]:
    """Load a still image or every frame of an animated GIF as raw mask bytes."""
    with Image.open(path) as img:
        frames = [f.copy() for f in ImageSequence.Iterator(img)]
    if len(frames) > max_frames:
        step = len(frames) / max_frames
        frames = [frames[int(i * step)] for i in range(max_frames)]
    return [to_raw(f, cfg) for f in frames]


def test_pattern(cfg: Config) -> Image.Image:
    """Corner markers so you can tell orientation at a glance.

    Top-left red, top-right green, bottom-left blue, bottom-right white, with a dim border.
    """
    w, h = cfg.width, cfg.height
    img = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, w - 1, h - 1], outline=(40, 40, 40))
    s = max(2, min(w, h) // 5)
    d.rectangle([0, 0, s, s], fill=(255, 0, 0))
    d.rectangle([w - 1 - s, 0, w - 1, s], fill=(0, 255, 0))
    d.rectangle([0, h - 1 - s, s, h - 1], fill=(0, 0, 255))
    d.rectangle([w - 1 - s, h - 1 - s, w - 1, h - 1], fill=(255, 255, 255))
    return img


def candidate_sizes(nbytes: int, lo: int = 8, hi: int = 128) -> list[tuple[int, int]]:
    """Plausible (width, height) pairs for a raw image of nbytes RGB bytes."""
    if nbytes % 3:
        return []
    px = nbytes // 3
    out = [(w, px // w) for w in range(lo, hi + 1) if px % w == 0 and lo <= px // w <= hi]
    # most square-ish first
    return sorted(out, key=lambda wh: abs(wh[0] - wh[1]))
