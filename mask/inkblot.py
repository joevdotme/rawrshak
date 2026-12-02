"""Generate a looping, mirror-symmetric Rorschach inkblot GIF sized for the mask.

    python -m mask.inkblot [--frames 10] [--morph 0.6] [--seed N] [--save NAME | --name NAME]

How it works: a random smooth noise field drifts in a circle through noise space,
pulled toward the centre with an oval falloff, thresholded into flat ink, and the
left half is mirrored onto the right.
"""

from __future__ import annotations

import argparse
import json
import math
import random
from pathlib import Path

from PIL import Image, ImageFilter

from . import config

FAVORITES = config.ROOT / "inkblots.json"  # saved seeds, committed so they're shareable
DEFAULTS = {"frames": 10, "morph": 0.6, "coverage": 0.32, "color": "ffffff", "invert": False}

# (grid columns, grid rows, weight): coarse blobs plus some finer edge wobble
OCTAVES = ((3, 6, 1.0), (6, 11, 0.45), (11, 20, 0.2))


def _noise(rng: random.Random, w: int, h: int) -> list[float]:
    """Smooth random field of w*h values: random grids upscaled with bicubic and summed."""
    total = [0.0] * (w * h)
    for gw, gh, weight in OCTAVES:
        grid = Image.new("F", (gw, gh))
        grid.putdata([rng.uniform(-1, 1) for _ in range(gw * gh)])
        up = grid.resize((w, h), Image.Resampling.BICUBIC)
        up = getattr(up, "get_flattened_data", up.getdata)()  # getdata is deprecated in newer Pillow
        total = [t + weight * v for t, v in zip(total, up)]
    return total


def _falloff(w: int, h: int, strength: float) -> list[float]:
    """Penalty that grows away from the mirror axis (right edge of the half) and the centre."""
    out = []
    for y in range(h):
        dy = (y - (h - 1) / 2) / (h / 2)
        for x in range(w):
            dx = (w - 1 - x) / w  # 0 at the mirror axis, 1 at the outer edge
            pen = strength * (dx * dx * 1.3 + dy * dy * 1.6) ** 0.5
            if dx * dx + dy * dy > 0.82:  # outside the mask's visible oval: never ink
                pen += 100
            out.append(pen)
    return out


def frames(
    width: int = 46,
    height: int = 58,
    n: int = 10,
    seed: int | None = None,
    morph: float = 0.6,
    coverage: float = 0.32,
    falloff: float = 1.5,
    ink: tuple[int, int, int] = (255, 255, 255),
    paper: tuple[int, int, int] = (0, 0, 0),
) -> list[Image.Image]:
    """n RGB frames that loop smoothly (frame n would equal frame 0).

    The shape is a base noise field plus a second field that circles around it:
    base + morph * (b*cos(t) + c*sin(t)). That moves the same amount every frame and
    never reverses, so the loop has no visible seam. morph sets how far the blot
    wanders: lower = subtler, smoother steps.
    """
    rng = random.Random(seed)
    half = (width + 1) // 2
    base, b, c = (_noise(rng, half, height) for _ in range(3))
    pull = _falloff(half, height, falloff)
    norm = 1 / math.sqrt(1 + morph * morph)  # keep blob contrast the same for any morph
    out = []
    for i in range(n):
        t = 2 * math.pi * i / n
        cb, sc = morph * math.cos(t), morph * math.sin(t)
        field = [(va + cb * vb + sc * vc) * norm - p for va, vb, vc, p in zip(base, b, c, pull)]
        # Threshold at a fixed share of ink so the blot doesn't swell or vanish between frames.
        cut = sorted(field)[int(len(field) * (1 - coverage))]
        mono = Image.new("L", (half, height))
        mono.putdata([255 if v > cut else 0 for v in field])
        # Drop specks (twice: one pass can leave a lone pixel that flickers on the mask), round edges.
        mono = mono.filter(ImageFilter.MedianFilter(3)).filter(ImageFilter.MedianFilter(3))
        left = Image.composite(Image.new("RGB", mono.size, ink), Image.new("RGB", mono.size, paper), mono)
        img = Image.new("RGB", (width, height), paper)
        img.paste(left, (0, 0))
        img.paste(left.transpose(Image.Transpose.FLIP_LEFT_RIGHT), (width - half, 0))
        out.append(img)
    return out


def save_gif(imgs: list[Image.Image], path: Path, ms: int = 250) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    imgs[0].save(path, save_all=True, append_images=imgs[1:], duration=ms, loop=0, disposal=2)


