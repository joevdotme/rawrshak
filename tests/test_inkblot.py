from PIL import ImageOps

from mask import inkblot


def test_frames_shape_symmetry_and_seed():
    a = inkblot.frames(46, 58, n=6, seed=7)
    assert len(a) == 6
    for img in a:
        assert img.size == (46, 58)
        assert img.tobytes() == ImageOps.mirror(img).tobytes()  # left/right symmetric
        assert {c for _, c in img.getcolors()} <= {(0, 0, 0), (255, 255, 255)}  # flat ink, no greys
    b = inkblot.frames(46, 58, n=6, seed=7)
    assert [i.tobytes() for i in a] == [i.tobytes() for i in b]  # same seed, same blot


def test_corners_stay_dark():
    for img in inkblot.frames(46, 58, n=4, seed=3):
        for xy in [(0, 0), (45, 0), (0, 57), (45, 57)]:
            assert img.getpixel(xy) == (0, 0, 0)


def test_invert_and_color():
    img = inkblot.frames(46, 58, n=1, seed=1, ink=(0, 0, 0), paper=(255, 0, 0))[0]
    assert img.getpixel((0, 0)) == (255, 0, 0)


def test_morph_zero_is_static_and_loop_is_seamless():
    still = inkblot.frames(46, 58, n=5, seed=2, morph=0)
    assert len({i.tobytes() for i in still}) == 1

    def diff(a, b):
        return sum(x != y for x, y in zip(a.tobytes(), b.tobytes()))

    imgs = inkblot.frames(46, 58, n=10, seed=2, morph=0.6)
    steps = [diff(imgs[i], imgs[(i + 1) % 10]) for i in range(10)]
    # wrap-around step (last -> first) is no bigger than a normal step
    assert steps[-1] <= 2 * max(steps[:-1])


def test_favorites_save_load_override(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(inkblot, "FAVORITES", tmp_path / "inkblots.json")
    out = tmp_path / "ink.gif"
    inkblot.main(["--seed", "42", "--frames", "3", "--morph", "0.4", "--out", str(out), "--save", "a"])
    favs = inkblot.load_favorites()
    assert favs["a"]["seed"] == 42 and favs["a"]["morph"] == 0.4

    first = out.read_bytes()
    inkblot.main(["--name", "a", "--out", str(out)])
    assert out.read_bytes() == first  # same favorite, same GIF

    inkblot.main(["--name", "a", "--morph", "1.0", "--out", str(out)])
    assert out.read_bytes() != first  # options override the favorite
    inkblot.main(["--save-last", "b", "--out", str(out)])
    favs = inkblot.load_favorites()
    assert favs["b"]["seed"] == 42 and favs["b"]["morph"] == 1.0

    inkblot.main(["--list"])
    assert "a " in capsys.readouterr().out
