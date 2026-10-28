from PIL import Image

from mask import image as mimg
from mask.config import Config


def test_raw_roundtrip_row_and_col():
    for order in ("row", "col"):
        cfg = Config(width=8, height=6, order=order, flip_x=True)
        pattern = mimg.test_pattern(cfg)
        raw = mimg.to_raw(pattern, cfg)
        assert len(raw) == 8 * 6 * 3
        assert mimg.from_raw(raw, cfg).tobytes() == pattern.tobytes()


def test_col_order_layout():
    cfg = Config(width=2, height=2, order="col")
    img = Image.new("RGB", (2, 2))
    img.putpixel((1, 0), (255, 0, 0))  # top-right
    raw = mimg.to_raw(img, cfg)
    # column-major: (0,0) (0,1) (1,0) (1,1) -> top-right is the 3rd pixel
    assert raw[6:9] == b"\xff\x00\x00"


def test_gif_frames(tmp_path):
    frames = [Image.new("RGB", (20, 20), c) for c in [(255, 0, 0), (0, 255, 0), (0, 0, 255)]]
    path = tmp_path / "a.gif"
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=100)
    out = mimg.load_frames(path, Config(width=4, height=4))
    assert len(out) == 3
    assert out[1][:3] == b"\x00\xff\x00"