def save_preview(imgs: list[Image.Image], path: Path, scale: int = 5) -> None:
    """All frames side by side, enlarged, for a quick look."""
    w, h = imgs[0].width * scale, imgs[0].height * scale
    sheet = Image.new("RGB", (len(imgs) * (w + 4) - 4, h), (90, 90, 90))
    for i, img in enumerate(imgs):
        sheet.paste(img.resize((w, h), Image.Resampling.NEAREST), (i * (w + 4), 0))
    sheet.save(path)


def _rgb(s: str) -> tuple[int, int, int]:
    s = s.lstrip("#")
    return tuple(int(s[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def load_favorites(path: Path | None = None) -> dict:
    path = path or FAVORITES
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return {}


def save_favorite(name: str, params: dict, path: Path | None = None) -> None:
    path = path or FAVORITES
    favs = load_favorites(path)
    favs[name] = params
    path.write_text(json.dumps(favs, indent=2, sort_keys=True) + "\n")


def _describe(params: dict) -> str:
    extra = "".join(f" {k}={params[k]}" for k in ("color", "invert", "coverage") if params.get(k) != DEFAULTS[k])
    return f"seed {params['seed']}, {params['frames']} frames, morph {params['morph']}{extra}"


def main(argv=None):
    ap = argparse.ArgumentParser(prog="mask.inkblot")
    ap.add_argument("--frames", type=int, help="1-20 (default 10; over 10 only plays with make animate)")
    ap.add_argument("--morph", type=float, help="how much the blot changes over the loop (0.2 subtle - 1.5 wild; default 0.6)")
    ap.add_argument("--seed", type=int, help="same seed = same blot (default: random)")
    ap.add_argument("--coverage", type=float, help="share of the half-image that is ink (default 0.32)")
    ap.add_argument("--color", help="ink colour, hex (default ffffff)")
    ap.add_argument("--invert", action="store_true", default=None, help="dark ink on lit paper (comic-accurate, very bright)")
    ap.add_argument("--name", help="start from a saved favorite (other options override it)")
    ap.add_argument("--save", metavar="NAME", help="save this run's settings as a favorite")
    ap.add_argument("--save-last", metavar="NAME", help="save the previous run's settings as a favorite, without generating")
    ap.add_argument("--list", action="store_true", help="list saved favorites")
    ap.add_argument("--out", type=Path, default=Path("images/inkblot.gif"))
    args = ap.parse_args(argv)
    last_path = args.out.with_suffix(".json")

    if args.list:
        favs = load_favorites()
        if not favs:
            print("No saved inkblots yet. Save one with: make inkblot SAVE=name  (or make inkblot-save BLOT=name)")
        for name, params in sorted(favs.items()):
            print(f"  {name:16} {_describe(params)}")
        return
    if args.save_last:
        try:
            params = json.loads(last_path.read_text())
        except FileNotFoundError:
            ap.error(f"no previous run ({last_path} missing); run make inkblot first")
        save_favorite(args.save_last, params)
        print(f"Saved '{args.save_last}': {_describe(params)}")
        return

    params = dict(DEFAULTS)
    if args.name:
        favs = load_favorites()
        if args.name not in favs:
            ap.error(f"no saved inkblot '{args.name}'. Saved: {', '.join(sorted(favs)) or 'none'}")
        params.update(favs[args.name])
    for k in ("frames", "morph", "seed", "coverage", "color", "invert"):
        if getattr(args, k) is not None:
            params[k] = getattr(args, k)
    if params.get("seed") is None:
        params["seed"] = random.randrange(1_000_000)
    if not 1 <= params["frames"] <= 20:
        ap.error("--frames must be 1-20")

    cfg = config.load()
    w, h = (cfg.width, cfg.height) if cfg.size_known else (46, 58)
    ink, paper = _rgb(params["color"]), (0, 0, 0)
    if params["invert"]:
        ink, paper = paper, ink
    imgs = frames(w, h, params["frames"], params["seed"], morph=params["morph"],
                  coverage=params["coverage"], ink=ink, paper=paper)
    save_gif(imgs, args.out)
    preview = args.out.with_suffix(".preview.png")
    save_preview(imgs, preview)
    last_path.write_text(json.dumps(params, indent=2, sort_keys=True) + "\n")
    print(f"Wrote {args.out} ({w}x{h}, {_describe(params)}) and {preview}")
    if params["frames"] > 10:
        print("  Over 10 frames: play it with make animate (make upload only plays 10).")
    if args.save:
        save_favorite(args.save, params)
        print(f"Saved as '{args.save}'. Regenerate with: make inkblot BLOT={args.save}")
    else:
        print("Like it? make inkblot-save BLOT=<name>")


if __name__ == "__main__":
    main()
