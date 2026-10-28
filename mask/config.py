"""mask.toml: per-mask settings (address, display size, pixel order)."""

from __future__ import annotations

import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "mask.toml"


@dataclass
class Config:
    address: str = ""  # BLE address (Windows: MAC like 98:74:2F:12:34:56)
    width: int = 0  # display width in pixels (0 = unknown, run snoop-decode / calibrate)
    height: int = 0
    order: str = "row"  # "row" = row-major from top-left, "col" = column-major
    flip_x: bool = False
    flip_y: bool = False

    @property
    def size_known(self) -> bool:
        return self.width > 0 and self.height > 0


def load(path: Path | None = None) -> Config:
    path = path or CONFIG_PATH
    if not path.exists():
        return Config()
    data = tomllib.loads(path.read_text())
    known = Config.__dataclass_fields__
    return Config(**{k: v for k, v in data.get("mask", {}).items() if k in known})


def save(cfg: Config, path: Path | None = None) -> None:
    path = path or CONFIG_PATH
    lines = ["[mask]"]
    for k, v in asdict(cfg).items():
        if isinstance(v, bool):
            lines.append(f"{k} = {'true' if v else 'false'}")
        elif isinstance(v, int):
            lines.append(f"{k} = {v}")
        else:
            lines.append(f'{k} = "{v}"')
    path.write_text("\n".join(lines) + "\n")
